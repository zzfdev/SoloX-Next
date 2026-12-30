"""Isolated Chrome integration test. No physical device or live report directory."""

import threading
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from test_android_fps import APP, af, web


def test_android_chart_and_report(af, web, monkeypatch):
    app, files = web
    rows = iter([(None, None), (0, 0), (120.5, 1)])
    monkeypatch.setattr(af.FPSMonitor, "sample", lambda self: next(rows, (None, None)))
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    def route(request):
        path = urlsplit(request.request.url).path
        if not request.request.url.startswith(url + "/"):
            return request.abort()
        if path == "/device/info":
            return request.fulfill(json=dict(status=1, devices=["usb"], pkgnames=[APP],
                                              device_detail={"cpu_cores": 1}))
        if path == "/device/cpucore":
            return request.fulfill(json=dict(num=1))
        if path == "/package/pids":
            return request.fulfill(json=dict(status=1, pids=[]))
        if path == "/apm/set/network":
            files.record_net("pre", 0, 0)
        if path.startswith("/apm/set/") or path == "/solox/version":
            return request.fulfill(json=dict(status=1))
        return request.continue_()
    try:
        with sync_playwright() as driver:
            browser = driver.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page()
            page.set_default_timeout(9000)
            page.route("**/*", route)
            page.goto(url + "/?platform=Android&lan=cn", wait_until="domcontentloaded")
            page.wait_for_function("() => document.querySelector('.select-device').value === 'usb'")
            page.evaluate("""app => {
                $('#cpu_checkbox,#mem_checkbox,#flow_checkbox,#gpu_checkbox,#battery_checkbox').prop('checked', false);
                $('.select-app').val(app);
            }""", APP)
            page.locator("#run-apm").click()
            page.wait_for_function("() => fps_chart.series[0].options.data.length === 1")
            assert "暂无有效帧" in page.locator("#fps").inner_text()
            page.wait_for_function("() => fps_chart.series[0].options.data.length === 3")
            data = page.evaluate("() => fps_chart.series.map(s => s.options.data.map(p => p[1]))")
            assert data == [[None, 0, 120.5], [None, 0, 1]]
            assert "120.5 FPS" in page.locator("#fps").inner_text()
            page.locator("#stop-apm").click()
            page.wait_for_url("**/report?lan=cn", wait_until="domcontentloaded")
            scene, = Path(files.report_dir).glob("apm_*")
            page.locator(f'a[href*="/analysis?"][href*="{scene.name}"]').first.click()
            page.wait_for_url("**/analysis?*", wait_until="domcontentloaded")
            assert "Avg: 60.25 FPS" in page.locator("body").inner_text()
            assert "All: 1" in page.locator("body").inner_text()
            assert files.readLog(scene.name, 'fps.log')[1] == [0, 120.5]
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
