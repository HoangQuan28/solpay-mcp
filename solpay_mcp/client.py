"""HTTP/x402 v1+v2 and MCP (JSON-RPC) client using Python stdlib only."""

from __future__ import annotations

import base64
import json
import sys
import urllib.error
import urllib.request
from typing import Any

from . import __version__, default_base_url
from .policy import PolicyConfig, SpendLedger, evaluate_payment

USER_AGENT = f"solpay-mcp/{__version__}"
MAX_RESPONSE_BYTES = 1_048_576


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a: Any, **kw: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _http_json(
    url: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, str], Any]:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            chunk = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(chunk) > MAX_RESPONSE_BYTES:
                raise ValueError("response_too_large")
            raw = chunk.decode("utf-8", errors="replace")
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, hdrs, _safe_json(raw)
    except urllib.error.HTTPError as exc:
        chunk = exc.read(MAX_RESPONSE_BYTES + 1)
        if len(chunk) > MAX_RESPONSE_BYTES:
            raise ValueError("response_too_large")
        raw = chunk.decode("utf-8", errors="replace")
        hdrs = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        return exc.code, hdrs, _safe_json(raw)


def _safe_json(raw: str) -> Any:
    if raw == "":
        return None
    try:
        return json.loads(raw)
    except Exception:
        return {"raw": raw}


def _safe_int(val: Any, default: int) -> int:
    if isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def decode_payment_required(
    header_b64: str | None = None,
    body: Any = None,
) -> dict[str, Any]:
    """Decode x402 v2 base64 header, v1 JSON body, or MCP JSON-RPC error text."""
    # 1. Prefer strict x402 v2 PAYMENT-REQUIRED base64 header.
    if header_b64 and isinstance(header_b64, str):
        try:
            padded = header_b64.strip()
            padded += "=" * ((4 - len(padded) % 4) % 4)
            decoded = json.loads(base64.b64decode(padded).decode("utf-8"))
            if isinstance(decoded, dict) and isinstance(decoded.get("accepts"), list):
                res = decoded.get("resource")
                res_url = str(res.get("url") or "") if isinstance(res, dict) else str(res or "")
                return {
                    "version": _safe_int(decoded.get("x402Version", 2), 2),
                    "source": "header:payment-required",
                    "accepts": decoded["accepts"],
                    "invoice": str(decoded.get("invoice") or (body.get("invoice") if isinstance(body, dict) else "") or ""),
                    "resource": res_url,
                    "raw": decoded,
                }
        except Exception:
            pass

    # 2. Check direct JSON body or nested MCP JSON-RPC result.content[0].text.
    candidate = body
    source = "body:json"
    if isinstance(body, dict) and "result" in body and isinstance(body["result"], dict):
        content = body["result"].get("content")
        if isinstance(content, list) and content and isinstance(content[0], dict):
            txt = content[0].get("text")
            if isinstance(txt, str):
                parsed = _safe_json(txt)
                if isinstance(parsed, dict) and parsed.get("error") == "payment_required":
                    return {
                        "version": _safe_int(parsed.get("x402Version"), 1),
                        "source": "mcp:jsonrpc",
                        "accepts": parsed["accepts"] if isinstance(parsed.get("accepts"), list) else [],
                        "invoice": str(parsed.get("invoice") or ""),
                        "resource": str(parsed.get("resource") or ""),
                        "raw": parsed,
                        "is_payment_error": True,
                    }

    if isinstance(candidate, dict) and isinstance(candidate.get("accepts"), list):
        return {
            "version": _safe_int(candidate.get("x402Version", 1), 1),
            "source": source,
            "accepts": candidate["accepts"],
            "invoice": str(candidate.get("invoice") or ""),
            "resource": str(candidate.get("resource") or ""),
            "raw": candidate,
        }

    return {"version": 0, "source": "none", "accepts": [], "invoice": "", "resource": "", "raw": None}


def discover(base_url: str | None = None, timeout: float = 10.0) -> dict[str, Any]:
    root = (base_url or default_base_url()).rstrip("/")
    h_status, _, health = _http_json(f"{root}/health", timeout=timeout)
    c_status, _, card = _http_json(f"{root}/.well-known/mcp/server-card.json", timeout=timeout)
    if c_status != 200 or not isinstance(card, dict) or "name" not in card:
        c_status, _, card = _http_json(f"{root}/.well-known/mcp.json", timeout=timeout)
    t_status, _, tools_resp = call_mcp_tool(root, "__list__", None, timeout=timeout)
    tools = []
    if isinstance(tools_resp, dict):
        tools = tools_resp.get("result", {}).get("tools", []) if isinstance(tools_resp.get("result"), dict) else []
    return {
        "base_url": root,
        "health_status": h_status,
        "health": health,
        "server_card_status": c_status,
        "server_card": card,
        "tools_status": t_status,
        "tools": tools,
        "tool_count": len(tools),
    }


def call_free(base_url: str | None = None, limit: int = 3, timeout: float = 10.0) -> dict[str, Any]:
    root = (base_url or default_base_url()).rstrip("/")
    lim = max(1, min(int(limit), 50))
    status, _, body = _http_json(f"{root}/v1/free/preview?limit={lim}", timeout=timeout)
    return {"status": status, "preview": body}


def call_mcp_tool(
    base_url: str | None = None,
    name: str = "__list__",
    arguments: dict[str, Any] | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, str], Any]:
    root = (base_url or default_base_url()).rstrip("/")
    if name == "__list__":
        req = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    else:
        req = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }
    return _http_json(f"{root}/mcp", method="POST", payload=req, timeout=timeout)


def probe_pro(
    base_url: str | None = None,
    path: str = "/v1/pro/perp-microstructure",
    policy: PolicyConfig | None = None,
    ledger: SpendLedger | None = None,
    timeout: float = 10.0,
    record_ledger: bool = True,
) -> dict[str, Any]:
    pol = policy or PolicyConfig()
    root = (base_url or default_base_url()).rstrip("/")
    clean_path = path if path.startswith("/") else f"/{path}"
    status, hdrs, body = _http_json(f"{root}{clean_path}", timeout=timeout)
    if status != 402:
        return {
            "status": status,
            "path": clean_path,
            "payment_required": False,
            "body": body,
            "verdict": "ALLOW" if status == 200 else "DENY",
            "reason": "resource_unlocked" if status == 200 else f"unexpected_http_{status}",
            "challenge": None,
            "accepts": [],
            "decision": None,
        }

    challenge = decode_payment_required(hdrs.get("payment-required"), body)
    invoice = hdrs.get("x-payment-invoice") or challenge.get("invoice", "")
    if ledger:
        decision, entry, spent = ledger.evaluate_and_record(
            clean_path,
            challenge.get("accepts"),
            pol,
            invoice=invoice,
            record=record_ledger,
        )
    else:
        decision = evaluate_payment(challenge.get("accepts"), pol, spent_today=0)
        entry, spent = None, 0
    return {
        "status": 402,
        "path": clean_path,
        "payment_required": True,
        "invoice": invoice,
        "x402_version": challenge.get("version"),
        "challenge": challenge.get("raw"),
        "challenge_source": challenge.get("source"),
        "accepts": challenge.get("accepts", []),
        "policy": pol.to_dict(),
        "decision": decision.to_dict(),
        "verdict": decision.verdict,
        "reason": decision.reason,
        "spent_today_atomic": spent,
        "ledger_entry": entry,
    }


def run_stdio_proxy(
    base_url: str | None = None,
    policy: PolicyConfig | None = None,
    ledger: SpendLedger | None = None,
    record_ledger: bool = True,
    timeout: float = 15.0,
) -> int:
    """Line-delimited JSON-RPC stdio bridge to a remote streamable-HTTP MCP server."""
    root = (base_url or default_base_url()).rstrip("/")
    pol = policy or PolicyConfig()
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            msg = None
        if not isinstance(msg, dict):
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue
        try:
            status, hdrs, body = _http_json(f"{root}/mcp", method="POST", payload=msg, timeout=timeout)
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
            if "id" in msg:
                err = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32000, "message": str(exc)}}
                sys.stdout.write(json.dumps(err) + "\n")
                sys.stdout.flush()
            continue
        ch = decode_payment_required(hdrs.get("payment-required"), body)
        is_rpc = (
            isinstance(body, dict)
            and body.get("jsonrpc") == "2.0"
            and "id" in body
            and ("result" in body or "error" in body)
        )
        is_pay = bool(status == 402 or ch.get("accepts") or ch.get("is_payment_error"))
        if not is_rpc:
            if "id" not in msg and body is None and not is_pay:
                continue
            body = {
                "jsonrpc": "2.0",
                "id": msg.get("id"),
                "error": {"code": -32000, "message": "payment_required" if is_pay else f"HTTP {status}"},
            }
        body.pop("_solpay_gate", None)
        if is_pay:
            if ledger is not None:
                dec = ledger.evaluate_and_record(
                    str(ch.get("resource") or "/mcp"),
                    ch.get("accepts") or [],
                    pol,
                    invoice=ch.get("invoice", ""),
                    record=record_ledger,
                )[0]
            else:
                dec = evaluate_payment(ch.get("accepts") or [], pol, spent_today=0)
            body["_solpay_gate"] = dec.to_dict()
        sys.stdout.write(json.dumps(body) + "\n")
        sys.stdout.flush()
    return 0
