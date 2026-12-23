"""Desktop HTTP boundary and lifecycle tests; synthetic fixtures only."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.desktop import DesktopServer, SESSION_HEADER, create_desktop_app, inject_session_header, _run_shell, default_desktop_state_dir
from app.domain.profile import Profile
from app.domain.supervisor import SupervisorSnapshot, SupervisorState, utc_now


ORIGIN = "http://127.0.0.1:52521"
TOKEN = "fixture-desktop-token"


@pytest.fixture
def dist(tmp_path):
    web = tmp_path / "dist"
    web.mkdir()
    (web / "index.html").write_text("<h1>fixture-ui</h1>", encoding="utf-8")
    (web / "assets").mkdir()
    (web / "assets" / "app.js").write_text("void 0", encoding="utf-8")
    (web / "assets" / ".env").write_text("private-fixture", encoding="utf-8")
    (web / "private.txt").write_text("private-fixture", encoding="utf-8")
    (tmp_path / "private.txt").write_text("outside-fixture", encoding="utf-8")
    return web


@pytest.fixture
def services():
    result = SimpleNamespace(profiles=MagicMock(), runtime_manager=MagicMock())
    result.profiles.list.return_value = []
    result.runtime_manager.shutdown.return_value = SimpleNamespace(completed=True)
    result.runtime_manager.start.return_value = SupervisorSnapshot("fixture", SupervisorState.STARTING, utc_now())
    return result


def test_desktop_serves_production_ui_and_api_with_session(dist, services):
    app = create_desktop_app(dist, 52521, TOKEN, services=services)
    with TestClient(app, base_url=ORIGIN, headers={SESSION_HEADER: TOKEN}) as client:
        index = client.get("/")
        assert index.status_code == 200 and "fixture-ui" in index.text
        assert TOKEN not in index.text and "set-cookie" not in index.headers
        assert index.headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in index.headers["content-security-policy"]
        assert client.get("/assets/app.js").status_code == 200
        assert client.get("/api/health").json()["status"] == "ok"
        assert client.get("/api/profiles").json() == []
        response = client.post("/api/runtime/fixture/connect", headers={"Origin": ORIGIN})
        assert response.status_code == 200
    services.runtime_manager.start.assert_called_once_with("fixture")
    services.runtime_manager.shutdown.assert_called_once_with()


@pytest.mark.parametrize("headers,code", [
    ({}, "DESKTOP_SESSION_REQUIRED"),
    ({SESSION_HEADER: "wrong"}, "DESKTOP_SESSION_REQUIRED"),
    ({SESSION_HEADER: TOKEN, "Host": "bad.invalid:52521"}, "DESKTOP_HOST_INVALID"),
    ({SESSION_HEADER: TOKEN, "Host": "127.0.0.1:52520"}, "DESKTOP_HOST_INVALID"),
    ({SESSION_HEADER: TOKEN, "Origin": "https://foreign.invalid"}, "DESKTOP_ORIGIN_INVALID"),
    ({SESSION_HEADER: TOKEN, "Origin": "http://127.0.0.1:52522"}, "DESKTOP_ORIGIN_INVALID"),
    ({SESSION_HEADER: TOKEN, "Origin": "null"}, "DESKTOP_ORIGIN_INVALID"),
    ({SESSION_HEADER: TOKEN, "Sec-Fetch-Site": "cross-site"}, "DESKTOP_ORIGIN_INVALID"),
    ({SESSION_HEADER: TOKEN, "Sec-Fetch-Site": "same-site"}, "DESKTOP_ORIGIN_INVALID"),
])
def test_desktop_rejects_untrusted_get_before_handler(dist, services, headers, code):
    app = create_desktop_app(dist, 52521, TOKEN, services=services)
    with TestClient(app, base_url=ORIGIN) as client:
        response = client.get("/api/profiles", headers=headers)
        assert response.status_code == 403 and response.json()["error"]["code"] == code
        assert TOKEN not in response.text and "access-control-allow-origin" not in response.headers
    services.profiles.list.assert_not_called()


@pytest.mark.parametrize("headers", [
    {},
    {SESSION_HEADER: TOKEN},
    {SESSION_HEADER: TOKEN, "Origin": "http://127.0.0.1:52522"},
    {SESSION_HEADER: TOKEN, "Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"},
    {"Origin": ORIGIN},
])
def test_desktop_rejects_untrusted_mutation(dist, services, headers):
    app = create_desktop_app(dist, 52521, TOKEN, services=services)
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post("/api/runtime/fixture/connect", headers=headers).status_code == 403
    services.runtime_manager.start.assert_not_called()


def test_desktop_static_allowlist_and_no_openapi(dist, services):
    app = create_desktop_app(dist, 52521, TOKEN, services=services)
    with TestClient(app, base_url=ORIGIN, headers={SESSION_HEADER: TOKEN}) as client:
        for path in ("/private.txt", "/assets/.env", "/assets/%2e%2e/private.txt",
                     "/assets/%2e%2e/%2e%2e/private.txt", "/assets/%5c..%5cprivate.txt",
                     "/docs", "/openapi.json", "/profiles"):
            response = client.get(path)
            assert response.status_code == 404, (path, response.status_code)
            assert "private-fixture" not in response.text and "outside-fixture" not in response.text


def test_desktop_token_and_socket_lifecycle(dist, services):
    first = DesktopServer(dist, services=services)
    second = DesktopServer(dist, services=services)
    try:
        assert first.origin != second.origin and first.token != second.token
        assert first.token not in first.url and first.url.endswith("/#/desktop")
        first.start()
        with httpx.Client(trust_env=False, timeout=3) as http:
            assert http.get(first.origin + "/api/health").status_code == 403
            assert http.get(first.origin + "/api/health", headers={SESSION_HEADER: first.token}).status_code == 200
            assert http.get(first.origin + "/api/health", headers={SESSION_HEADER: second.token}).status_code == 403
    finally:
        assert first.stop()
        second.stop()
    assert not first.thread.is_alive()
    services.runtime_manager.shutdown.assert_called_once_with()
    with httpx.Client(trust_env=False, timeout=2) as http:
        with pytest.raises(httpx.TransportError):
            http.get(first.origin + "/api/health", headers={SESSION_HEADER: first.token})


@pytest.mark.parametrize("url", ["https://foreign.invalid/api/health", "http://127.0.0.1:52522/api/health",
                                  "http://127.0.0.1:52521@foreign.invalid/", "file:///private.txt"])
def test_native_hook_does_not_forward_token_to_foreign_origins(url):
    request = SimpleNamespace(url=url, headers={"x-rab-session": TOKEN, "Accept": "*/*"})
    assert not inject_session_header(request, ORIGIN, TOKEN)
    assert request.headers == {"Accept": "*/*"}


def test_native_hook_replaces_header_for_exact_origin():
    request = SimpleNamespace(url=ORIGIN + "/api/health", headers={"x-RaB-sesSion": "bad"})
    assert inject_session_header(request, ORIGIN, TOKEN)
    assert request.headers == {SESSION_HEADER: TOKEN}


def test_shell_only_enables_edge_and_exposes_no_js_api():
    class Event:
        def __init__(self):
            self.handler = None
        def __iadd__(self, handler):
            self.handler = handler
            return self
    window = SimpleNamespace(events=SimpleNamespace(initialized=Event(), request_sent=Event(), closed=Event()))
    fake_webview = SimpleNamespace(settings={}, create_window=MagicMock(return_value=window))
    def start(**kwargs):
        assert kwargs == {"gui": "edgechromium", "debug": False, "private_mode": True}
        assert not window.events.initialized.handler("mshtml")
        assert window.events.initialized.handler("edgechromium")
        request = SimpleNamespace(url=ORIGIN + "/api/health", headers={})
        window.events.request_sent.handler(request)
        assert request.headers[SESSION_HEADER] == TOKEN
    fake_webview.start = start
    server = SimpleNamespace(origin=ORIGIN, token=TOKEN, url=ORIGIN + "/#/desktop", request_stop=MagicMock())
    _run_shell(server, fake_webview)
    server.request_stop.assert_not_called()
    window.events.closed.handler()
    server.request_stop.assert_called_once_with()
    assert fake_webview.create_window.call_args.kwargs['localization']['global.quitConfirmation']
    assert "js_api" not in fake_webview.create_window.call_args.kwargs
    assert fake_webview.settings["ALLOW_FILE_URLS"] is False
    assert fake_webview.settings["REMOTE_DEBUGGING_PORT"] is None


def test_desktop_default_state_is_separate_and_no_migration(monkeypatch, tmp_path, dist):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    old = tmp_path / "RemoteAIBridge"
    old.mkdir()
    (old / "legacy.json").write_text("old fixture", encoding="utf-8")
    assert default_desktop_state_dir() == old / "DesktopData"
    explicit = tmp_path / "explicit-fixture"
    import app.desktop as desktop
    from app.api.app import create_app
    capture = MagicMock(side_effect=lambda state_dir, services, **kwargs: create_app(state_dir, services, **kwargs))
    monkeypatch.setattr(desktop, "create_app", capture)
    desktop.create_desktop_app(dist, 52521, TOKEN)
    assert capture.call_args.args[0] == old / "DesktopData"
    desktop.create_desktop_app(dist, 52521, TOKEN, state_dir=explicit)
    assert capture.call_args.args[0] == explicit
    assert (old / "legacy.json").read_text(encoding="utf-8") == "old fixture"
    assert not (old / "DesktopData").exists()


def test_desktop_single_instance_lock_is_per_state_dir_and_released(tmp_path):
    from app.desktop import DesktopInstanceRunning, desktop_instance_lock
    first = tmp_path / "first"
    second = tmp_path / "second"
    with desktop_instance_lock(first):
        with pytest.raises(DesktopInstanceRunning):
            with desktop_instance_lock(first):
                pytest.fail("second same-state instance acquired lock")
        with desktop_instance_lock(second):
            assert (second / ".desktop-instance.lock").is_file()
    with desktop_instance_lock(first):
        assert (first / ".desktop-instance.lock").is_file()


def test_main_second_instance_never_starts_server(monkeypatch, tmp_path):
    import sys
    from app import desktop
    state = tmp_path / "desktop"
    monkeypatch.setattr(desktop, "default_desktop_state_dir", lambda: state)
    monkeypatch.setattr(desktop, "_show_error", MagicMock())
    monkeypatch.setattr(desktop.importlib.metadata, "version", lambda name: "6.2.1")
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace())
    monkeypatch.setattr(desktop, "DesktopServer", MagicMock())
    with desktop.desktop_instance_lock(state):
        assert desktop.main() == 1
        desktop.DesktopServer.assert_not_called()
        desktop._show_error.assert_called_once()
    with desktop.desktop_instance_lock(state):
        pass


def test_desktop_main_releases_lock_after_startup_failure(monkeypatch, tmp_path):
    import sys
    from app import desktop
    state = tmp_path / "desktop"
    monkeypatch.setattr(desktop, "default_desktop_state_dir", lambda: state)
    monkeypatch.setattr(desktop, "_show_error", MagicMock())
    monkeypatch.setattr(desktop.importlib.metadata, "version", lambda name: "6.2.1")
    monkeypatch.setitem(sys.modules, "webview", SimpleNamespace())
    server = MagicMock()
    server.start.side_effect = RuntimeError("fixture failure")
    server.stop.return_value = True
    monkeypatch.setattr(desktop, "DesktopServer", MagicMock(return_value=server))
    assert desktop.main() == 1
    server.stop.assert_called_once()
    with desktop.desktop_instance_lock(state):
        pass


def test_desktop_lock_is_cross_process_and_kernel_releases_abrupt_exit(tmp_path):
    import os
    import subprocess
    import sys
    from app.desktop import desktop_instance_lock
    state = tmp_path / "state"
    source = (
        "import os, sys; from pathlib import Path\n"
        "from app.desktop import desktop_instance_lock, DesktopInstanceRunning\n"
        "try:\n"
        "    with desktop_instance_lock(Path(sys.argv[1])): os._exit(0)\n"
        "except DesktopInstanceRunning: os._exit(7)\n"
    )
    with desktop_instance_lock(state):
        denied = subprocess.run(
            [sys.executable, "-c", source, str(state)],
            env=os.environ.copy(), capture_output=True, timeout=20,
        )
        assert denied.returncode == 7, denied.stderr.decode(errors="replace")
    acquired = subprocess.run(
        [sys.executable, "-c", source, str(state)],
        env=os.environ.copy(), capture_output=True, timeout=20,
    )
    assert acquired.returncode == 0, acquired.stderr.decode(errors="replace")
    with desktop_instance_lock(state):
        pass


def test_confirmed_desktop_stop_signals_runtime_and_diagnosis_before_lifespan(dist,services,monkeypatch):
    from app.api import routes
    cancel = MagicMock(return_value=True)
    monkeypatch.setattr(routes,"cancel_active_diagnosis",cancel)
    s=DesktopServer(dist,services=services)
    s.start()
    try:
        s.request_stop()
        cancel.assert_called_once_with()
        services.runtime_manager.request_shutdown.assert_called_once_with()
        assert s.server.should_exit
    finally:
        assert s.stop()
    services.runtime_manager.shutdown.assert_called_once_with()
