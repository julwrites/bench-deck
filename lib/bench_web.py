"""Zero-dependency HTTP/SSE remote control server and token auth for Bench Deck PWA.

Serves the installable tablet/phone PWA from web/, authenticates clients using a
host-local token stored strictly outside git (~/.config/bench-deck/secrets.json),
and dispatches only allowlisted action IDs from config/macropad.json.
"""
from __future__ import annotations

import hmac
import http.cookies
import json
import os
import queue
import secrets
import socket
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from bench_actions import (
    REPO_ROOT,
    execute_action,
    execute_cmd,
    find_action,
    get_config_dir,
    get_config_path,
    get_sock_path,
    load_config,
    public_manifest,
    resolve_bin,
)
from bench_qr import render_svg as render_qr_svg, render_terminal as render_qr_terminal

WEB_DIR = REPO_ROOT / "web"
SESSION_COOKIE = "bench_session"
MAX_TEXT_LEN = 2000
MAX_BODY_BYTES = 16384

STATIC_FILES: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json; charset=utf-8"),
    "/sw.js": ("sw.js", "application/javascript; charset=utf-8"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/icon-maskable.svg": ("icon-maskable.svg", "image/svg+xml"),
    "/alu-grain.svg": ("alu-grain.svg", "image/svg+xml"),
    "/pbt-grain.svg": ("pbt-grain.svg", "image/svg+xml"),
}


def get_secrets_path() -> Path:
    override = os.environ.get("BENCH_SECRETS_FILE")
    if override:
        return Path(os.path.expanduser(override))
    return get_config_dir() / "secrets.json"


def _write_secrets_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, path)
    os.chmod(path, 0o600)


def load_or_create_token(secrets_path: Path | None = None, rotate: bool = False) -> str:
    path = secrets_path if secrets_path is not None else get_secrets_path()
    if not rotate and path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            token = data.get("api_token")
            if isinstance(token, str) and len(token) >= 24:
                return token
        except Exception:
            pass

    token = secrets.token_urlsafe(32)
    payload = {
        "api_token": token,
        "created_at": int(time.time()),
    }
    _write_secrets_atomic(path, payload)
    return token


def detect_lan_ip() -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        return None
    return None


def print_qr_if_available(url: str) -> None:
    try:
        print(render_qr_terminal(url))
    except Exception:
        pass


def build_pairing_info(
    host_header: str,
    port: int,
    token: str,
    is_https: bool = False,
) -> dict[str, Any]:
    scheme = "https" if is_https else "http"
    lan_ip = detect_lan_ip()
    local_url = f"http://127.0.0.1:{port}/?pair={token}"
    lan_url = f"http://{lan_ip}:{port}/?pair={token}" if lan_ip else None

    clean_host = (host_header or "").strip()
    hostname_only = clean_host.split(":", 1)[0].strip("[]").lower()
    is_loopback = hostname_only in ("", "127.0.0.1", "localhost", "::1")

    if not is_loopback:
        pairing_url = f"{scheme}://{clean_host}/?pair={token}"
    elif lan_url:
        pairing_url = lan_url
    else:
        pairing_url = local_url

    return {
        "pairing_url": pairing_url,
        "lan_url": lan_url,
        "local_url": local_url,
        "lan_ip": lan_ip,
    }


class EventBroker:
    """Thread-safe Server-Sent Events pub/sub broker for connected PWA clients."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[tuple[str, dict[str, Any]]]] = set()

    def subscribe(self) -> queue.Queue[tuple[str, dict[str, Any]]]:
        q: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(maxsize=32)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[tuple[str, dict[str, Any]]]) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def publish(self, event: str, data: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait((event, data))
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait((event, data))
                except queue.Empty:
                    pass


class BenchWebServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        token: str,
        config_path: Path | None = None,
        web_dir: Path | None = None,
    ) -> None:
        self.api_token = token
        self.config_path = config_path if config_path is not None else get_config_path()
        self.web_dir = web_dir if web_dir is not None else WEB_DIR
        self.broker = EventBroker()
        self._stop_watcher = threading.Event()
        self._watcher_thread = threading.Thread(target=self._watch_state, daemon=True)
        super().__init__(server_address, BenchWebHandler)
        self._watcher_thread.start()

    def _config_mtime(self) -> float:
        try:
            return self.config_path.stat().st_mtime
        except OSError:
            return 0.0

    def _agy_connected(self) -> bool:
        sock_path = Path(get_sock_path())
        return sock_path.exists()

    def _watch_state(self) -> None:
        last_mtime = self._config_mtime()
        last_connected = self._agy_connected()
        while not self._stop_watcher.wait(0.5):
            cur_mtime = self._config_mtime()
            cur_connected = self._agy_connected()
            if cur_mtime != last_mtime:
                last_mtime = cur_mtime
                self.broker.publish("reload", {"config_mtime": cur_mtime})
            if cur_connected != last_connected:
                last_connected = cur_connected
                self.broker.publish("agy", {"agy_connected": cur_connected})

    def server_close(self) -> None:
        self._stop_watcher.set()
        super().server_close()


class BenchWebHandler(BaseHTTPRequestHandler):
    server: BenchWebServer  # type: ignore[assignment]
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("BENCH_WEB_QUIET") == "1":
            return
        super().log_message(fmt, *args)

    def _is_https(self) -> bool:
        return self.headers.get("X-Forwarded-Proto", "").lower() == "https"

    def _bearer_token(self) -> str | None:
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            return auth[7:].strip()
        return None

    def _cookie_token(self) -> str | None:
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return None
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(raw_cookie)
        except http.cookies.CookieError:
            return None
        morsel = jar.get(SESSION_COOKIE)
        return morsel.value if morsel else None

    def _token_valid(self, candidate: str | None) -> bool:
        if not candidate:
            return False
        return hmac.compare_digest(candidate, self.server.api_token)

    def _check_auth(self, require_csrf_header: bool = False) -> tuple[bool, int, str]:
        bearer = self._bearer_token()
        if bearer is not None:
            if self._token_valid(bearer):
                return True, HTTPStatus.OK, ""
            return False, HTTPStatus.UNAUTHORIZED, "Invalid bearer token"

        cookie_tok = self._cookie_token()
        if self._token_valid(cookie_tok):
            if require_csrf_header and self.headers.get("X-Bench-Client") != "pwa":
                return False, HTTPStatus.FORBIDDEN, "Missing X-Bench-Client header"
            return True, HTTPStatus.OK, ""

        return False, HTTPStatus.UNAUTHORIZED, "Authentication required"

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        extra_headers: list[tuple[str, str]] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _drain_body(self) -> None:
        if getattr(self, "_body_consumed", False):
            return
        self._body_consumed = True
        length_str = self.headers.get("Content-Length", "0")
        try:
            length = int(length_str)
        except ValueError:
            self.close_connection = True
            return
        if length <= 0:
            return
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            return
        self.rfile.read(length)

    def _read_json_body(self) -> tuple[dict[str, Any] | None, str | None]:
        self._body_consumed = True
        length_str = self.headers.get("Content-Length", "0")
        try:
            length = int(length_str)
        except ValueError:
            self.close_connection = True
            return None, "Invalid Content-Length"
        if length < 0 or length > MAX_BODY_BYTES:
            self.close_connection = True
            return None, "Request body too large"
        if length == 0:
            return {}, None
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            return None, "Invalid JSON payload"
        if not isinstance(parsed, dict):
            return None, "JSON payload must be an object"
        return parsed, None

    def _serve_static(self, path: str) -> None:
        entry = STATIC_FILES.get(path)
        if entry is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        filename, content_type = entry
        file_path = self.server.web_dir / filename
        if not file_path.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Asset missing"})
            return
        data = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self._send_security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _serve_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self._send_security_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        q = self.server.broker.subscribe()
        try:
            hello = json.dumps({"agy_connected": self.server._agy_connected()})
            self.wfile.write(f"event: hello\ndata: {hello}\n\n".encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    event, data = q.get(timeout=15.0)
                    msg = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.server.broker.unsubscribe(q)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        if path == "/api/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return

        if path == "/api/manifest":
            ok, status, err = self._check_auth(require_csrf_header=False)
            if not ok:
                self._send_json(status, {"error": err})
                return
            try:
                cfg = load_config(self.server.config_path)
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Config error: {exc}"})
                return
            manifest = public_manifest(cfg)
            manifest["agy_connected"] = self.server._agy_connected()
            manifest["config_mtime"] = self.server._config_mtime()
            self._send_json(HTTPStatus.OK, manifest)
            return

        if path == "/api/pair":
            ok, status, err = self._check_auth(require_csrf_header=False)
            if not ok:
                self._send_json(status, {"error": err})
                return
            info = build_pairing_info(
                self.headers.get("Host", ""),
                self.server.server_address[1],
                self.server.api_token,
                is_https=self._is_https(),
            )
            self._send_json(HTTPStatus.OK, info)
            return

        if path == "/api/pair/qr.svg":
            ok, status, err = self._check_auth(require_csrf_header=False)
            if not ok:
                self._send_json(status, {"error": err})
                return
            info = build_pairing_info(
                self.headers.get("Host", ""),
                self.server.server_address[1],
                self.server.api_token,
                is_https=self._is_https(),
            )
            svg_bytes = render_qr_svg(info["pairing_url"]).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self._send_security_headers()
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(svg_bytes)))
            self.end_headers()
            self.wfile.write(svg_bytes)
            return

        if path == "/api/events":
            ok, status, err = self._check_auth(require_csrf_header=False)
            if not ok:
                self._send_json(status, {"error": err})
                return
            self._serve_sse()
            return

        if path.startswith("/api/"):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})
            return

        self._serve_static(path)

    def do_POST(self) -> None:
        self._body_consumed = False
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        if path == "/api/session":
            token = self._bearer_token()
            if not token:
                body, err = self._read_json_body()
                if err:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": err})
                    return
                if body and isinstance(body.get("token"), str):
                    token = body["token"].strip()
            else:
                self._drain_body()
            if not self._token_valid(token):
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid pairing token"})
                return
            cookie_parts = [
                f"{SESSION_COOKIE}={self.server.api_token}",
                "HttpOnly",
                "SameSite=Strict",
                "Path=/",
                "Max-Age=2592000",
            ]
            if self._is_https():
                cookie_parts.append("Secure")
            self._send_json(
                HTTPStatus.OK,
                {"authenticated": True},
                extra_headers=[("Set-Cookie", "; ".join(cookie_parts))],
            )
            return

        if path.startswith("/api/actions/"):
            self._drain_body()
            ok, status, err = self._check_auth(require_csrf_header=True)
            if not ok:
                self._send_json(status, {"error": err})
                return
            action_id = urllib.parse.unquote(path[len("/api/actions/"):]).strip()
            if not action_id or "/" in action_id or "\\" in action_id:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown action ID"})
                return
            try:
                cfg = load_config(self.server.config_path)
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Config error: {exc}"})
                return
            action = find_action(cfg, action_id)
            if action is None:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown action ID: {action_id}"})
                return
            rc, out, stderr = execute_action(action, timeout=10)
            result = {
                "ok": rc == 0,
                "id": action["id"],
                "label": action.get("label", action["id"]),
                "returncode": rc,
                "output": out,
                "error": stderr,
            }
            summary = (out or result["label"]).splitlines()[-1] if rc == 0 else (stderr or f"exit {rc}").splitlines()[-1]
            self.server.broker.publish(
                "status",
                {
                    "ok": rc == 0,
                    "id": action["id"],
                    "message": f"{'✓' if rc == 0 else '✗'} {summary}",
                },
            )
            self._send_json(HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_GATEWAY, result)
            return

        if path == "/api/text":
            ok, status, err = self._check_auth(require_csrf_header=True)
            if not ok:
                self._drain_body()
                self._send_json(status, {"error": err})
                return
            body, body_err = self._read_json_body()
            if body_err or body is None:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": body_err or "Invalid body"})
                return
            raw_text = body.get("text")
            if not isinstance(raw_text, str):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Field 'text' must be a string"})
                return
            cleaned = raw_text.replace("\r", " ").replace("\n", " ").strip()
            if not cleaned:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Text cannot be empty"})
                return
            if len(cleaned) > MAX_TEXT_LEN:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Text exceeds {MAX_TEXT_LEN} characters"})
                return
            bench_send = resolve_bin("bench-send")
            rc, out, stderr = execute_cmd([bench_send, "text", cleaned], timeout=10)
            result = {
                "ok": rc == 0,
                "returncode": rc,
                "output": out,
                "error": stderr,
            }
            self.server.broker.publish(
                "status",
                {
                    "ok": rc == 0,
                    "id": "text",
                    "message": f"✓ Sent: {cleaned[:40]}" if rc == 0 else f"✗ {stderr or f'exit {rc}'}",
                },
            )
            self._send_json(HTTPStatus.OK if rc == 0 else HTTPStatus.BAD_GATEWAY, result)
            return

        self._drain_body()
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})

    def do_DELETE(self) -> None:
        self._body_consumed = False
        self._drain_body()
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/api/session":
            self._send_json(
                HTTPStatus.OK,
                {"authenticated": False},
                extra_headers=[
                    ("Set-Cookie", f"{SESSION_COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")
                ],
            )
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})
