"""Local same-origin telemetry server for the SolPay MCP dashboard."""

from __future__ import annotations

import json
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import DEFAULT_BASE_URL
from .client import call_free, call_mcp_tool, discover, probe_pro
from .policy import PolicyConfig, SpendLedger

WEB_INDEX = Path(__file__).resolve().parent.parent / "web" / "index.html"
ALLOWED_PRO_PREFIX = "/v1/pro/"


def validate_probe_path(path: Any) -> str | None:
    if not isinstance(path, str):
        return None
    clean = path.strip()
    if ".." in clean or "\\" in clean or "\n" in clean or "\r" in clean:
        return None
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme or parsed.netloc:
        return None
    p = parsed.path
    if p == "/mcp" or (p.startswith(ALLOWED_PRO_PREFIX) and len(p) > len(ALLOWED_PRO_PREFIX)):
        return p
    return None


def make_handler(base_url: str, ledger: SpendLedger) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send(self, code: int, data: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _send_json(self, code: int, obj: Any) -> None:
            self._send(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

        def _read_json(self) -> dict[str, Any] | None:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return None
            if length <= 0 or length > 65_536:
                return None
            try:
                parsed = json.loads(self.rfile.read(length).decode("utf-8"))
                return parsed if isinstance(parsed, dict) else None
            except Exception:
                return None

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            route = parsed.path
            if route in ("/", "/index.html"):
                if not WEB_INDEX.exists():
                    self._send_json(404, {"error": "web_index_missing"})
                    return
                self._send(200, WEB_INDEX.read_bytes(), "text/html; charset=utf-8")
                return
            try:
                if route == "/api/discover":
                    self._send_json(200, discover(base_url))
                    return
                if route == "/api/preview":
                    qs = urllib.parse.parse_qs(parsed.query)
                    lim = int(qs.get("limit", ["5"])[0])
                    res = call_free(base_url, limit=lim)
                    self._send_json(200, res)
                    return
                if route == "/api/ledger":
                    qs = urllib.parse.parse_qs(parsed.query)
                    lim = int(qs.get("limit", ["25"])[0])
                    self._send_json(
                        200,
                        {"spent_today_atomic": ledger.spent_today(), "entries": ledger.recent(lim)},
                    )
                    return
                self._send_json(404, {"error": "not_found"})
            except Exception as exc:
                self._send_json(502, {"error": "upstream_error", "detail": str(exc)})

        def do_POST(self) -> None:
            route = urllib.parse.urlsplit(self.path).path
            body = self._read_json()
            if body is None:
                self._send_json(400, {"error": "invalid_json"})
                return
            try:
                if route == "/api/probe":
                    target = validate_probe_path(body.get("path"))
                    if not target:
                        self._send_json(400, {"error": "invalid_probe_path", "verdict": "DENY"})
                        return
                    max_call = body.get("max_per_call_atomic", 100_000)
                    if not isinstance(max_call, int) or isinstance(max_call, bool):
                        max_call = 100_000
                    dry_run = bool(body.get("dry_run", True))
                    pol = PolicyConfig(max_per_call_atomic=max_call, dry_run=dry_run)
                    res = probe_pro(base_url, target, policy=pol, ledger=ledger)
                    self._send_json(200, res)
                    return
                if route == "/api/mcp-call":
                    name = str(body.get("name") or "").strip()
                    args = body.get("arguments")
                    if not name or (args is not None and not isinstance(args, dict)):
                        self._send_json(400, {"error": "invalid_mcp_call"})
                        return
                    status, _, resp = call_mcp_tool(base_url, name, args)
                    self._send_json(200, {"status": status, "response": resp})
                    return
                self._send_json(404, {"error": "not_found"})
            except Exception as exc:
                self._send_json(502, {"error": "upstream_error", "detail": str(exc)})

    return Handler


def run_server(
    host: str = "127.0.0.1",
    port: int = 8790,
    base_url: str = DEFAULT_BASE_URL,
    ledger: SpendLedger | None = None,
) -> None:
    store = ledger or SpendLedger()
    httpd = ThreadingHTTPServer((host, port), make_handler(base_url, store))
    print(f"SolPay MCP dashboard listening on http://{host}:{port} -> {base_url}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
