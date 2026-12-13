"""Standalone Local Real-Time Web Dashboard (`ak ui`).

Hardened against CSRF (`X-AK-CSRF` per-launch token + `Content-Type: application/json`),
DNS rebinding (`Host` loopback allowlist), arbitrary filesystem path access (restricted to
registered project roots), and unbounded request bodies (`<= 64 KiB`).
"""

from __future__ import annotations

import json
import secrets
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from agent_kit.telemetry.events import collect_dashboard_state, list_registered_projects
from agent_kit.ui.app_template import MISSION_CONTROL_HTML
from agent_kit.ui.mcp_server import execute_mcp_tool

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
MAX_POST_BYTES = 65_536


def _allowed_repos(default_repo: Path) -> set[Path]:
    allowed = {default_repo.resolve()}
    for item in list_registered_projects(default_repo):
        p = Path(item["path"]).resolve()
        if p.is_dir():
            allowed.add(p)
    return allowed


def create_handler(default_repo: Path, csrf_token: str | None = None) -> type[BaseHTTPRequestHandler]:
    default_repo = default_repo.resolve()
    active_csrf = csrf_token if csrf_token is not None else secrets.token_urlsafe(32)
    rendered_html = MISSION_CONTROL_HTML.replace("__AK_CSRF_TOKEN__", active_csrf).encode("utf-8")

    class MissionControlHandler(BaseHTTPRequestHandler):
        server_csrf_token = active_csrf

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _check_host_header(self) -> bool:
            host_hdr = (self.headers.get("Host") or "").strip().lower()
            if not host_hdr:
                return False
            # Strip `:port` for IPv4/localhost while handling `[::1]:port`
            if host_hdr.startswith("["):
                host_only = host_hdr.split("]")[0] + "]"
            else:
                host_only = host_hdr.split(":")[0]
            return host_only in LOOPBACK_HOSTS

        def _add_security_headers(self) -> None:
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
            )
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")

        def _send_json(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._add_security_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _resolve_allowed_repo(self, raw_repo: str) -> Path:
            if not raw_repo.strip():
                return default_repo
            candidate = Path(raw_repo).resolve()
            if candidate not in _allowed_repos(default_repo):
                raise PermissionError(f"Repository {candidate} is not registered with Agent Kit.")
            return candidate

        def do_GET(self) -> None:  # noqa: N802
            if not self._check_host_header():
                self._send_json({"error": "Forbidden Host header (loopback required)"}, status=403)
                return

            parsed = urllib.parse.urlparse(self.path)
            if parsed.path in {"/", "/index.html"}:
                self.send_response(HTTPStatus.OK)
                self._add_security_headers()
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(rendered_html)))
                self.end_headers()
                self.wfile.write(rendered_html)
                return

            qs = urllib.parse.parse_qs(parsed.query)
            repo_str = (qs.get("repo") or [""])[0]
            try:
                target_repo = self._resolve_allowed_repo(repo_str)
            except PermissionError as exc:
                self._send_json({"error": str(exc)}, status=403)
                return

            if parsed.path == "/api/state":
                task_id = (qs.get("task") or [""])[0].strip() or None
                self._send_json(collect_dashboard_state(target_repo, selected_task_id=task_id))
                return

            if parsed.path == "/api/events/stream":
                self.send_response(HTTPStatus.OK)
                self._add_security_headers()
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                ev_file = target_repo / ".ai" / "events.jsonl"
                last_mtime = ev_file.stat().st_mtime_ns if ev_file.is_file() else 0
                try:
                    while True:
                        time.sleep(1.5)
                        cur_mtime = ev_file.stat().st_mtime_ns if ev_file.is_file() else 0
                        if cur_mtime != last_mtime:
                            last_mtime = cur_mtime
                            self.wfile.write(b'data: {"updated": true}\n\n')
                            self.wfile.flush()
                        else:
                            self.wfile.write(b": heartbeat\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            self._send_json({"error": "Not found"}, status=404)

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_host_header():
                self._send_json({"error": "Forbidden Host header"}, status=403)
                return

            ctype = (self.headers.get("Content-Type") or "").lower()
            if not ctype.startswith("application/json"):
                self._send_json({"error": "Content-Type must be application/json"}, status=415)
                return

            client_csrf = self.headers.get("X-AK-CSRF") or ""
            if not secrets.compare_digest(client_csrf, active_csrf):
                self._send_json({"error": "Invalid or missing X-AK-CSRF token"}, status=403)
                return

            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send_json({"error": "Invalid Content-Length"}, status=400)
                return
            if length < 0 or length > MAX_POST_BYTES:
                self._send_json({"error": "Payload too large"}, status=413)
                return

            raw = self.rfile.read(length).decode("utf-8", errors="replace") if length > 0 else "{}"
            try:
                payload = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                self._send_json({"error": "Invalid JSON body"}, status=400)
                return
            if not isinstance(payload, dict):
                self._send_json({"error": "JSON body must be an object"}, status=400)
                return

            try:
                target_repo = self._resolve_allowed_repo(str(payload.get("repo_root") or ""))
            except PermissionError as exc:
                self._send_json({"error": str(exc)}, status=403)
                return
            payload["repo_root"] = str(target_repo)

            route_map = {
                "/api/search": "ak_app_search_memory",
                "/api/approve": "ak_app_approve_proposal",
                "/api/reject": "ak_app_reject_proposal",
                "/api/rollback": "ak_app_rollback_memory",
            }
            tool_name = route_map.get(self.path)
            if not tool_name:
                self._send_json({"error": f"Unknown endpoint {self.path}"}, status=404)
                return

            try:
                res = execute_mcp_tool(tool_name, payload)
                self._send_json(res.get("structuredContent", res))
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)

    return MissionControlHandler


def run_web_dashboard(
    repo_root: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = False,
) -> None:
    if host.lower() not in LOOPBACK_HOSTS:
        raise ValueError(
            f"Refusing non-loopback host {host!r}: Mission Control binds strictly to localhost/127.0.0.1."
        )
    server = ThreadingHTTPServer((host, port), create_handler(repo_root))
    url = f"http://{host}:{server.server_port}"
    print(f"Agent Kit Mission Control running at {url} (watching {repo_root.resolve()})")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
