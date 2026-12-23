"""Windows-only desktop shell, with a private, same-origin loopback HTTP API."""
from __future__ import annotations

from contextlib import contextmanager
import importlib.metadata
import logging
import secrets
import socket
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse

from app.api.app import create_app
from app.bootstrap import AppServices
from app.infrastructure.profile_store import _lock_file, _unlock_file, default_state_root


HOST = "127.0.0.1"
SESSION_HEADER = "X-RAB-Session"
DESKTOP_PATH = "/#/desktop"
STATIC_ROOT_FILES = frozenset({"index.html", "rab-logo-mark.svg", "rab-logo-lockup.svg"})
ASSET_EXTENSIONS = frozenset({".js", ".css", ".svg", ".png", ".webp", ".ico", ".woff", ".woff2"})
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
        "frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
}
logger = logging.getLogger(__name__)
WINDOW_LOCALIZATION = {
    "global.quitConfirmation": "\u786e\u5b9a\u9000\u51fa Remote AI Bridge \u5417\uff1f\n\u9000\u51fa\u540e\u4f1a\u505c\u6b62\u672c\u7a97\u53e3\u7ba1\u7406\u7684\u8fde\u63a5\u3002\u5982\u679c\u6709\u4efb\u52a1\u6b63\u5728\u8fd0\u884c\uff0c\u5c06\u7b49\u5f85\u5176\u5b89\u5168\u7ed3\u675f\uff1b\u4e0d\u4f1a\u5728\u6258\u76d8\u5e38\u9a7b\u3002",
    "global.ok": "\u786e\u5b9a",
    "global.quit": "\u9000\u51fa",
    "global.cancel": "\u53d6\u6d88",
}


def default_desktop_state_dir() -> Path:
    # No silent migration or reads from the older CLI/Web state directory.
    return default_state_root() / "DesktopData"


class DesktopInstanceRunning(RuntimeError):
    """Another process currently owns the desktop state-directory lock."""


@contextmanager
def desktop_instance_lock(state_dir: Path):
    """Hold the OS lock across the entire desktop API and native window lifecycle.

    Keep the lock file itself on disk: deleting it would permit another process
    to lock a different inode. The OS releases the lock if this process exits.
    """
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / ".desktop-instance.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            _lock_file(handle)
        except OSError as exc:
            raise DesktopInstanceRunning("desktop instance lock unavailable") from exc
        try:
            yield
        finally:
            handle.seek(0)
            _unlock_file(handle)



def _reject(code: str, message: str, status: int = 403):
    return JSONResponse(
        {"error": {"code": code, "message": message, "retryable": False, "details": {}}},
        status_code=status, headers=SECURITY_HEADERS,
    )


def _static_file(dist: Path, relative: str) -> Path | None:
    """Serve only the known production UI entry and bundled static assets."""
    if relative in STATIC_ROOT_FILES:
        candidate = dist / relative
    else:
        parts = relative.split("/")
        if (len(parts) < 2 or parts[0] != "assets"
                or any(not part or part.startswith(".") or chr(92) in part or ":" in part for part in parts)):
            return None
        candidate = dist.joinpath(*parts)
        if candidate.suffix.lower() not in ASSET_EXTENSIONS:
            return None
    target = candidate.resolve()
    if target != candidate or not target.is_relative_to(dist) or not target.is_file():
        return None
    return target


def create_desktop_app(
    dist_dir: Path, port: int, token: str, *,
    state_dir: Path | None = None, services: AppServices | None = None,
):
    dist = dist_dir.resolve(strict=True)
    if not _static_file(dist, "index.html"):
        raise RuntimeError("desktop UI build is missing")
    if not 1 <= port <= 65535 or not token:
        raise ValueError("invalid desktop session")
    host = f"{HOST}:{port}"
    origin = f"http://{host}"
    application = create_app(
        default_desktop_state_dir() if state_dir is None else state_dir,
        services, api_prefix="/api", public_docs=False,
    )

    @application.middleware("http")
    async def desktop_session(request: Request, call_next):
        # Exact host and session header; no credentials in URL or browser storage.
        # Browser same-site is insufficient: another loopback port is still a
        # different origin. Reject explicitly foreign Origin / Fetch Metadata.
        hosts = request.headers.getlist("host")
        tokens = request.headers.getlist(SESSION_HEADER)
        origins = request.headers.getlist("origin")
        fetch_sites = request.headers.getlist("sec-fetch-site")
        if hosts != [host]:
            return _reject("DESKTOP_HOST_INVALID", "desktop host is not valid")
        if len(tokens) != 1 or not secrets.compare_digest(tokens[0].encode("utf-8"), token.encode("utf-8")):
            return _reject("DESKTOP_SESSION_REQUIRED", "desktop session is required")
        if len(origins) > 1 or (origins and origins[0] != origin):
            return _reject("DESKTOP_ORIGIN_INVALID", "desktop origin is not valid")
        if len(fetch_sites) > 1 or (fetch_sites and fetch_sites[0] not in {"same-origin", "none"}):
            return _reject("DESKTOP_ORIGIN_INVALID", "desktop cross-origin request rejected")
        if request.method not in {"GET", "HEAD"} and origins != [origin]:
            return _reject("DESKTOP_ORIGIN_REQUIRED", "desktop origin is required")
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @application.get("/", include_in_schema=False)
    async def index():
        return FileResponse(_static_file(dist, "index.html"))

    @application.get("/{relative:path}", include_in_schema=False)
    async def static_asset(relative: str):
        target = _static_file(dist, relative)
        if not target:
            return _reject("NOT_FOUND", "resource unavailable", 404)
        return FileResponse(target)

    return application


def inject_session_header(request, origin: str, token: str) -> bool:
    """Native WebView request hook. Never inject credentials for another origin."""
    # Do not forward a credential from a redirect or any pre-existing header.
    for name in tuple(request.headers):
        if name.lower() == SESSION_HEADER.lower():
            del request.headers[name]
    try:
        parsed = urlsplit(request.url)
        expected = urlsplit(origin)
        same_origin = parsed.scheme == expected.scheme and parsed.netloc == expected.netloc
        if not same_origin or parsed.username is not None or parsed.password is not None:
            return False
    except ValueError:
        return False
    request.headers[SESSION_HEADER] = token
    return True


def default_dist() -> Path:
    # Source tree and PyInstaller's bundled files use the same relative location.
    bundle = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return bundle / "web" / "dist"


class DesktopServer:
    """Own one pre-bound socket and one Uvicorn lifecycle. Never stop other processes."""

    def __init__(self, dist_dir: Path, *, state_dir=None, services=None):
        self.token = secrets.token_urlsafe(32)
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.socket.bind((HOST, 0))
            self.socket.listen()
            self.port = self.socket.getsockname()[1]
            self.origin = f"http://{HOST}:{self.port}"
            self.application = create_desktop_app(
                dist_dir, self.port, self.token, state_dir=state_dir, services=services,
            )
            self.server = uvicorn.Server(uvicorn.Config(
                self.application, host=HOST, port=self.port,
                access_log=False, proxy_headers=False, server_header=False,
                lifespan="on", ws="none", log_level="warning",
            ))
            self.thread = threading.Thread(target=self._run, name="rab-desktop-api", daemon=False)
            self.failed = False
        except BaseException:
            self.socket.close()
            raise

    @property
    def url(self):
        return self.origin + DESKTOP_PATH

    def _run(self):
        try:
            self.server.run(sockets=[self.socket])
        except BaseException:
            self.failed = True
            logger.error("desktop API stopped unexpectedly")
        finally:
            self.socket.close()

    def start(self, timeout: float = 15.0):
        self.thread.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.server.started:
                return
            if not self.thread.is_alive():
                break
            time.sleep(.05)
        self.stop()
        raise RuntimeError("desktop API startup failed")

    def request_stop(self) -> None:
        # Only called after actual native close confirmation (or startup failure).
        # Prevent reconnect and signal active owned workers before Uvicorn waits
        # for outstanding API requests and performs its lifespan shutdown.
        from app.api.routes import cancel_active_diagnosis
        cancel_active_diagnosis()
        services = getattr(self.application.state, "services", None)
        if services is not None:
            services.runtime_manager.request_shutdown()
        self.server.should_exit = True

    def stop(self) -> bool:
        self.request_stop()
        if self.thread.ident is None:
            self.socket.close()
            return True
        # Finish normal in-flight operations and the app's own shutdown hook.
        # In particular do not kill unrelated SSH/user processes or discard
        # ownership evidence to force a quick exit.
        self.thread.join()
        result = getattr(self.application.state, "runtime_shutdown_result", None)
        return not self.failed and result is not None and result.completed


def _run_shell(server: DesktopServer, webview):
    webview.settings["ALLOW_DOWNLOADS"] = False
    webview.settings["ALLOW_FILE_URLS"] = False
    webview.settings["IGNORE_SSL_ERRORS"] = False
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    webview.settings["REMOTE_DEBUGGING_PORT"] = None
    window = webview.create_window(
        "Remote AI Bridge", server.url, width=1200, height=800, min_size=(960, 640),
        resizable=True, confirm_close=True, localization=WINDOW_LOCALIZATION.copy(),
    )
    renderer_ok = False

    def verify_renderer(renderer):
        nonlocal renderer_ok
        renderer_ok = renderer == "edgechromium"
        return renderer_ok

    def prepare_request(request):
        # pywebview >=6 supports modifying request headers before transmission.
        # A foreign URL receives no authorization header.
        return inject_session_header(request, server.origin, server.token)

    window.events.initialized += verify_renderer
    window.events.request_sent += prepare_request
    # Only the actual closed event after user confirmation requests API shutdown.
    window.events.closed += server.request_stop
    # No js_api or exposed Python methods.
    webview.start(gui="edgechromium", debug=False, private_mode=True)
    if not renderer_ok:
        raise RuntimeError("Microsoft Edge WebView2 Runtime is required")


def _show_error(message: str):
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "Remote AI Bridge", 0x10)
    else:
        print(message, file=sys.stderr)


def main() -> int:
    if sys.platform != "win32":
        _show_error("Remote AI Bridge \u684c\u9762\u7248\u4ec5\u652f\u6301 Windows\u3002")
        return 1
    try:
        if importlib.metadata.version("pywebview") != "6.2.1":
            raise RuntimeError("unsupported webview version")
        import webview
    except (ImportError, RuntimeError, importlib.metadata.PackageNotFoundError):
        _show_error("\u684c\u9762\u8fd0\u884c\u73af\u5883\u4e0d\u5b8c\u6574\u3002\u8bf7\u5b89\u88c5\u5df2\u5ba1\u6838\u7684\u684c\u9762\u4f9d\u8d56\u548c Microsoft Edge WebView2 Runtime\u3002")
        return 1
    state_dir = default_desktop_state_dir()
    try:
        with desktop_instance_lock(state_dir):
            return _run_desktop(webview, state_dir)
    except DesktopInstanceRunning:
        _show_error("\u5df2\u6709 Remote AI Bridge \u684c\u9762\u7248\u5b9e\u4f8b\u6b63\u5728\u8fd0\u884c\uff0c\u8bf7\u5148\u5173\u95ed\u539f\u7a97\u53e3\u518d\u8bd5\u3002")
        return 1
    except OSError:
        _show_error("\u65e0\u6cd5\u6253\u5f00\u684c\u9762\u7248\u6570\u636e\u76ee\u5f55\u3002\u8bf7\u68c0\u67e5\u7528\u6237\u76ee\u5f55\u7684\u5199\u5165\u6743\u9650\u3002")
        return 1


def _run_desktop(webview, state_dir: Path) -> int:
    server = None
    result = 0
    try:
        server = DesktopServer(default_dist(), state_dir=state_dir)
        server.start()
        _run_shell(server, webview)
    except Exception:
        _show_error("Remote AI Bridge \u65e0\u6cd5\u542f\u52a8\u3002\u8bf7\u68c0\u67e5\u524d\u7aef\u6784\u5efa\u6587\u4ef6\u3001Windows OpenSSH \u548c Microsoft Edge WebView2 Runtime\u3002")
        result = 1
    finally:
        if server is not None and not server.stop():
            _show_error("\u9000\u51fa\u65f6\u672a\u80fd\u786e\u8ba4\u6240\u6709\u672c\u7a97\u53e3\u7ba1\u7406\u7684\u8fde\u63a5\u5747\u5df2\u5b89\u5168\u505c\u6b62\u3002\u5df2\u4fdd\u7559\u8fd0\u884c\u72b6\u6001\u8bc1\u636e\uff0c\u8bf7\u68c0\u67e5\u8fde\u63a5\u540e\u518d\u91cd\u8bd5\u3002")
            result = 1
    return result


if __name__ == "__main__":
    raise SystemExit(main())
