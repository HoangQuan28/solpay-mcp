"""Command-line interface for SolPay MCP."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
from typing import Any

from . import DEFAULT_BASE_URL, default_base_url
from .client import call_free, call_mcp_tool, discover, probe_pro, run_stdio_proxy
from .policy import PolicyConfig, SpendLedger
from .server import run_server, validate_probe_path


def _emit(data: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(data, ensure_ascii=False))


def _add_policy_args(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("--max-per-call", type=int, default=100_000, help="Max atomic USDC per call")
    sp.add_argument("--max-daily", type=int, default=1_000_000, help="Max atomic USDC per UTC day")
    sp.add_argument("--live-gate", action="store_true", help="Evaluate with dry_run=False (still never broadcasts tx)")
    sp.add_argument("--no-record", action="store_true", help="Do not write to local SQLite ledger")
    sp.add_argument("--allow-pay-to", default=None, help="Comma-separated allowed payTo addresses")
    sp.add_argument("--allow-fee-payer", default=None, help="Comma-separated allowed feePayer addresses")


def _csv(value: str | None) -> tuple[str, ...] | None:
    if not value:
        return None
    items = tuple(v.strip() for v in value.split(",") if v.strip())
    return items or None


def _build_policy(args: argparse.Namespace) -> PolicyConfig:
    return PolicyConfig.from_env(
        max_per_call_atomic=args.max_per_call,
        max_daily_atomic=args.max_daily,
        dry_run=not args.live_gate,
        allowed_pay_to=_csv(args.allow_pay_to),
        allowed_fee_payers=_csv(args.allow_fee_payer),
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="solpay-mcp", description="Fail-closed Solana x402 MCP client & gate.")
    p.add_argument(
        "--base-url",
        default=None,
        help=f"x402 MCP base URL (default: $SOLPAY_BASE_URL or {DEFAULT_BASE_URL})",
    )
    p.add_argument("--json", action="store_true", help="Pretty-print JSON output")
    sub = p.add_subparsers(dest="cmd", required=True)

    def _sub(name: str, **kwargs: Any) -> argparse.ArgumentParser:
        sp = sub.add_parser(name, **kwargs)
        # Also accept --json after the subcommand; SUPPRESS keeps the global value when omitted.
        sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Pretty-print JSON output")
        return sp

    _sub("discover", help="Discover server health, MCP server card, and MCP tools")

    pv = _sub("preview", help="Fetch free preview snapshot")
    pv.add_argument("--limit", type=int, default=3)

    pr = _sub("probe", help="Probe a pro x402 endpoint through the fail-closed policy gate")
    pr.add_argument("path", nargs="?", default="/v1/pro/perp-microstructure")
    _add_policy_args(pr)

    _sub("mcp-tools", help="List MCP tools")

    mc = _sub("mcp-call", help="Call an MCP tool")
    mc.add_argument("name")
    mc.add_argument("--args", default="{}", help="JSON object of tool arguments")

    sd = _sub("stdio", help="Run stdio-to-HTTP MCP proxy")
    _add_policy_args(sd)

    sv = _sub("serve", help="Run local telemetry dashboard server")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8790)

    return p


def _run(args: argparse.Namespace) -> int:
    if args.cmd == "discover":
        _emit(discover(args.base_url), args.json)
        return 0
    if args.cmd == "preview":
        _emit(call_free(args.base_url, limit=args.limit), args.json)
        return 0
    if args.cmd == "probe":
        if args.live_gate and args.no_record:
            _emit({"error": "live_gate_requires_recording"}, args.json)
            return 2
        target = validate_probe_path(args.path)
        if not target:
            _emit({"error": "invalid_probe_path", "verdict": "DENY"}, args.json)
            return 2
        ledger = SpendLedger()
        res = probe_pro(args.base_url, target, policy=_build_policy(args), ledger=ledger, record_ledger=not args.no_record)
        _emit(res, args.json)
        return 0 if res.get("verdict") in ("ALLOW", "DRY_RUN_ALLOW") else 1
    if args.cmd == "mcp-tools":
        _, _, resp = call_mcp_tool(args.base_url, "__list__")
        _emit(resp, args.json)
        return 0
    if args.cmd == "mcp-call":
        try:
            parsed_args = json.loads(args.args)
        except json.JSONDecodeError:
            parsed_args = None
        if not isinstance(parsed_args, dict):
            _emit({"error": "invalid_args"}, args.json)
            return 2
        status, _, resp = call_mcp_tool(args.base_url, args.name, parsed_args)
        _emit({"status": status, "response": resp}, args.json)
        is_err = isinstance(resp, dict) and (
            "error" in resp
            or (isinstance(resp.get("result"), dict) and bool(resp["result"].get("isError")))
        )
        return 1 if status != 200 or is_err else 0
    if args.cmd == "stdio":
        if args.live_gate and args.no_record:
            _emit({"error": "live_gate_requires_recording"}, args.json)
            return 2
        return run_stdio_proxy(
            args.base_url,
            policy=_build_policy(args),
            ledger=SpendLedger(),
            record_ledger=not args.no_record,
        )
    if args.cmd == "serve":
        run_server(host=args.host, port=args.port, base_url=args.base_url)
        return 0
    return 2


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.base_url = args.base_url or default_base_url()
    try:
        return _run(args)
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
        _emit({"error": "network_error", "detail": str(exc)}, args.json)
        return 1


if __name__ == "__main__":
    sys.exit(main())
