"""Deterministic fail-closed x402 payment policy & atomic SQLite spend ledger."""

from __future__ import annotations

import contextlib
import datetime as _dt
import os
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import (
    BASE_MAINNET_CAIP2,
    BASE_USDC_ASSET,
    DEFAULT_EVM_PAY_TO,
    DEFAULT_SOLANA_PAY_TO,
    PAYAI_SOLANA_FEE_PAYER,
    SOLANA_MAINNET_CAIP2,
    SOLANA_USDC_MINT,
    csv_env,
)

DEFAULT_ALLOWED_NETWORKS = (SOLANA_MAINNET_CAIP2, BASE_MAINNET_CAIP2)
DEFAULT_ALLOWED_ASSETS = (SOLANA_USDC_MINT, BASE_USDC_ASSET)
DEFAULT_ALLOWED_PAY_TO = (DEFAULT_SOLANA_PAY_TO, DEFAULT_EVM_PAY_TO)
DEFAULT_ALLOWED_FEE_PAYERS = (PAYAI_SOLANA_FEE_PAYER,)


@dataclass(frozen=True)
class PolicyConfig:
    max_per_call_atomic: int = 100_000  # $0.10 USDC (6 decimals)
    max_daily_atomic: int = 1_000_000   # $1.00 USDC/day
    allowed_networks: tuple[str, ...] = DEFAULT_ALLOWED_NETWORKS
    allowed_assets: tuple[str, ...] = DEFAULT_ALLOWED_ASSETS
    allowed_pay_to: tuple[str, ...] = DEFAULT_ALLOWED_PAY_TO
    allowed_fee_payers: tuple[str, ...] = DEFAULT_ALLOWED_FEE_PAYERS
    require_fee_payer: bool = True
    dry_run: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_env(cls, **overrides: Any) -> PolicyConfig:
        vals: dict[str, Any] = {
            "allowed_networks": csv_env("SOLPAY_ALLOWED_NETWORKS", DEFAULT_ALLOWED_NETWORKS),
            "allowed_assets": csv_env("SOLPAY_ALLOWED_ASSETS", DEFAULT_ALLOWED_ASSETS),
            "allowed_pay_to": csv_env("SOLPAY_ALLOWED_PAY_TO", DEFAULT_ALLOWED_PAY_TO),
            "allowed_fee_payers": csv_env("SOLPAY_ALLOWED_FEE_PAYERS", DEFAULT_ALLOWED_FEE_PAYERS),
        }
        vals.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**vals)


@dataclass(frozen=True)
class Decision:
    verdict: str  # ALLOW | DRY_RUN_ALLOW | DENY
    reasons: list[str] = field(default_factory=list)
    selected: dict[str, Any] | None = None
    amount_atomic: int = 0
    remaining_daily_atomic: int = 0
    dry_run: bool = True

    @property
    def reason(self) -> str:
        return "; ".join(self.reasons) if self.reasons else "ok"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["reason"] = self.reason
        return d


def _normalize_network(req: dict[str, Any]) -> str:
    raw = str(req.get("networkCaip2") or req.get("network") or req.get("chain") or "").strip()
    low = raw.lower()
    if low == "solana":
        return SOLANA_MAINNET_CAIP2
    if low == "base":
        return BASE_MAINNET_CAIP2
    if low == "bsc":
        return "eip155:56"
    return raw


def _parse_atomic(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val if val > 0 else None
    if isinstance(val, str):
        s = val.strip()
        if s.isascii() and s.isdigit() and len(s) <= 30:
            n = int(s)
            return n if n > 0 else None
    return None


def _is_pos_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def _is_nonneg_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _is_solana(network: str) -> bool:
    return network.lower().startswith("solana:")


def _same_addr(network: str, a: str, b: str) -> bool:
    net = network.lower()
    if net.startswith("eip155:"):
        if not (a[:2].lower() == "0x" and b[:2].lower() == "0x"):
            return False
        return a.lower() == b.lower()
    if net.startswith("solana:") and (a[:2].lower() == "0x" or b[:2].lower() == "0x"):
        return False
    return a == b


def _in_allowlist(network: str, val: str, allowlist: tuple[str, ...]) -> bool:
    return any(_same_addr(network, val, item) for item in allowlist)


def _conflicting_fields(req: dict[str, Any], network: str) -> list[str]:
    conflicts: list[str] = []

    net_vals = {
        _normalize_network({k: v})
        for k in ("networkCaip2", "network", "chain")
        if (v := str(req.get(k) or "").strip())
    }
    if len(net_vals) > 1:
        conflicts.append("network")

    pay_to = str(req.get("payTo") or "").strip()
    pay_to_alt = str(req.get("pay_to") or "").strip()
    if pay_to and pay_to_alt and not _same_addr(network, pay_to, pay_to_alt):
        conflicts.append("payTo")

    if req.get("amount") is not None and req.get("maxAmountRequired") is not None:
        if str(req.get("amount")).strip() != str(req.get("maxAmountRequired")).strip():
            conflicts.append("amount")

    fee_payers: list[str] = []
    extra = req.get("extra")
    if isinstance(extra, dict):
        for k in ("feePayer", "fee_payer"):
            v = str(extra.get(k) or "").strip()
            if v:
                fee_payers.append(v)
    for k in ("feePayer", "fee_payer"):
        v = str(req.get(k) or "").strip()
        if v:
            fee_payers.append(v)
    if len(set(fee_payers)) > 1:
        conflicts.append("feePayer")

    return conflicts


def _extract_fee_payer(req: dict[str, Any]) -> str:
    extra = req.get("extra")
    if isinstance(extra, dict):
        fp = extra.get("feePayer") or extra.get("fee_payer")
        if fp:
            return str(fp).strip()
    fp = req.get("feePayer") or req.get("fee_payer")
    return str(fp).strip() if fp else ""


def evaluate_payment(
    accepts: list[dict[str, Any]] | None,
    policy: PolicyConfig,
    spent_today: int = 0,
) -> Decision:
    """Evaluate x402 payment options; fail closed on any missing/untrusted field."""
    if not _is_pos_int(policy.max_per_call_atomic):
        return Decision("DENY", ["invalid_max_per_call_policy"], None, 0, 0, policy.dry_run)
    if not _is_pos_int(policy.max_daily_atomic):
        return Decision("DENY", ["invalid_max_daily_policy"], None, 0, 0, policy.dry_run)
    if not _is_nonneg_int(spent_today):
        return Decision("DENY", ["invalid_spent_today"], None, 0, 0, policy.dry_run)
    remaining = max(0, policy.max_daily_atomic - spent_today)
    if not accepts or not isinstance(accepts, list):
        return Decision("DENY", ["no_payment_options"], None, 0, remaining, policy.dry_run)

    # Prefer Solana rails first, preserving server order within same chain family.
    ordered = sorted(
        (r for r in accepts if isinstance(r, dict)),
        key=lambda r: (0 if _is_solana(_normalize_network(r)) else 1),
    )
    if not ordered:
        return Decision("DENY", ["malformed_payment_options"], None, 0, remaining, policy.dry_run)

    all_rejections: list[str] = []
    for req in ordered:
        reasons: list[str] = []
        network = _normalize_network(req)
        asset = str(req.get("asset") or "").strip()
        pay_to = str(req.get("payTo") or req.get("pay_to") or "").strip()
        scheme = str(req.get("scheme") or "").strip().lower()
        raw_amt = req.get("amount") if req.get("amount") is not None else req.get("maxAmountRequired")
        amount = _parse_atomic(raw_amt)

        for name in _conflicting_fields(req, network):
            reasons.append(f"conflicting_fields:{name}")
        if scheme != "exact":
            reasons.append(f"unsupported_scheme:{scheme or 'missing'}")
        if network not in policy.allowed_networks:
            reasons.append(f"network_not_allowed:{network or 'missing'}")
        if not asset or not _in_allowlist(network, asset, policy.allowed_assets):
            reasons.append(f"asset_not_allowed:{asset or 'missing'}")
        if not pay_to or not _in_allowlist(network, pay_to, policy.allowed_pay_to):
            reasons.append(f"pay_to_not_allowed:{pay_to or 'missing'}")
        if amount is None:
            reasons.append("invalid_or_missing_amount")
        else:
            if amount > policy.max_per_call_atomic:
                reasons.append(f"amount_exceeds_per_call_cap:{amount}>{policy.max_per_call_atomic}")
            if spent_today + amount > policy.max_daily_atomic:
                reasons.append(f"amount_exceeds_daily_cap:{spent_today + amount}>{policy.max_daily_atomic}")

        if _is_solana(network) and policy.require_fee_payer:
            fee_payer = _extract_fee_payer(req)
            if not fee_payer:
                reasons.append("missing_solana_fee_payer")
            elif fee_payer not in policy.allowed_fee_payers:
                reasons.append(f"untrusted_fee_payer:{fee_payer}")

        if not reasons:
            assert amount is not None
            verdict = "DRY_RUN_ALLOW" if policy.dry_run else "ALLOW"
            new_rem = remaining if policy.dry_run else max(0, remaining - amount)
            return Decision(
                verdict=verdict,
                reasons=["policy_passed_dry_run" if policy.dry_run else "policy_passed"],
                selected=req,
                amount_atomic=amount,
                remaining_daily_atomic=new_rem,
                dry_run=policy.dry_run,
            )
        all_rejections.append(f"{network or 'unknown'}[{','.join(reasons)}]")

    return Decision("DENY", all_rejections, None, 0, remaining, policy.dry_run)


def _utc_day(now: _dt.datetime | None = None) -> str:
    dt = now or _dt.datetime.now(_dt.timezone.utc)
    return dt.strftime("%Y-%m-%d")


class SpendLedger:
    """Atomic SQLite audit trail & daily spend accumulator (mode 0600)."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            base = Path(os.getenv("SOLPAY_STATE_DIR", Path.home() / ".cache" / "solpay-mcp"))
            base.mkdir(parents=True, exist_ok=True)
            db_path = base / "ledger.sqlite"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        existed = self.db_path.exists()
        with contextlib.closing(self._connect()) as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts_utc TEXT NOT NULL,
                    day_utc TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    network TEXT NOT NULL,
                    asset TEXT NOT NULL,
                    pay_to TEXT NOT NULL,
                    amount_atomic INTEGER NOT NULL,
                    verdict TEXT NOT NULL,
                    dry_run INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    invoice TEXT NOT NULL
                )
                """
            )
        if not existed and self.db_path.exists():
            os.chmod(self.db_path, 0o600)

    def _spent_conn(self, conn: sqlite3.Connection, day: str) -> int:
        row = conn.execute(
            "SELECT COALESCE(SUM(amount_atomic), 0) AS total FROM ledger "
            "WHERE day_utc = ? AND verdict = 'ALLOW' AND dry_run = 0",
            (day,),
        ).fetchone()
        return int(row["total"]) if row else 0

    def spent_today(self, day_utc: str | None = None) -> int:
        day = day_utc or _utc_day()
        with contextlib.closing(self._connect()) as conn:
            return self._spent_conn(conn, day)

    def _tx(self, fn: Any) -> Any:
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                out = fn(conn)
                conn.execute("COMMIT")
                return out
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def _insert_conn(
        self,
        conn: sqlite3.Connection,
        resource: str,
        decision: Decision,
        invoice: str,
        ts: str,
        day: str,
    ) -> dict[str, Any]:
        sel = decision.selected or {}
        network = _normalize_network(sel) if sel else ""
        asset = str(sel.get("asset") or "")
        pay_to = str(sel.get("payTo") or sel.get("pay_to") or "")
        amount_atomic = int(decision.amount_atomic)
        conn.execute(
            """
            INSERT INTO ledger (ts_utc, day_utc, resource, network, asset, pay_to,
                                amount_atomic, verdict, dry_run, reason, invoice)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts, day, resource, network, asset, pay_to, amount_atomic,
                decision.verdict, 1 if decision.dry_run else 0, decision.reason, invoice,
            ),
        )
        return {
            "ts_utc": ts, "day_utc": day, "resource": resource, "network": network,
            "asset": asset, "pay_to": pay_to, "amount_atomic": amount_atomic,
            "amount_usdc": f"{amount_atomic / 1_000_000:.6f}", "verdict": decision.verdict,
            "dry_run": decision.dry_run, "reason": decision.reason, "invoice": invoice,
        }

    def record(
        self,
        resource: str,
        decision: Decision,
        invoice: str = "",
        now: _dt.datetime | None = None,
    ) -> dict[str, Any]:
        dt = now or _dt.datetime.now(_dt.timezone.utc)
        ts, day = dt.isoformat(timespec="seconds"), _utc_day(dt)
        return self._tx(lambda conn: self._insert_conn(conn, resource, decision, invoice, ts, day))

    def evaluate_and_record(
        self,
        resource: str,
        accepts: list[dict[str, Any]] | None,
        policy: PolicyConfig,
        invoice: str = "",
        record: bool = True,
        now: _dt.datetime | None = None,
    ) -> tuple[Decision, dict[str, Any] | None, int]:
        dt = now or _dt.datetime.now(_dt.timezone.utc)
        ts, day = dt.isoformat(timespec="seconds"), _utc_day(dt)

        def run(conn: sqlite3.Connection) -> tuple[Decision, dict[str, Any] | None, int]:
            spent = self._spent_conn(conn, day)
            decision = evaluate_payment(accepts, policy, spent_today=spent)
            entry = self._insert_conn(conn, resource, decision, invoice, ts, day) if record else None
            added = decision.amount_atomic if record and decision.verdict == "ALLOW" and not decision.dry_run else 0
            return decision, entry, spent + added

        return self._tx(run)

    def recent(self, limit: int = 25) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 200))
        with contextlib.closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM ledger ORDER BY id DESC LIMIT ?", (lim,)
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["amount_atomic"] = int(d["amount_atomic"])
            d["dry_run"] = bool(d["dry_run"])
            d["amount_usdc"] = f"{d['amount_atomic'] / 1_000_000:.6f}"
            out.append(d)
        return out
