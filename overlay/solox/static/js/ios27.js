// One cursor for independent DVT and USB battery samples.
const ios27Web = (() => {
    let enabled = false, withBattery = false, task = null;
    const cn = lan === 'cn';
    const labels = {
        cpu: ['CPU (%)', ['App', cn ? '系统' : 'System']],
        mem: [cn ? 'App 内存 (MiB)' : 'App memory (MiB)', ['App']],
        network: [cn ? 'App 区间流量 (KiB)' : 'App traffic per interval (KiB)',
                  cn ? ['上行 TX', '下行 RX'] : ['Upload TX', 'Download RX']],
        fps: [cn ? '整屏 FPS' : 'Display FPS', ['FPS']],
        gpu: [cn ? '设备 GPU (%)' : 'Device GPU (%)', ['GPU']],
        battery: [cn ? '电池电量与温度' : 'Battery',
                  cn ? ['电量 (%)', '温度 (°C)'] : ['Level (%)', 'Temperature (°C)']]
    };
    const controls = '.select-device, .select-app, #tabs-apm-target input, #gpu_checkbox';
    const status = text => $('#ios27-status').text(text).toggle(Boolean(text));

    function charts() {
        return {
            cpu: [cpu_chart, 'appCpuRate', 'systemCpuRate'],
            mem: [mem_chart, 'totalPass'], network: [network_chart, 'upflow', 'downflow'],
            fps: [fps_chart, 'fps'], gpu: [gpu_chart, 'gpu'],
            ...(withBattery ? {battery: [battery_chart, 'level', 'temperature']} : {})
        };
    }

    function reset() {
        for (const [name, [chart]] of Object.entries(charts())) {
            const [title, names] = labels[name];
            chart.setTitle({text: title}, null, false);
            while (chart.series.length > names.length) chart.series.at(-1).remove(false);
            chart.series.forEach((s, i) => {
                s.update({name: names[i], data: [], dataGrouping: {enabled: false},
                          marker: {enabled: true, radius: 2}}, false);
            });
            // The legacy prefilled series leaves the navigator pinned to the
            // minute *before* start. Release both bounds for the first samples.
            chart.xAxis[0].setExtremes(null, null, false);
            chart.redraw(false);
        }
    }

    function configure(data) {
        enabled = !!data.ios27;
        // A running five-metric server may still serve this shared static file.
        withBattery = enabled && !!data.ios27_battery;
        $('#battery_checkbox, #disk_checkbox, #energy_checkbox').each(function() {
            const visible = !enabled || (this.name === 'battery' && withBattery);
            $(this).closest('label').toggle(visible);
            $('.' + this.name).toggle(visible && this.checked);
        });
        if (enabled) {
            reset();
            status('iOS ' + data.device_detail.version + ' · USB · ' +
                   (cn ? '请先在手机上打开目标 App' : 'Open the app on your phone first'));
        } else {
            status('');
        }
    }

    async function post(url, values) {
        const body = new URLSearchParams(values);
        const response = await fetch(url, {
            method: 'POST', body, signal: AbortSignal.timeout(12000)
        });
        if (!response.ok) throw new Error('HTTP ' + response.status);
        return response.json();
    }

    function finish(run, data) {
        if (run !== task) return;
        task = null;
        clearTimeout(run.timer);
        clearTimeout(run.deadline);
        $(controls).prop('disabled', false);
        $('#debug-connect, #run-apm').removeClass('disabled').show();
        $('#stop-apm').hide().removeClass('disabled');
        if (data.scene && data.status === 1) {
            location.href = '/report?lan=' + lan;
            return;
        }
        const msg = data.msg || (cn ? '采集结束，暂无数据' : 'No samples');
        status(msg);
        Swal.fire({icon: 'error', title: cn ? '采集已结束' : 'Capture ended', text: msg,
                   confirmButtonText: data.scene ? (cn ? '查看已有报告' : 'View partial report') : 'OK'})
            .then(() => { if (data.scene) location.href = '/report?lan=' + lan; });
    }

    async function poll(run) {
        if (task !== run || run.stopping) return;
        try {
            const result = await post('/apm/ios27/samples', {run: run.id, after: run.cursor});
            if (task !== run || run.stopping) return;
            if (['failed', 'closed'].includes(result.state)) return finish(run, result);
            const samples = result.samples.filter(p => p.seq > run.cursor);
            if (samples.length) {
                for (const [key, [chart, ...fields]] of Object.entries(charts())) {
                    if (!run.targets.includes(key)) continue;
                    const points = samples.filter(p => fields[0] in p);
                    if (!points.length) continue;
                    for (const p of points) {
                        fields.forEach((field, i) => {
                            const series = chart.series[i];
                            if (p[field] === null && !series.options.data.length) return;
                            series.addPoint([p.time, p[field]], false, series.options.data.length >= 1000);
                        });
                    }
                    const selected = chart.rangeSelector.selected;
                    const end = points.at(-1).time;
                    const span = [60000, 300000][selected];
                    const start = chart.series[0].options.data[0]?.[0];
                    chart.xAxis[0].setExtremes(span && start < end - span ? end - span : null, null, false);
                    chart.redraw(false);
                }
                const latest = samples.at(-1);
                run.cursor = latest.seq;
                const missing = Object.keys(latest).filter(k => latest[k] === null);
                const count = result.windows ?? run.cursor;
                let text = cn ? '采集中 · ' + count + ' 个窗口' : 'Collecting · ' + count + ' windows';
                if (!result.active_pid && run.targets.some(k => k !== 'battery')) {
                    text = cn ? '等待目标 App 运行' : 'Waiting for app';
                } else if (missing.length && !('level' in latest)) {
                    text += cn ? ' · 部分指标暂无数据' : ' · Partial data';
                }
                if (run.targets.includes('battery')) {
                    const b = result.battery;
                    text += cn ? ' · 电量 ' : ' · Level ';
                    text += b?.level == null ? '—' : b.level + '%';
                    text += cn ? ' · 电池温度 ' : ' · Battery temperature ';
                    text += b?.temperature == null ? '—' : b.temperature.toFixed(2) + ' °C';
                }
                status(text);
            } else if (result.state === 'starting') status((cn ? '正在连接：' : 'Connecting: ') + result.stage);
            run.timer = setTimeout(() => poll(run), 850);
        } catch (e) {
            if (task === run && !run.stopping) await stopRun(e.message);
        }
    }

    async function stopRun(error) {
        const run = task;
        if (!run || run.stopping || !run.id) return;
        run.stopping = true;
        clearTimeout(run.timer);
        clearTimeout(run.deadline);
        $('#stop-apm').addClass('disabled');
        status(cn ? '正在停止并保存报告…' : 'Stopping and saving…');
        try {
            const data = await post('/apm/create/report', {collector: 'ios27', run: run.id});
            if (data.state === 'stopping') {
                run.stopping = false;
                run.timer = setTimeout(() => poll(run), 500);
            } else {
                finish(run, error ? {...data, status: 0, msg: error} : data);
            }
        } catch (e) {
            run.stopping = false;
            $('#stop-apm').removeClass('disabled');
            status((cn ? '停止未确认，请重试：' : 'Stop not confirmed, retry: ') + e.message);
        }
    }

    async function start() {
        if (task) return;
        const device = $('.select-device').val(), pkgname = $('.select-app').val();
        const targets = Object.keys(charts()).filter(key =>
            $('#' + (key === 'network' ? 'flow' : key) + '_checkbox').is(':checked'));
        if (!device || !pkgname || !targets.length) {
            status(cn ? '请选择设备、App 和至少一项指标' : 'Select a device, app and metric');
            return;
        }
        reset();
        const run = task = {targets, cursor: 0};
        $(controls).prop('disabled', true);
        $('#debug-connect, #run-apm').addClass('disabled');
        status(cn ? '正在启动…' : 'Starting…');
        const body = new URLSearchParams({collector: 'ios27', device, pkgname});
        targets.forEach(key => body.append('targets', key));
        try {
            const result = await post('/apm/initialize', body);
            if (!result.status) return finish(run, result);
            run.id = result.run;
            $('#run-apm').hide();
            $('#stop-apm').show();
            const minutes = parseInt($('#duration').val());
            if (minutes > 0) run.deadline = setTimeout(() => stopRun(), minutes * 60000);
            poll(run);
        } catch (e) {
            finish(run, {msg: e.message});
        }
    }

    window.addEventListener('pagehide', () => {
        if (task && task.id && !task.stopping) {
            navigator.sendBeacon('/apm/create/report', new URLSearchParams({collector: 'ios27', run: task.id}));
        }
    });
    return {configure, start, stopRun, enabled: () => enabled, busy: () => !!task};
})();
