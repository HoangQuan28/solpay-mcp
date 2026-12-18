"""Local same-origin telemetry server and built-in offline demo x402 API."""

from __future__ import annotations

import base64
import json
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import (
    DEFAULT_BASE_URL,
    DEFAULT_SOLANA_PAY_TO,
    PAYAI_SOLANA_FEE_PAYER,
    SOLANA_MAINNET_CAIP2,
    SOLANA_USDC_MINT,
    __version__,
    default_base_url,
)
from .client import call_free, call_mcp_tool, discover, probe_pro
from .policy import PolicyConfig, SpendLedger

WEB_INDEX = Path(__file__).resolve().parent / "web" / "index.html"
DEMO_PREFIX = "/demo-api"

DEMO_ENDPOINTS: tuple[dict[str, Any], ...] = (
    {
        "path": "/v1/free/status",
        "tool": "free_status",
        "amount_atomic": 0,
        "invoice": None,
        "description": "Free health/status check for the built-in local demo x402 API.",
    },
    {
        "path": "/v1/pro/perp-microstructure",
        "tool": "perp_microstructure",
        "amount_atomic": 100_000,
        "invoice": "demo-invoice-perp-microstructure",
        "description": "Solana perp funding/OI microstructure snapshot. Fits the default $0.10 per-call cap.",
    },
    {
        "path": "/v1/pro/whale-alerts",
        "tool": "whale_alerts",
        "amount_atomic": 250_000,
        "invoice": "demo-invoice-whale-alerts",
        "description": "Large-wallet flow alerts. Exceeds the default $0.10 per-call cap to demonstrate DENY.",
    },
)

DEMO_TOOLS: tuple[dict[str, Any], ...] = tuple(
    {
        "name": e["tool"],
        "description": e["description"],
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    }
    for e in DEMO_ENDPOINTS
)
PAID_BY_PATH: dict[str, dict[str, Any]] = {e["path"]: e for e in DEMO_ENDPOINTS if e["amount_atomic"] > 0}
_BY_TOOL: dict[str, dict[str, Any]] = {e["tool"]: e for e in DEMO_ENDPOINTS}


def _payment_required(invoice: str, resource: Any, accepts: list[dict[str, Any]]) -> dict[str, Any]:
    return {"x402Version": 2, "invoice": invoice, "resource": resource, "accepts": accepts}


def validate_probe_path(path: Any) -> str | None:
    if not isinstance(path, str):
        return None
    clean = path.strip()
    if len(clean) <= 1 or not clean.startswith("/"):
        return None
    decoded = clean
    for _ in range(2):
        nxt = urllib.parse.unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    for candidate in (clean, decoded):
        if candidate.startswith("//"):
            return None
        if any(bad in candidate for bad in ("..", "\\", "\n", "\r", "\x00")):
            return None
        parsed = urllib.parse.urlsplit(candidate)
        if parsed.scheme or parsed.netloc:
            return None
    return clean


def _is_pos_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def _parse_limit(query: str, default: int, hi: int = 200) -> int | None:
    raw = urllib.parse.parse_qs(query).get("limit", [str(default)])[0]
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None
    return max(1, min(val, hi))


def _catalog_entry(e: dict[str, Any]) -> dict[str, Any]:
    amt = e["amount_atomic"]
    paid = amt > 0
    return {
        "path": e["path"],
        "method": "GET",
        "price": f"${amt / 1_000_000:.2f} USDC" if paid else "free",
        "price_atomic": str(amt),
        "price_usdc": f"${amt / 1_000_000:.2f}" if paid else "$0.00",
        "requires_payment": paid,
        "description": e["description"],
    }


def _demo_accepts(amount_atomic: int) -> list[dict[str, Any]]:
    """Build a valid Solana x402 v2 payment option matching policy.py defaults."""
    return [
        {
            "scheme": "exact",
            "network": SOLANA_MAINNET_CAIP2,
            "asset": SOLANA_USDC_MINT,
            "amount": str(amount_atomic),
            "payTo": DEFAULT_SOLANA_PAY_TO,
            "maxTimeoutSeconds": 60,
            "extra": {"feePayer": PAYAI_SOLANA_FEE_PAYER},
        }
    ]


def _demo_catalog() -> dict[str, Any]:
    return {
        "x402Version": 2,
        "name": "solpay-mcp-local-demo",
        "description": "Built-in offline demo x402 API bundled with solpay-mcp.",
        "network": SOLANA_MAINNET_CAIP2,
        "asset": SOLANA_USDC_MINT,
        "payTo": DEFAULT_SOLANA_PAY_TO,
        "feePayer": PAYAI_SOLANA_FEE_PAYER,
        "endpoints": [_catalog_entry(e) for e in DEMO_ENDPOINTS],
    }


def _demo_health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "solpay-mcp-local-demo",
        "version": __version__,
        "demo": True,
        "facilitator_enabled": False,
        "facilitator": "none (local demo)",
        "network": SOLANA_MAINNET_CAIP2,
        "asset": SOLANA_USDC_MINT,
        "endpoints": [e["path"] for e in DEMO_ENDPOINTS],
    }


def _demo_server_card() -> dict[str, Any]:
    return {
        "name": "solpay-mcp-local-demo",
        "description": "Built-in offline demo x402 API bundled with solpay-mcp.",
        "version": __version__,
        "protocolVersion": "2025-06-18",
        "transport": "streamable-http",
        "tools": [dict(t) for t in DEMO_TOOLS],
        "x402": {"version": 2, "network": SOLANA_MAINNET_CAIP2, "asset": SOLANA_USDC_MINT},
    }


def _demo_preview(limit: int) -> dict[str, Any]:
    base_items = [
        {"id": "sol-perp-btc", "symbol": "BTC-PERP", "funding_rate_bps": 1.8, "open_interest_usd": 1_240_000_000},
        {"id": "sol-perp-eth", "symbol": "ETH-PERP", "funding_rate_bps": -0.6, "open_interest_usd": 640_000_000},
        {"id": "sol-perp-sol", "symbol": "SOL-PERP", "funding_rate_bps": 3.2, "open_interest_usd": 410_000_000},
        {"id": "sol-perp-jup", "symbol": "JUP-PERP", "funding_rate_bps": -1.4, "open_interest_usd": 52_000_000},
        {"id": "sol-perp-wif", "symbol": "WIF-PERP", "funding_rate_bps": 4.9, "open_interest_usd": 31_000_000},
    ]
    items = [dict(item, rank=i + 1) for i, item in enumerate(base_items[:limit])]
    return {"endpoint": "/v1/free/preview", "demo": True, "limit": limit, "count": len(items), "items": items}


def _demo_free_status() -> dict[str, Any]:
    return {
        "status": "ok",
        "demo": True,
        "service": "solpay-mcp-local-demo",
        "network": SOLANA_MAINNET_CAIP2,
        "note": "No payment required for this endpoint.",
    }


def _demo_paid_accepts(path: str) -> tuple[int, str, list[dict[str, Any]]] | None:
    e = PAID_BY_PATH.get(path)
    if e is None:
        return None
    return e["amount_atomic"], e["invoice"], _demo_accepts(e["amount_atomic"])


class _HandlerBase(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send(self, code: int, data: bytes, ctype: str, extra_headers: dict[str, str] | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        csp = (
            "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'"
            if ctype.startswith("text/html")
            else "frame-ancestors 'none'"
        )
        self.send_header("Content-Security-Policy", csp)
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, code: int, obj: Any, extra_headers: dict[str, str] | None = None) -> None:
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8", extra_headers=extra_headers)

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

    def _origin(self) -> str:
        return f"http://{self.headers.get('Host') or '127.0.0.1:8790'}"

    def _check_local_host_and_origin(self) -> bool:
        host_header = (self.headers.get("Host") or "").strip()
        try:
            hostname = urllib.parse.urlsplit("//" + host_header).hostname if host_header else None
        except ValueError:
            hostname = None
        if hostname not in ("127.0.0.1", "localhost", "::1"):
            self._send_json(403, {"error": "invalid_host"})
            return False
        if self.command == "POST":
            origin = self.headers.get("Origin")
            if origin is not None:
                try:
                    origin_netloc = urllib.parse.urlsplit(origin).netloc
                except ValueError:
                    origin_netloc = ""
                if origin_netloc.lower() != host_header.lower():
                    self._send_json(403, {"error": "cross_origin_forbidden"})
                    return False
        return True

    def _send_payment_required(self, sub_path: str) -> None:
        res = _demo_paid_accepts(sub_path)
        if res is None:
            self._send_json(404, {"error": "not_found", "path": f"{DEMO_PREFIX}{sub_path}"})
            return
        amount, invoice, accepts = res
        resource_url = f"{self._origin()}{DEMO_PREFIX}{sub_path}"
        payload = _payment_required(invoice, {"url": resource_url, "mimeType": "application/json"}, accepts)
        header = base64.b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
        body = {
            "error": "payment_required",
            "message": f"Payment required: ${amount / 1_000_000:.2f} USDC",
            **_payment_required(invoice, resource_url, accepts),
        }
        self._send_json(402, body, extra_headers={"PAYMENT-REQUIRED": header, "X-PAYMENT-INVOICE": invoice})

    def _handle_demo_get(self, sub_path: str, query: str) -> None:
        if sub_path in ("/health", "/healthz"):
            self._send_json(200, _demo_health())
            return
        if sub_path in ("/.well-known/mcp/server-card.json", "/.well-known/mcp.json", "/.well-known/mcp/server-card"):
            self._send_json(200, _demo_server_card())
            return
        if sub_path in ("/.well-known/x402", "/.well-known/x402.json", "/v1/catalog"):
            self._send_json(200, _demo_catalog())
            return
        if sub_path == "/v1/free/status":
            self._send_json(200, _demo_free_status())
            return
        if sub_path == "/v1/free/preview":
            lim = _parse_limit(query, 3, 50)
            if lim is None:
                self._send_json(400, {"error": "invalid_limit"})
                return
            self._send_json(200, _demo_preview(lim))
            return
        if sub_path in PAID_BY_PATH:
            self._send_payment_required(sub_path)
            return
        self._send_json(404, {"error": "not_found", "path": f"{DEMO_PREFIX}{sub_path}"})

    def _send_rpc(self, req_id: Any, result: Any) -> None:
        self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "result": result})

    def _handle_demo_mcp(self, body: dict[str, Any]) -> None:
        req_id = body.get("id")
        method = body.get("method")
        if method == "initialize":
            self._send_rpc(
                req_id,
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "solpay-mcp-local-demo", "version": __version__},
                },
            )
            return
        if method == "notifications/initialized":
            if "id" not in body:
                self._send(202, b"", "application/json; charset=utf-8")
            else:
                self._send_rpc(req_id, {})
            return
        if method == "ping":
            self._send_rpc(req_id, {})
            return
        if method == "tools/list":
            self._send_rpc(req_id, {"tools": [dict(t) for t in DEMO_TOOLS]})
            return
        if method == "tools/call":
            params = body.get("params") if isinstance(body.get("params"), dict) else {}
            name = str(params.get("name") or "")
            e = _BY_TOOL.get(name)
            if e is None:
                self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": f"Unknown tool: {name}"}})
                return
            if e["amount_atomic"] == 0:
                self._send_rpc(req_id, {"content": [{"type": "text", "text": json.dumps(_demo_free_status())}]})
                return
            inner = {
                "error": "payment_required",
                **_payment_required(
                    e["invoice"],
                    f"{self._origin()}{DEMO_PREFIX}{e['path']}",
                    _demo_accepts(e["amount_atomic"]),
                ),
            }
            self._send_rpc(req_id, {"content": [{"type": "text", "text": json.dumps(inner)}], "isError": True})
            return
        self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})


def make_handler(base_url: str, ledger: SpendLedger) -> type[BaseHTTPRequestHandler]:
    class Handler(_HandlerBase):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            route = parsed.path
            if route in ("/", "/index.html"):
                if not WEB_INDEX.exists():
                    self._send_json(404, {"error": "web_index_missing"})
                    return
                self._send(200, WEB_INDEX.read_bytes(), "text/html; charset=utf-8")
                return
            if route == DEMO_PREFIX or route.startswith(DEMO_PREFIX + "/"):
                sub_path = route[len(DEMO_PREFIX):] or "/"
                try:
                    self._handle_demo_get(sub_path, parsed.query)
                except Exception as exc:
                    self._send_json(500, {"error": "demo_api_error", "detail": str(exc)})
                return
            if route.startswith("/api/") and not self._check_local_host_and_origin():
                return
            if route == "/api/preview":
                lim = _parse_limit(parsed.query, 5)
                if lim is None:
                    self._send_json(400, {"error": "invalid_limit"})
                    return
                try:
                    self._send_json(200, call_free(base_url, limit=lim))
                except Exception as exc:
                    self._send_json(502, {"error": "upstream_error", "detail": str(exc)})
                return
            if route == "/api/ledger":
                lim = _parse_limit(parsed.query, 25)
                if lim is None:
                    self._send_json(400, {"error": "invalid_limit"})
                    return
                self._send_json(200, {"spent_today_atomic": ledger.spent_today(), "entries": ledger.recent(lim)})
                return
            try:
                if route == "/api/discover":
                    self._send_json(200, discover(base_url))
                    return
                self._send_json(404, {"error": "not_found"})
            except Exception as exc:
                self._send_json(502, {"error": "upstream_error", "detail": str(exc)})

        def do_POST(self) -> None:
            route = urllib.parse.urlsplit(self.path).path
            if route.startswith("/api/") and not self._check_local_host_and_origin():
                return
            body = self._read_json()
            if body is None:
                self._send_json(400, {"error": "invalid_json"})
                return
            if route == DEMO_PREFIX + "/mcp":
                try:
                    self._handle_demo_mcp(body)
                except Exception as exc:
                    self._send_json(500, {"error": "demo_api_error", "detail": str(exc)})
                return
            try:
                if route == "/api/probe":
                    target = validate_probe_path(body.get("path"))
                    if not target:
                        self._send_json(400, {"error": "invalid_probe_path", "verdict": "DENY"})
                        return
                    max_call = body.get("max_per_call_atomic", 100_000)
                    if not _is_pos_int(max_call):
                        self._send_json(400, {"error": "invalid_max_per_call", "verdict": "DENY"})
                        return
                    max_daily = body.get("max_daily_atomic", 1_000_000)
                    if not _is_pos_int(max_daily):
                        self._send_json(400, {"error": "invalid_max_daily", "verdict": "DENY"})
                        return
                    dry_run = body.get("dry_run", True)
                    if not isinstance(dry_run, bool):
                        self._send_json(400, {"error": "invalid_dry_run", "verdict": "DENY"})
                        return
                    pol = PolicyConfig.from_env(max_per_call_atomic=max_call, max_daily_atomic=max_daily, dry_run=dry_run)
                    self._send_json(200, probe_pro(base_url, target, policy=pol, ledger=ledger))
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
    base_url: str | None = None,
    ledger: SpendLedger | None = None,
) -> None:
    effective_url = (base_url or default_base_url()).rstrip("/")
    store = ledger or SpendLedger()

    class _Server(ThreadingHTTPServer):
        allow_reuse_address = True

    httpd = _Server((host, port), BaseHTTPRequestHandler)
    actual_port = httpd.server_address[1]
    # If the caller kept the default local demo URL but picked a different port
    # (including --port 0), point the gate at the port actually listening.
    if effective_url == DEFAULT_BASE_URL and actual_port != 8790:
        effective_url = f"http://127.0.0.1:{actual_port}{DEMO_PREFIX}"
    httpd.RequestHandlerClass = make_handler(effective_url, store)
    print(f"SolPay MCP dashboard listening on http://{host}:{actual_port} -> {effective_url}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
