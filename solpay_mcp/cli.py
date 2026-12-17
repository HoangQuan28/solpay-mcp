"""Command-line interface for SolPay MCP."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import DEFAULT_BASE_URL
from .client import call_free, call_mcp_tool, discover, probe_pro, run_stdio_proxy
from .policy import PolicyConfig, SpendLedger
from .server import run_server, validate_probe_path


def _emit(data: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(data, ensure_ascii=False))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="solpay-mcp", description="Fail-closed Solana x402 MCP client & gate.")
    p.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Remote x402 MCP base URL")
    p.add_argument("--json", action="store_true", help="Pretty-print JSON output")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("discover", help="Discover server health, SEP-2127 card, and MCP tools")

    pv = sub.add_parser("preview", help="Fetch free preview snapshot")
    pv.add_argument("--limit", type=int, default=3)

    pr = sub.add_parser("probe", help="Probe a pro x402 endpoint through the fail-closed policy gate")
    pr.add_argument("path", nargs="?", default="/v1/pro/perp-microstructure")
    pr.add_argument("--max-per-call", type=int, default=100_000, help="Max atomic USDC per call")
    pr.add_argument("--max-daily", type=int, default=1_000_000, help="Max atomic USDC per UTC day")
    pr.add_argument("--live-gate", action="store_true", help="Evaluate with dry_run=False (still never broadcasts tx)")
    pr.add_argument("--no-record", action="store_true", help="Do not write to local SQLite ledger")

    sub.add_parser("mcp-tools", help="List MCP tools")

    mc = sub.add_parser("mcp-call", help="Call an MCP tool")
    mc.add_argument("name")
    mc.add_argument("--args", default="{}", help="JSON object of tool arguments")

    sub.add_parser("stdio", help="Run stdio-to-HTTP MCP proxy")

    sv = sub.add_parser("serve", help="Run local telemetry dashboard server")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8790)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "discover":
        _emit(discover(args.base_url), args.json)
        return 0
    if args.cmd == "preview":
        _emit(call_free(args.base_url, limit=args.limit), args.json)
        return 0
    if args.cmd == "probe":
        target = validate_probe_path(args.path)
        if not target:
            _emit({"error": "invalid_probe_path", "verdict": "DENY"}, args.json)
            return 2
        pol = PolicyConfig(
            max_per_call_atomic=args.max_per_call,
            max_daily_atomic=args.max_daily,
            dry_run=not args.live_gate,
        )
        ledger = None if args.no_record else SpendLedger()
        res = probe_pro(args.base_url, target, policy=pol, ledger=ledger, record_ledger=not args.no_record)
        _emit(res, args.json)
        return 0 if res.get("verdict") in ("ALLOW", "DRY_RUN_ALLOW") else 1
    if args.cmd == "mcp-tools":
        _, _, resp = call_mcp_tool(args.base_url, "__list__")
        _emit(resp, args.json)
        return 0
    if args.cmd == "mcp-call":
        parsed_args = json.loads(args.args)
        status, _, resp = call_mcp_tool(args.base_url, args.name, parsed_args)
        _emit({"status": status, "response": resp}, args.json)
        return 0 if status == 200 else 1
    if args.cmd == "stdio":
        return run_stdio_proxy(args.base_url)
    if args.cmd == "serve":
        run_server(host=args.host, port=args.port, base_url=args.base_url)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
