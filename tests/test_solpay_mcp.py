"""Unit and optional live integration tests for solpay-mcp."""

from __future__ import annotations

import base64
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from solpay_mcp import (
    BASE_MAINNET_CAIP2,
    BASE_USDC_ASSET,
    DEFAULT_BASE_URL,
    DEFAULT_EVM_PAY_TO,
    DEFAULT_SOLANA_PAY_TO,
    PAYAI_SOLANA_FEE_PAYER,
    SOLANA_MAINNET_CAIP2,
    SOLANA_USDC_MINT,
)
from solpay_mcp.client import decode_payment_required, discover, probe_pro
from solpay_mcp.policy import PolicyConfig, SpendLedger, evaluate_payment
from solpay_mcp.server import validate_probe_path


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

    def test_deny_unsupported_network_and_fallback_to_base(self):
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


class LedgerAndServerTests(unittest.TestCase):
    def test_ledger_dry_run_does_not_add_live_spend_and_mode_0600(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "ledger.sqlite"
            ledger = SpendLedger(db)
            mode = stat.S_IMODE(os.stat(db).st_mode)
            self.assertEqual(mode, 0o600)
            dry_dec = evaluate_payment([_sol_accept()], PolicyConfig(dry_run=True))
            ledger.record("/v1/pro/bounties", dry_dec, invoice="inv_dry")
            self.assertEqual(ledger.spent_today(), 0)
            live_dec = evaluate_payment([_sol_accept()], PolicyConfig(dry_run=False))
            ledger.record("/v1/pro/bounties", live_dec, invoice="inv_live")
            self.assertEqual(ledger.spent_today(), 100_000)
            self.assertEqual(len(ledger.recent(10)), 2)

    def test_validate_probe_path_blocks_traversal_and_ssrf(self):
        self.assertEqual(validate_probe_path("/v1/pro/bounties"), "/v1/pro/bounties")
        self.assertEqual(validate_probe_path("/mcp"), "/mcp")
        for bad in (
            "/v1/pro/../health",
            "https://evil.com/v1/pro/x",
            "//evil.com/v1/pro/x",
            "/health",
            "/v1/pro/",
            "",
            None,
        ):
            self.assertIsNone(validate_probe_path(bad), msg=f"should reject {bad!r}")


@unittest.skipUnless(os.getenv("SOLPAY_LIVE") == "1", "set SOLPAY_LIVE=1 for live DietPi probe")
class LiveIntegrationTests(unittest.TestCase):
    def test_live_discover_and_probe_dry_run(self):
        info = discover(DEFAULT_BASE_URL)
        self.assertEqual(info["health_status"], 200)
        self.assertTrue(info["health"].get("facilitator_enabled"))
        self.assertGreaterEqual(info["tool_count"], 3)
        res = probe_pro(DEFAULT_BASE_URL, "/v1/pro/perp-microstructure", policy=PolicyConfig(dry_run=True), ledger=None, record_ledger=False)
        self.assertEqual(res["status"], 402)
        self.assertEqual(res["x402_version"], 2)
        self.assertEqual(res["verdict"], "DRY_RUN_ALLOW")
        self.assertEqual(res["decision"]["selected"]["network"], SOLANA_MAINNET_CAIP2)


if __name__ == "__main__":
    unittest.main()
