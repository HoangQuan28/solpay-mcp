"""Offline unit and integration tests for solpay-mcp."""

from __future__ import annotations

import base64
import contextlib
import http.client
import io
import json
import os
import socket
import stat
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from solpay_mcp import (
    BASE_MAINNET_CAIP2,
    BASE_USDC_ASSET,
    DEFAULT_BASE_URL,
    DEFAULT_EVM_PAY_TO,
    DEFAULT_SOLANA_PAY_TO,
    PAYAI_SOLANA_FEE_PAYER,
    SOLANA_MAINNET_CAIP2,
    SOLANA_USDC_MINT,
    cli,
)
from solpay_mcp.client import (
    call_free,
    call_mcp_tool,
    decode_payment_required,
    discover,
    probe_pro,
    run_stdio_proxy,
)
from solpay_mcp.policy import PolicyConfig, SpendLedger, evaluate_payment
from solpay_mcp.server import WEB_INDEX, make_handler, validate_probe_path


def _closed_localhost_base_url() -> str:
    """Return a localhost base URL on a freshly bound-and-closed ephemeral port."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    finally:
        sock.close()
    return f"http://127.0.0.1:{port}"


def _sol_accept(**overrides):
    base = {
        "scheme": "exact",
        "network": SOLANA_MAINNET_CAIP2,
        "asset": SOLANA_USDC_MINT,
        "amount": "100000",
        "payTo": DEFAULT_SOLANA_PAY_TO,
        "maxTimeoutSeconds": 60,
        "extra": {"feePayer": PAYAI_SOLANA_FEE_PAYER},
    }
    base.update(overrides)
    return base


class DecodeTests(unittest.TestCase):
    def test_decode_v2_base64_header(self):
        payload = {
            "x402Version": 2,
            "accepts": [_sol_accept()],
            "resource": {"url": "https://example.com/v1/pro/x", "mimeType": "application/json"},
        }
        b64 = base64.b64encode(json.dumps(payload).encode()).decode()
        out = decode_payment_required(header_b64=b64, body={"invoice": "inv_123"})
        self.assertEqual(out["version"], 2)
        self.assertEqual(out["source"], "header:payment-required")
        self.assertEqual(out["invoice"], "inv_123")
        self.assertEqual(out["resource"], "https://example.com/v1/pro/x")
        self.assertEqual(len(out["accepts"]), 1)

    def test_decode_v1_body_fallback(self):
        body = {"x402Version": 1, "invoice": "inv_v1", "accepts": [_sol_accept()]}
        out = decode_payment_required(header_b64="not-valid-base64!!!", body=body)
        self.assertEqual(out["version"], 1)
        self.assertEqual(out["source"], "body:json")
        self.assertEqual(out["invoice"], "inv_v1")

    def test_decode_mcp_jsonrpc_error_payload(self):
        inner = {"error": "payment_required", "x402Version": 1, "invoice": "inv_m", "accepts": [_sol_accept()]}
        rpc = {"jsonrpc": "2.0", "id": 2, "result": {"content": [{"type": "text", "text": json.dumps(inner)}], "isError": True}}
        out = decode_payment_required(body=rpc)
        self.assertEqual(out["source"], "mcp:jsonrpc")
        self.assertEqual(out["invoice"], "inv_m")

    def test_decode_empty_fails_cleanly(self):
        out = decode_payment_required(header_b64=None, body={"error": "other"})
        self.assertEqual(out["accepts"], [])
        self.assertEqual(out["version"], 0)

    def test_decode_nested_resource_url_is_string(self):
        payload = {"x402Version": 2, "accepts": [_sol_accept()], "resource": {"url": {"nested": 1}}}
        b64 = base64.b64encode(json.dumps(payload).encode()).decode()
        out = decode_payment_required(header_b64=b64)
        self.assertIsInstance(out["resource"], str)

    def test_decode_non_numeric_x402_version_does_not_crash(self):
        payload = {"x402Version": "v2", "accepts": [_sol_accept()]}
        b64 = base64.b64encode(json.dumps(payload).encode()).decode()
        self.assertEqual(decode_payment_required(header_b64=b64)["version"], 2)
        self.assertEqual(decode_payment_required(body=payload)["version"], 1)


class PolicyTests(unittest.TestCase):
    def test_dry_run_allow_valid_solana(self):
        dec = evaluate_payment([_sol_accept()], PolicyConfig(dry_run=True))
        self.assertEqual(dec.verdict, "DRY_RUN_ALLOW")
        self.assertEqual(dec.amount_atomic, 100_000)
        self.assertEqual(dec.remaining_daily_atomic, 1_000_000)

    def test_live_allow_decrements_remaining(self):
        dec = evaluate_payment([_sol_accept()], PolicyConfig(dry_run=False), spent_today=200_000)
        self.assertEqual(dec.verdict, "ALLOW")
        self.assertEqual(dec.remaining_daily_atomic, 700_000)

    def test_deny_over_per_call_cap(self):
        dec = evaluate_payment([_sol_accept(amount="150000")], PolicyConfig(max_per_call_atomic=100_000))
        self.assertEqual(dec.verdict, "DENY")
        self.assertIn("amount_exceeds_per_call_cap", dec.reason)

    def test_deny_over_daily_cap(self):
        dec = evaluate_payment([_sol_accept()], PolicyConfig(max_daily_atomic=250_000), spent_today=200_000)
        self.assertEqual(dec.verdict, "DENY")
        self.assertIn("amount_exceeds_daily_cap", dec.reason)

    def test_deny_unknown_mint(self):
        dec = evaluate_payment([_sol_accept(asset="FakeMint111")], PolicyConfig())
        self.assertEqual(dec.verdict, "DENY")
        self.assertIn("asset_not_allowed", dec.reason)

    def test_deny_unknown_pay_to(self):
        dec = evaluate_payment([_sol_accept(payTo="AttackerWallet111")], PolicyConfig())
        self.assertEqual(dec.verdict, "DENY")
        self.assertIn("pay_to_not_allowed", dec.reason)

    def test_deny_missing_fee_payer_when_required(self):
        dec = evaluate_payment([_sol_accept(extra={})], PolicyConfig(require_fee_payer=True))
        self.assertEqual(dec.verdict, "DENY")
        self.assertIn("missing_solana_fee_payer", dec.reason)

    def test_deny_untrusted_fee_payer(self):
        dec = evaluate_payment([_sol_accept(extra={"feePayer": "EvilPayer111"})], PolicyConfig())
        self.assertEqual(dec.verdict, "DENY")
        self.assertIn("untrusted_fee_payer", dec.reason)

    def test_deny_malformed_amount(self):
        for bad in ("-5", "0", "0.10", "", None, True):
            dec = evaluate_payment([_sol_accept(amount=bad)], PolicyConfig())
            self.assertEqual(dec.verdict, "DENY")

    def test_skips_unsupported_network_and_selects_base(self):
        bsc = {"scheme": "exact", "network": "eip155:56", "asset": "0x55d3", "amount": "100000", "payTo": DEFAULT_EVM_PAY_TO}
        base = {"scheme": "exact", "network": BASE_MAINNET_CAIP2, "asset": BASE_USDC_ASSET.lower(), "amount": "100000", "payTo": DEFAULT_EVM_PAY_TO.upper()}
        dec = evaluate_payment([bsc, base], PolicyConfig())
        self.assertEqual(dec.verdict, "DRY_RUN_ALLOW")
        self.assertEqual(dec.selected["network"], BASE_MAINNET_CAIP2)

    def test_deny_empty_accepts(self):
        self.assertEqual(evaluate_payment([], PolicyConfig()).verdict, "DENY")
        self.assertEqual(evaluate_payment(None, PolicyConfig()).verdict, "DENY")

    def test_deny_invalid_policy_caps(self):
        self.assertEqual(evaluate_payment([_sol_accept()], PolicyConfig(max_per_call_atomic=0)).verdict, "DENY")
        self.assertEqual(evaluate_payment([_sol_accept()], PolicyConfig(max_daily_atomic=-1)).verdict, "DENY")

    def test_deny_bool_policy_caps_and_spent_today(self):
        for kwargs in ({"max_per_call_atomic": True}, {"max_daily_atomic": True}):
            self.assertEqual(evaluate_payment([_sol_accept()], PolicyConfig(**kwargs)).verdict, "DENY")
        self.assertEqual(evaluate_payment([_sol_accept()], PolicyConfig(), spent_today=True).verdict, "DENY")

    def test_deny_empty_fee_payer_allowlist_when_required(self):
        dec = evaluate_payment([_sol_accept()], PolicyConfig(require_fee_payer=True, allowed_fee_payers=()))
        self.assertEqual(dec.verdict, "DENY")
        self.assertIn("untrusted_fee_payer", dec.reason)

    def test_deny_missing_or_non_exact_scheme(self):
        req = _sol_accept()
        req.pop("scheme")
        for bad in (req, _sol_accept(scheme="")):
            dec = evaluate_payment([bad], PolicyConfig())
            self.assertEqual(dec.verdict, "DENY")
            self.assertIn("unsupported_scheme", dec.reason)

    def test_deny_unicode_and_oversized_amount(self):
        for bad in ("²", "9" * 50):
            dec = evaluate_payment([_sol_accept(amount=bad)], PolicyConfig())
            self.assertEqual(dec.verdict, "DENY")
            self.assertIn("invalid_or_missing_amount", dec.reason)

    def test_v1_max_amount_required_accepted(self):
        req = _sol_accept()
        req.pop("amount")
        req["maxAmountRequired"] = "100000"
        dec = evaluate_payment([req], PolicyConfig())
        self.assertEqual(dec.verdict, "DRY_RUN_ALLOW")
        self.assertEqual(dec.amount_atomic, 100_000)

    def test_deny_conflicting_amount_and_max_amount_required(self):
        dec = evaluate_payment(
            [_sol_accept(amount="100000", maxAmountRequired="999999")],
            PolicyConfig(dry_run=True),
        )
        self.assertEqual(dec.verdict, "DENY")
        self.assertIn("conflicting_fields:amount", dec.reason)

    def test_deny_conflicting_network_and_network_caip2(self):
        dec = evaluate_payment(
            [_sol_accept(networkCaip2=SOLANA_MAINNET_CAIP2, network=BASE_MAINNET_CAIP2)],
            PolicyConfig(dry_run=True),
        )
        self.assertEqual(dec.verdict, "DENY")
        self.assertIn("conflicting_fields:network", dec.reason)

    def test_base_rail_rejects_solana_mint_and_pay_to(self):
        req = {
            "scheme": "exact",
            "network": BASE_MAINNET_CAIP2,
            "asset": SOLANA_USDC_MINT,
            "amount": "100000",
            "payTo": DEFAULT_SOLANA_PAY_TO,
        }
        dec = evaluate_payment([req], PolicyConfig())
        self.assertEqual(dec.verdict, "DENY")
        self.assertIn("asset_not_allowed", dec.reason)
        self.assertIn("pay_to_not_allowed", dec.reason)

    def test_policy_from_env_parses_pay_to_csv(self):
        with mock.patch.dict(os.environ, {"SOLPAY_ALLOWED_PAY_TO": "addr1, addr2"}):
            self.assertEqual(PolicyConfig.from_env().allowed_pay_to, ("addr1", "addr2"))
        with mock.patch.dict(os.environ, {"SOLPAY_ALLOWED_PAY_TO": ""}):
            self.assertEqual(PolicyConfig.from_env().allowed_pay_to, ())


class LedgerAndServerTests(unittest.TestCase):
    def test_ledger_dry_run_does_not_add_live_spend_and_mode_0600(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "ledger.sqlite"
            ledger = SpendLedger(db)
            mode = stat.S_IMODE(os.stat(db).st_mode)
            if os.name == "posix":
                self.assertEqual(mode, 0o600)
            dry_dec = evaluate_payment([_sol_accept()], PolicyConfig(dry_run=True))
            ledger.record("/v1/pro/bounties", dry_dec, invoice="inv_dry")
            self.assertEqual(ledger.spent_today(), 0)
            live_dec = evaluate_payment([_sol_accept()], PolicyConfig(dry_run=False))
            ledger.record("/v1/pro/bounties", live_dec, invoice="inv_live")
            self.assertEqual(ledger.spent_today(), 100_000)
            self.assertEqual(len(ledger.recent(10)), 2)

    def test_ledger_atomic_daily_cap_across_threads_and_recent_shape(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = SpendLedger(Path(td) / "ledger.sqlite")
            pol = PolicyConfig(max_daily_atomic=300_000, dry_run=False)
            barrier = threading.Barrier(8)
            lock = threading.Lock()
            verdicts: list[str] = []

            def worker() -> None:
                barrier.wait()
                dec = ledger.evaluate_and_record("/v1/pro/x", [_sol_accept()], pol)[0]
                with lock:
                    verdicts.append(dec.verdict)

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
            self.assertEqual(verdicts.count("ALLOW"), 3)
            self.assertEqual(verdicts.count("DENY"), 5)
            self.assertEqual(ledger.spent_today(), 300_000)

            entries = ledger.recent(8)
            self.assertEqual({e["amount_usdc"] for e in entries}, {"0.100000", "0.000000"})
            self.assertNotIn("timestamp", entries[0])
            self.assertNotIn("path", entries[0])

    def test_validate_probe_path_blocks_traversal_and_ssrf(self):
        for good in ("/v1/pro/bounties", "/mcp", "/api/quote"):
            self.assertEqual(validate_probe_path(good), good)
        for bad in (
            "/v1/pro/../health",
            "https://evil.com/x",
            "//evil.com/x",
            "/a\nb",
            "/a\\b",
            "/",
            "",
            None,
        ):
            self.assertIsNone(validate_probe_path(bad), msg=f"should reject {bad!r}")

    def test_validate_probe_path_blocks_encoded_traversal_and_nul(self):
        for bad in (
            "/v1/%2e%2e/health",
            "/v1/%252e%252e/health",
            "/v1/a%5cb",
            "/v1/a%00b",
        ):
            self.assertIsNone(validate_probe_path(bad), msg=f"should reject {bad!r}")

    def test_web_index_exists(self):
        self.assertTrue(WEB_INDEX.exists())
        self.assertEqual(WEB_INDEX.resolve(), (Path(__file__).resolve().parent.parent / "solpay_mcp" / "web" / "index.html").resolve())


class DemoApiIntegrationTests(unittest.TestCase):
    """End-to-end tests against the built-in offline demo x402 API."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.ledger = SpendLedger(Path(cls.tmp.name) / "ledger.sqlite")
        # Bind an ephemeral port first, then install the real handler with the
        # port-aware base URL so no external server or network is required.
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        port = cls.httpd.server_address[1]
        cls.root_url = f"http://127.0.0.1:{port}"
        cls.base_url = f"{cls.root_url}/demo-api"
        cls.httpd.RequestHandlerClass = make_handler(cls.base_url, cls.ledger)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        cls.tmp.cleanup()

    def _get_json(self, url):
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _post_json(self, url, payload, headers=None):
        hdrs = {"Content-Type": "application/json"}
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=hdrs,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            return exc.code, json.loads(raw) if raw else None

    def _run_proxy(self, base_url, ledger, msgs, policy=None):
        stdin = io.StringIO("\n".join(json.dumps(m) for m in msgs) + "\n")
        buf = io.StringIO()
        with mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(buf):
            rc = run_stdio_proxy(base_url, policy=policy, ledger=ledger)
        return rc, [json.loads(line) for line in buf.getvalue().splitlines()]

    def test_default_base_url_is_local_demo_offline(self):
        self.assertEqual(DEFAULT_BASE_URL, "http://127.0.0.1:8790/demo-api")

    def test_catalog_lists_three_endpoints_and_free_status(self):
        status, catalog = self._get_json(f"{self.base_url}/v1/catalog")
        self.assertEqual(status, 200)
        by_path = {e["path"]: e for e in catalog["endpoints"]}
        self.assertEqual(
            set(by_path),
            {"/v1/free/status", "/v1/pro/perp-microstructure", "/v1/pro/whale-alerts"},
        )
        self.assertFalse(by_path["/v1/free/status"]["requires_payment"])
        self.assertEqual(by_path["/v1/pro/perp-microstructure"]["price_atomic"], "100000")
        self.assertEqual(by_path["/v1/pro/whale-alerts"]["price_atomic"], "250000")

        # Both /demo-api/.well-known/x402 and /demo-api/v1/catalog serve the catalog.
        s2, well_known = self._get_json(f"{self.base_url}/.well-known/x402")
        self.assertEqual(s2, 200)
        self.assertEqual(len(well_known["endpoints"]), 3)

        s3, free = self._get_json(f"{self.base_url}/v1/free/status")
        self.assertEqual(s3, 200)
        self.assertEqual(free["status"], "ok")

        preview = call_free(self.base_url, limit=3)
        self.assertEqual(preview["status"], 200)
        self.assertEqual(preview["preview"]["count"], 3)

    def test_discover_offline(self):
        info = discover(self.base_url)
        self.assertEqual(info["health_status"], 200)
        self.assertIs(info["health"]["facilitator_enabled"], False)
        self.assertEqual(info["server_card_status"], 200)
        self.assertGreaterEqual(info["tool_count"], 3)

    def test_probe_perp_dry_run_allow(self):
        res = probe_pro(
            self.base_url,
            "/v1/pro/perp-microstructure",
            policy=PolicyConfig(dry_run=True),
            ledger=self.ledger,
            record_ledger=True,
        )
        self.assertEqual(res["status"], 402)
        self.assertEqual(res["x402_version"], 2)
        self.assertEqual(res["verdict"], "DRY_RUN_ALLOW")
        self.assertEqual(res["decision"]["amount_atomic"], 100_000)
        self.assertEqual(res["decision"]["selected"]["network"], SOLANA_MAINNET_CAIP2)
        self.assertEqual(res["decision"]["selected"]["asset"], SOLANA_USDC_MINT)
        self.assertEqual(res["decision"]["selected"]["payTo"], DEFAULT_SOLANA_PAY_TO)
        self.assertEqual(res["decision"]["selected"]["extra"]["feePayer"], PAYAI_SOLANA_FEE_PAYER)
        self.assertEqual(self.ledger.spent_today(), 0)

    def test_probe_whale_alerts_denied_over_default_cap(self):
        res = probe_pro(
            self.base_url,
            "/v1/pro/whale-alerts",
            policy=PolicyConfig(dry_run=True),
            ledger=self.ledger,
            record_ledger=True,
        )
        self.assertEqual(res["status"], 402)
        self.assertEqual(res["x402_version"], 2)
        self.assertEqual(res["verdict"], "DENY")
        self.assertIn("amount_exceeds_per_call_cap", res["reason"])
        self.assertIn("250000>100000", res["reason"])
        self.assertEqual(self.ledger.spent_today(), 0)

    def test_mcp_tools_listing_and_paid_tool_error(self):
        status, _, listed = call_mcp_tool(self.base_url, "__list__")
        self.assertEqual(status, 200)
        tools = listed["result"]["tools"]
        self.assertEqual(len(tools), 3)

        status, _, paid = call_mcp_tool(self.base_url, "perp_microstructure", {})
        self.assertEqual(status, 200)
        ch = decode_payment_required(body=paid)
        self.assertEqual(ch["source"], "mcp:jsonrpc")
        self.assertEqual(len(ch["accepts"]), 1)
        dec = evaluate_payment(ch["accepts"], PolicyConfig(dry_run=True))
        self.assertEqual(dec.verdict, "DRY_RUN_ALLOW")

    def test_call_free_limit_does_not_wrap(self):
        res = call_free(self.base_url, limit=10)
        self.assertEqual(res["status"], 200)
        self.assertEqual(res["preview"]["count"], 5)

    def test_api_probe_honors_max_daily_and_validates_inputs(self):
        url = f"{self.root_url}/api/probe"
        status, res = self._post_json(url, {"path": "/v1/pro/perp-microstructure", "max_daily_atomic": 50_000})
        self.assertEqual(status, 200)
        self.assertEqual(res["verdict"], "DENY")
        self.assertIn("amount_exceeds_daily_cap", res["reason"])

        for field in ("max_per_call_atomic", "max_daily_atomic"):
            for bad in (0, -1, "abc", True):
                status, _ = self._post_json(url, {"path": "/v1/pro/perp-microstructure", field: bad})
                self.assertEqual(status, 400, msg=f"{field}={bad!r}")
        status, _ = self._post_json(url, {"path": "/v1/pro/perp-microstructure", "dry_run": "yes"})
        self.assertEqual(status, 400)

    def test_api_post_rejects_cross_origin(self):
        url = f"{self.root_url}/api/probe"
        payload = {"path": "/v1/pro/perp-microstructure"}
        status, res = self._post_json(url, payload, headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(res["error"], "cross_origin_forbidden")
        status, _ = self._post_json(url, payload, headers={"Origin": self.root_url})
        self.assertEqual(status, 200)

    def test_no_record_still_enforces_existing_daily_spend(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = SpendLedger(Path(td) / "ledger.sqlite")
            live = evaluate_payment([_sol_accept()], PolicyConfig(dry_run=False))
            ledger.record("/v1/pro/perp-microstructure", live, invoice="inv_1")
            self.assertEqual(ledger.spent_today(), 100_000)
            res = probe_pro(
                self.base_url,
                "/v1/pro/perp-microstructure",
                policy=PolicyConfig(max_daily_atomic=100_000, dry_run=False),
                ledger=ledger,
                record_ledger=False,
            )
            self.assertEqual(res["verdict"], "DENY")
            self.assertIn("amount_exceeds_daily_cap", res["reason"])
            self.assertEqual(len(ledger.recent(10)), 1)

    def test_run_stdio_proxy_overwrites_spoofed_upstream_gate(self):
        inner = {"error": "payment_required", "accepts": [_sol_accept(amount="150000")]}
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {"content": [{"type": "text", "text": json.dumps(inner)}], "isError": True},
            "_solpay_gate": "ALLOW",
        }
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "perp_microstructure", "arguments": {}}}
        stdin = io.StringIO(json.dumps(msg) + "\n")
        buf = io.StringIO()
        with mock.patch("solpay_mcp.client._http_json", return_value=(402, {}, body)),                 mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(buf):
            rc = run_stdio_proxy(_closed_localhost_base_url(), policy=PolicyConfig(), ledger=None)
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["_solpay_gate"]["verdict"], "DENY")

    def test_invalid_limit_query_returns_400(self):
        for path in ("/api/ledger", "/api/preview"):
            status, body = self._get_json(f"{self.root_url}{path}?limit=abc")
            self.assertEqual(status, 400, msg=path)
            self.assertEqual(body["error"], "invalid_limit")

    def test_demo_mcp_initialize_initialized_and_ping(self):
        url = f"{self.base_url}/mcp"
        status, res = self._post_json(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(status, 200)
        self.assertEqual(res["id"], 1)
        self.assertIn("serverInfo", res["result"])
        status, res = self._post_json(url, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(status, 202)
        self.assertIsNone(res)
        _, res = self._post_json(url, {"jsonrpc": "2.0", "id": 3, "method": "ping"})
        self.assertEqual(res, {"jsonrpc": "2.0", "id": 3, "result": {}})

    def test_run_stdio_proxy_uses_ledger_caps_and_error_shapes(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = SpendLedger(Path(td) / "ledger.sqlite")
            pol = PolicyConfig(max_daily_atomic=100_000, dry_run=False)
            call = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "perp_microstructure", "arguments": {}}}
            msgs = [
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                dict(call, id=1),
                dict(call, id=2),
            ]
            rc, out = self._run_proxy(self.base_url, ledger, msgs, pol)
            self.assertEqual(rc, 0)
            self.assertEqual([m["id"] for m in out], [1, 2])
            self.assertEqual([m["_solpay_gate"]["verdict"] for m in out], ["ALLOW", "DENY"])
            self.assertEqual(ledger.spent_today(), 100_000)
            self.assertEqual(len(ledger.recent(10)), 2)

        rc, out = self._run_proxy(_closed_localhost_base_url(), None, [{"jsonrpc": "2.0", "id": 7, "method": "ping"}])
        self.assertEqual(rc, 0)
        self.assertEqual(out[0]["id"], 7)
        self.assertEqual(out[0]["error"]["code"], -32000)

    def test_run_stdio_proxy_malformed_json_returns_parse_error(self):
        stdin = io.StringIO("{bad\n")
        buf = io.StringIO()
        with mock.patch("solpay_mcp.client._http_json") as http_json,                 mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(buf):
            rc = run_stdio_proxy(_closed_localhost_base_url(), policy=PolicyConfig(), ledger=None)
        self.assertEqual(rc, 0)
        http_json.assert_not_called()
        out = json.loads(buf.getvalue())
        self.assertIsNone(out["id"])
        self.assertEqual(out["error"]["code"], -32700)

    def test_run_stdio_proxy_header_only_402_evaluates_and_attaches_gate(self):
        payload = {"x402Version": 2, "invoice": "inv_hdr", "accepts": [_sol_accept()]}
        header = base64.b64encode(json.dumps(payload).encode()).decode()
        msg = {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "perp_microstructure", "arguments": {}}}
        stdin = io.StringIO(json.dumps(msg) + "\n")
        buf = io.StringIO()
        with mock.patch("solpay_mcp.client._http_json", return_value=(402, {"payment-required": header}, None)),                 mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(buf):
            rc = run_stdio_proxy(_closed_localhost_base_url(), policy=PolicyConfig(dry_run=True), ledger=None)
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["id"], 5)
        self.assertEqual(out["_solpay_gate"]["verdict"], "DRY_RUN_ALLOW")
        self.assertEqual(out["_solpay_gate"]["amount_atomic"], 100_000)

    def test_run_stdio_proxy_synthesizes_jsonrpc_for_non_rpc_402(self):
        msg = {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "perp_microstructure", "arguments": {}}}
        stdin = io.StringIO(json.dumps(msg) + "\n")
        buf = io.StringIO()
        with mock.patch("solpay_mcp.client._http_json", return_value=(402, {}, {"accepts": [_sol_accept()]})),                 mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(buf):
            rc = run_stdio_proxy(_closed_localhost_base_url(), policy=PolicyConfig(dry_run=True), ledger=None)
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["jsonrpc"], "2.0")
        self.assertEqual(out["id"], 5)
        self.assertIn("error", out)
        self.assertIn("_solpay_gate", out)

    def test_probe_pro_302_redirect_denied_without_following(self):
        hits = []

        class RedirectHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_GET(self):
                hits.append(self.path)
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_address[1]}/target")
                self.send_header("Content-Length", "0")
                self.end_headers()

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            res = probe_pro(base, "/v1/pro/perp-microstructure", policy=PolicyConfig(dry_run=True))
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=5)
        self.assertEqual(res["status"], 302)
        self.assertEqual(res["verdict"], "DENY")
        self.assertIn("unexpected_http_302", res["reason"])
        self.assertEqual(hits, ["/v1/pro/perp-microstructure"])

    def test_ledger_api_rejects_foreign_host(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        try:
            conn.request("GET", "/api/ledger", headers={"Host": "evil.example"})
            resp = conn.getresponse()
            body = resp.read()
        finally:
            conn.close()
        self.assertEqual(resp.status, 403)
        self.assertEqual(json.loads(body)["error"], "invalid_host")

    def test_index_has_framing_headers(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        try:
            conn.request("GET", "/")
            resp = conn.getresponse()
            csp = resp.getheader("Content-Security-Policy") or ""
            body = resp.read()
        finally:
            conn.close()
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn(b"<html", body.lower())

    def test_cli_mcp_call_nonexistent_tool_returns_1(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["--base-url", self.base_url, "mcp-call", "nonexistent_tool"])
        self.assertEqual(rc, 1)
        out = json.loads(buf.getvalue())
        self.assertEqual(out["status"], 200)
        self.assertIn("error", out["response"])


class CliTests(unittest.TestCase):
    def test_mcp_call_invalid_json_args_returns_2(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["mcp-call", "free_status", "--args", "{bad"]), 2)

    def test_mcp_call_is_error_returns_1(self):
        resp = {"jsonrpc": "2.0", "id": 2, "result": {"content": [], "isError": True}}
        with mock.patch("solpay_mcp.cli.call_mcp_tool", return_value=(200, {}, resp)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["mcp-call", "perp_microstructure"]), 1)

    def test_probe_live_gate_with_no_record_returns_2(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["probe", "--live-gate", "--no-record"])
        self.assertEqual(rc, 2)
        self.assertEqual(json.loads(buf.getvalue())["error"], "live_gate_requires_recording")


if __name__ == "__main__":
    unittest.main()
