"""HTTP/x402 v1+v2 and MCP (JSON-RPC) client using Python stdlib only."""

from __future__ import annotations

import base64
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from . import DEFAULT_BASE_URL, __version__
from .policy import PolicyConfig, SpendLedger, evaluate_payment

USER_AGENT = f"solpay-mcp/{__version__}"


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
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, hdrs, _safe_json(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        hdrs = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        return exc.code, hdrs, _safe_json(raw)


def _safe_json(raw: str) -> Any:
    try:
        return json.loads(raw)
    except Exception:
        return {"raw": raw}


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
                res_url = res.get("url", "") if isinstance(res, dict) else str(res or "")
                return {
                    "version": int(decoded.get("x402Version", 2)),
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
                    candidate = parsed
                    source = "mcp:jsonrpc"

    if isinstance(candidate, dict) and isinstance(candidate.get("accepts"), list):
        return {
            "version": int(candidate.get("x402Version", 1)),
            "source": source,
            "accepts": candidate["accepts"],
            "invoice": str(candidate.get("invoice") or ""),
            "resource": str(candidate.get("resource") or ""),
            "raw": candidate,
        }

    return {"version": 0, "source": "none", "accepts": [], "invoice": "", "resource": "", "raw": None}


def discover(base_url: str = DEFAULT_BASE_URL, timeout: float = 10.0) -> dict[str, Any]:
    root = base_url.rstrip("/")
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


def call_free(base_url: str = DEFAULT_BASE_URL, limit: int = 3, timeout: float = 10.0) -> dict[str, Any]:
    root = base_url.rstrip("/")
    lim = max(1, min(int(limit), 50))
    status, _, body = _http_json(f"{root}/v1/free/preview?limit={lim}", timeout=timeout)
    return {"status": status, "preview": body}


def call_mcp_tool(
    base_url: str = DEFAULT_BASE_URL,
    name: str = "__list__",
    arguments: dict[str, Any] | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, str], Any]:
    root = base_url.rstrip("/")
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
    base_url: str = DEFAULT_BASE_URL,
    path: str = "/v1/pro/perp-microstructure",
    policy: PolicyConfig | None = None,
    ledger: SpendLedger | None = None,
    timeout: float = 10.0,
    record_ledger: bool = True,
) -> dict[str, Any]:
    pol = policy or PolicyConfig()
    root = base_url.rstrip("/")
    clean_path = path if path.startswith("/") else f"/{path}"
    status, hdrs, body = _http_json(f"{root}{clean_path}", timeout=timeout)
    if status != 402:
        return {
            "status": status,
            "path": clean_path,
            "payment_required": False,
            "body": body,
            "verdict": "DENY" if status >= 400 else "ALLOW",
            "reason": f"unexpected_http_{status}" if status != 200 else "resource_unlocked",
            "challenge": None,
            "accepts": [],
            "decision": None,
        }

    challenge = decode_payment_required(hdrs.get("payment-required"), body)
    invoice = hdrs.get("x-payment-invoice") or challenge.get("invoice", "")
    spent = ledger.spent_today() if ledger else 0
    decision = evaluate_payment(challenge.get("accepts"), pol, spent_today=spent)
    entry = None
    if ledger and record_ledger:
        entry = ledger.record(clean_path, decision, invoice=invoice)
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
        "spent_today_atomic": ledger.spent_today() if ledger else spent,
        "ledger_entry": entry,
    }


def run_stdio_proxy(
    base_url: str = DEFAULT_BASE_URL,
    policy: PolicyConfig | None = None,
    timeout: float = 15.0,
) -> int:
    """Line-delimited JSON-RPC stdio bridge to a remote streamable-HTTP MCP server."""
    root = base_url.rstrip("/")
    pol = policy or PolicyConfig()
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        msg = _safe_json(raw)
        if not isinstance(msg, dict):
            err = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            sys.stdout.write(json.dumps(err) + "\n")
            sys.stdout.flush()
            continue
        status, hdrs, body = _http_json(f"{root}/mcp", method="POST", payload=msg, timeout=timeout)
        if isinstance(body, dict):
            ch = decode_payment_required(hdrs.get("payment-required"), body)
            if ch.get("accepts"):
                dec = evaluate_payment(ch["accepts"], pol, spent_today=0)
                body.setdefault("_solpay_gate", dec.to_dict())
            sys.stdout.write(json.dumps(body) + "\n")
        else:
            err = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {"code": -32000, "message": f"HTTP {status}"}}
            sys.stdout.write(json.dumps(err) + "\n")
        sys.stdout.flush()
    return 0
