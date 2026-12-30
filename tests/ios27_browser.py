"""Browser checks for the local SoloX web server (requires Playwright and Chrome)."""

import asyncio
import ast
import re
import threading
from pathlib import Path

import xlrd
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server
from test_ios27_web import web, row
from solox.public import ios27


SERIES = {"cpu": ["cpu_app", "cpu_sys"], "mem": ["mem_total"], "fps": ["fps"],
          "gpu": ["gpu"], "net": ["upflow", "downflow"], "battery": ["battery_level", "battery_tem"]}


def browser(playwright):
    return playwright.chromium.launch(channel="chrome", headless=True, args=["--no-first-run"])


def charts(page):
    return page.evaluate("""() => Object.fromEntries(Object.entries({
        cpu:cpu_chart, mem:mem_chart, fps:fps_chart, gpu:gpu_chart, net:network_chart, battery:battery_chart
    }).map(([k,chart])=>[k,chart.series.map(s=>s.options.data.map(point=>point[1]))]))""")


def read_logs(directory):
    return {key: [float(line.split("=")[1]) for line in (directory / (key+".log")).read_text().splitlines()]
            for group in SERIES.values() for key in group}


def check_export(page, directory, logs):
    page.goto((directory / "report.html").resolve().as_uri(), wait_until="domcontentloaded")
    page.wait_for_function("""() => document.querySelectorAll('.apexcharts-line-series .apexcharts-line').length === 9""")
    # The bundled ApexCharts version does not register unnamed chart instances.
    script = page.locator("script").last.text_content()
    for group, keys in SERIES.items():
        block = script.split('querySelector("#chart-' + group + '")')[1].split('}])')[0]
        arrays = re.findall(r'data: (\[.*?\])', block)
        for key, literal in zip(keys, arrays, strict=True):
            data = [point["y"] for point in ast.literal_eval(literal)]
            assert data == logs[key], key
    cards = page.locator(".card-sm .text-muted").all_text_contents()
    assert f"Final: {logs['battery_level'][-1]:g}%" in cards
    assert f"Final: {logs['battery_tem'][-1]:.2f} °C" in cards
    for name, unit in [("cpu_app", "%"), ("cpu_sys", "%"), ("mem_total", " MiB"), ("fps", " FPS"),
                       ("gpu", "%"), ("upflow", " KiB"), ("downflow", " KiB")]:
        values = logs[name]
        aggregate = sum(values) if name in ("upflow", "downflow") else sum(values)/len(values)
        assert any(f"{aggregate:.2f}{unit}" in text for text in cards), (name, cards)
    print("HTML chart data and summaries matched", directory.name, flush=True)


def web_round(page, url, report, app_label, windows, expected_device=None, expected_bundle=None):
    page.goto(url + "/?platform=iOS&lan=cn", wait_until="domcontentloaded")
    page.wait_for_function("() => typeof ios27Web !== 'undefined' && ios27Web.enabled()", timeout=25000)
    page.locator(".select-app + .select2 .select2-selection").click()
    page.locator(".select2-search__field").fill(app_label)
    page.locator(".select2-results__option[role=option]").filter(has_text=app_label).first.click()
    if expected_device:
        assert page.locator(".select-device").input_value() == expected_device
    if expected_bundle:
        assert page.locator(".select-app").input_value() == expected_bundle
    with page.expect_response("**/apm/initialize") as started:
        page.locator("#run-apm").click()
    assert started.value.json()["status"] == 1
    page.wait_for_function("() => cpu_chart.series[0].options.data.length >= 2", timeout=48000)
    first = charts(page)
    page.wait_for_function("n=>cpu_chart.series[0].options.data.length >= n", arg=windows, timeout=45000)
    page.wait_for_function("() => battery_chart.series.every(s=>s.options.data.length >= 2)")
    second = charts(page)
    for group in SERIES:
        assert len(second[group][0]) > len(first[group][0]), group
    paths = page.evaluate("""() => [cpu_chart, mem_chart, network_chart, fps_chart, gpu_chart, battery_chart]
        .flatMap(chart => chart.series.map(s => s.graph?.element.getAttribute('d')))""")
    assert len(paths) == 9 and all(p and 'L' in p for p in paths), paths
    print("Live chart point counts", {key: len(value[0]) for key, value in second.items()}, flush=True)
    previous = set(report.glob("apm_*"))
    with page.expect_response("**/apm/create/report") as ended:
        page.locator("#stop-apm").click()
    assert ended.value.ok
    page.wait_for_url("**/report?lan=cn", wait_until="domcontentloaded")
    directory, = set(report.glob("apm_*")) - previous
    scene = directory.name
    page.locator('a[href*="/analysis?"][href*="' + scene + '"]').click()
    page.wait_for_url("**/analysis?*", wait_until="domcontentloaded")
    page.wait_for_function("() => document.querySelectorAll('#chart-battery .apexcharts-line').length === 2")
    logs = read_logs(directory)
    cards = page.locator(".card-sm .text-muted").all_text_contents()
    assert any(f"Final: {logs['battery_level'][-1]:g}%" in card for card in cards)
    assert any(f"Final: {logs['battery_tem'][-1]:.2f} °C" in card for card in cards)
    with page.expect_response("**/apm/export/html/ios?*") as saved:
        page.locator("a[onclick^='saveHtml']").click()
    assert saved.value.json()["status"] == 1
    exported = page.request.get(url + "/apm/export/report", params=dict(platform="iOS", scene=scene)).json()
    book = xlrd.open_workbook(exported["path"])
    for key, unit in zip(SERIES["battery"], ["%", "°C"]):
        sheet = book.sheet_by_name(key)
        assert unit in sheet.cell_value(0, 1)
        assert sheet.col_values(1, start_rowx=1) == logs[key]
    print("Excel battery columns and units matched", scene, flush=True)
    for group, keys in SERIES.items():
        for key, series in zip(keys, second[group], strict=True):
            actual = [p for p in series if p is not None]
            assert actual == logs[key][:len(actual)] and actual, key
    print("Log counts", {k: len(v) for k, v in logs.items()}, flush=True)
    check_export(page, directory, logs)
    return directory, logs


def test_web_rounds(web, monkeypatch):
    app, manager, files = web
    sessions = []

    async def stream(device, bundle, emit):
        sessions.append(bundle)
        n = len(sessions)
        for i in range(1, 40):
            await asyncio.sleep(0.4)
            emit("sample", **dict(row(i, tx=500+n*i, rx=100+i*2), app_cpu_pct=n*i,
                                  display_fps=i%3, device_gpu_pct=n*10+i))

    async def battery(serial, emit):
        for i in range(10):
            emit("battery", level=90 - i, temperature=25.12 + i)
            await asyncio.sleep(0.8)

    monkeypatch.setattr(ios27, "stream", stream)
    monkeypatch.setattr(ios27.ios27_battery, "poll", battery)
    # Avoid the unrelated upstream update lookup.
    monkeypatch.setitem(app.view_functions, "api.version", lambda: {"status": 0})
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as pw:
            b = browser(pw)
            page = b.new_page()
            url = f"http://127.0.0.1:{server.server_port}"
            page.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith((url + "/", "file:"))
                       else route.fulfill(status=204))
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda e: errors.append(e.text[:150]) if e.type == "error" else None)
            try:
                d1, logs1 = web_round(page, url, Path(files.report_dir), "Test App", 5)
                d2, logs2 = web_round(page, url, Path(files.report_dir), "Test App", 5)
                assert d1 != d2 and logs1 == read_logs(d1)
                assert set(logs1["upflow"]) == {1} and set(logs2["upflow"]) == {2}
                assert len(sessions) == 2 and not errors, errors
            finally:
                b.close()
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
