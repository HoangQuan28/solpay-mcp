# solpay-mcp

Local spending-limit gate and MCP stdio bridge for HTTP 402 (x402) APIs on Solana USDC.

I built this after putting a small paid MCP API on a 4GB DietPi (`https://dietpi.tail74caed.ts.net/x402`, `$0.10` USDC per call via PayAI). Once I pointed AI agents at it, I didn't want a loop or bad prompt draining a wallet with no cap.

`solpay-mcp` sits between your agent (or browser) and the remote API. It fetches the `HTTP 402` challenge, decodes the payment terms, checks them against local allowlists and caps, and logs every decision to SQLite. It defaults to `dry_run=True` and never touches private keys.

## How it works

```
Agent / MCP client / Browser (127.0.0.1:8790)
  |
  v
solpay-mcp (Python 3 stdlib, no keys)
  - decode PAYMENT-REQUIRED (v2 base64, v1 JSON, or MCP JSON-RPC error)
  - check network, mint, payTo, Solana feePayer, per-call cap, daily UTC cap
  - log verdict (DRY_RUN_ALLOW / ALLOW / DENY) to SQLite ledger (mode 0600)
  |
  v
Remote x402 API (default: https://dietpi.tail74caed.ts.net/x402)
  - Solana USDC (solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp) via PayAI
  - Base USDC (eip155:8453) fallback
```

## Quickstart

Requires Python 3.10+. No third-party packages to install.

```bash
git clone https://github.com/HoangQuan28/solpay-mcp.git
cd solpay-mcp

# Check upstream health, SEP-2127 server card, and MCP tools
./bin/solpay-mcp discover --json

# Pull the free preview snapshot
./bin/solpay-mcp preview --limit 3 --json

# Probe a paid endpoint (dry-run by default)
./bin/solpay-mcp probe /v1/pro/perp-microstructure --json

# Force a DENY by setting the cap below $0.10 (100000 atomic USDC)
./bin/solpay-mcp probe /v1/pro/perp-microstructure --max-per-call 50000 --json

# Start the local dashboard on http://127.0.0.1:8790
./bin/solpay-mcp serve
```

Pass `--live-gate` to `probe` if you want `ALLOW` instead of `DRY_RUN_ALLOW`. Even then, the CLI never signs or broadcasts a transaction. Your own wallet/caller handles signing and retries with `PAYMENT-SIGNATURE` or `X-PAYMENT`.

## Policy checks (fail-closed)

If a field is missing, malformed, or outside the allowlist, the rail is rejected:

| Check | Default | On failure |
|---|---|---|
| Probe path (HTTP server) | `/v1/pro/*` or `/mcp` (no `..`, no scheme) | `DENY` (HTTP 400) |
| Network (CAIP-2) | Solana mainnet, Base mainnet | `DENY` |
| Asset | Solana USDC mint, Base USDC | `DENY` |
| Recipient (`payTo`) | Configured server addresses | `DENY` |
| Solana `feePayer` | PayAI facilitator (`require_fee_payer=True`) | `DENY` |
| Amount | Positive integer string, `<= 100000` atomic (`$0.10`) | `DENY` |
| Daily UTC spend | `spent_today + amount <= 1000000` (`$1.00`) | `DENY` |

Solana rails are checked first; if none match, the gate falls back to Base. Dry-run decisions are written to the audit table but do not count toward `spent_today`.

The ledger lives at `~/.cache/solpay-mcp/ledger.sqlite` (override directory with `SOLPAY_STATE_DIR`).

## MCP stdio bridge

To expose a remote x402 MCP server to a local stdio client (Claude Desktop, Cursor, etc.):

```json
{
  "mcpServers": {
    "solpay-mcp": {
      "command": "python3",
      "args": ["-m", "solpay_mcp.cli", "stdio"]
    }
  }
}
```

Requests are forwarded to `POST <base_url>/mcp`. If the server returns a `payment_required` error, the bridge attaches the gate verdict under `_solpay_gate`.

## Docker

```bash
docker build -t solpay-mcp .
docker run --rm -p 8790:8790 solpay-mcp
```

## Tests

```bash
# Offline unit tests (18 tests)
python3 -m unittest discover -s tests -v

# Include live probe against the DietPi upstream (19 tests)
SOLPAY_LIVE=1 python3 -m unittest discover -s tests -v
```

## Files

- `solpay_mcp/policy.py`: allowlist evaluation and atomic SQLite spend ledger.
- `solpay_mcp/client.py`: x402 v1/v2/MCP decoder, HTTP helpers, stdio proxy.
- `solpay_mcp/server.py`: local `ThreadingHTTPServer` bound to `127.0.0.1` by default.
- `solpay_mcp/cli.py`: CLI entry point (`bin/solpay-mcp`).
- `web/index.html`: single-file dashboard (no CDN, no build step, `textContent` only).
- `glama.json`, `smithery.yaml`: MCP directory manifests.
- `Dockerfile`, `pyproject.toml`: container and package metadata.

## Security

Non-custodial by design. `solpay-mcp` never reads, stores, or transmits private keys or seed phrases. Signing stays outside the gate.

## License

MIT.
