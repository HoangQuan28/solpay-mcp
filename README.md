# solpay-mcp

A local spending-limit gate for AI agents that call paid x402 APIs with Solana USDC.

`solpay-mcp` sits between your agent and any API that charges per request with HTTP 402 (`x402`). It decodes the payment request, checks allowlists and spending caps, and returns `DRY_RUN_ALLOW`, `ALLOW`, or `DENY`. Every HTTP 402 decision goes into a local SQLite audit ledger. It never stores private keys and defaults to dry-run.

It ships with a built-in local demo x402 API, so the whole flow runs offline: no external server, no wallet, no network. `solpay_mcp/web/index.html` uses system fonts only and makes no external requests (zero CDN).

## Run it
Requires Python 3.10+ and the standard library only.

```bash
./bin/solpay-mcp serve
```

Open <http://127.0.0.1:8790>. That process on `127.0.0.1:8790` serves `/` (the dashboard), `/api/*` (JSON helpers), and `/demo-api/*` (the built-in demo x402 API).

Drive the CLI against the same server in another terminal:

```bash
./bin/solpay-mcp discover --json
./bin/solpay-mcp preview --limit 3 --json

# $0.10 call fits default $0.10 cap, so DRY_RUN_ALLOW
./bin/solpay-mcp probe /v1/pro/perp-microstructure --json

# $0.25 call exceeds the cap, so DENY
./bin/solpay-mcp probe /v1/pro/whale-alerts --json

# Lower the cap to $0.05, so even the $0.10 call is DENY
./bin/solpay-mcp probe /v1/pro/perp-microstructure --max-per-call 50000 --json
```

`probe` accepts any clean relative path starting with `/`; it blocks `..`, backslashes, CRLF, `//`, and full schemes/hosts. Pass `--live-gate` for `ALLOW` instead of `DRY_RUN_ALLOW`. `--live-gate` and `--no-record` cannot be combined (a live gate always keeps the ledger record). Signing stays outside the gate: the CLI never signs or broadcasts a transaction.

## CLI flags and allowlists
Both `probe` and `stdio` accept `--max-per-call`, `--max-daily`, `--live-gate`, `--no-record`, `--allow-pay-to`, and `--allow-fee-payer`. Both share the same atomic SQLite spend ledger at `~/.cache/solpay-mcp/ledger.sqlite` (mode `0600`); override the directory with `SOLPAY_STATE_DIR`.

Allowlists can also be set with environment variables (comma-separated; an empty string denies all):

- `SOLPAY_ALLOWED_NETWORKS`
- `SOLPAY_ALLOWED_ASSETS`
- `SOLPAY_ALLOWED_PAY_TO`
- `SOLPAY_ALLOWED_FEE_PAYERS`

## Built-in demo x402 API
Base URL: `http://127.0.0.1:8790/demo-api`.

| Endpoint (under `/demo-api`) | Price | Result |
|---|---|---|
| `GET /v1/free/status` | Free | HTTP 200 JSON status |
| `GET /v1/free/preview?limit=N` | Free | HTTP 200 JSON preview with 5 static rows |
| `GET /v1/pro/perp-microstructure` | `$0.10 USDC` | HTTP 402 with x402 v2 `PAYMENT-REQUIRED` |
| `GET /v1/pro/whale-alerts` | `$0.25 USDC` | HTTP 402; over the default cap, so `DENY` |
| `GET /v1/catalog` or `GET /.well-known/x402` | Free | Catalog of the demo endpoints |
| `GET /health` | Free | Status; `facilitator_enabled: false` (`none (local demo)`) |
| `GET /.well-known/mcp/server-card.json` | Free | MCP server card |
| `POST /mcp` | Free / 402 demo | MCP JSON-RPC |

`POST /mcp` supports `initialize`, `notifications/initialized`, `ping`, `tools/list`, and `tools/call`.

The 402 challenges use mainnet `solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp`, USDC mint `EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v`, a demo `payTo`, and the PayAI `feePayer` address, so the default policy works offline. Point at any real x402 server with `--base-url` or `SOLPAY_BASE_URL`.

## Policy checks
If a field is missing, malformed, or outside the allowlist, the request is denied.

| Check | Default | On failure |
|---|---|---|
| Probe path | Clean relative path starting with `/`; blocks `..`, `\`, CRLF, `//`, schemes/hosts | `DENY` (HTTP 400) |
| Network (CAIP-2) | Solana mainnet, Base mainnet | `DENY` |
| Asset | Solana USDC mint, Base USDC | `DENY` |
| Recipient (`payTo`) | Configured server addresses | `DENY` |
| Solana `feePayer` | PayAI facilitator | `DENY` |
| Amount | Positive integer or ASCII digit string, `<= 100000` atomic (`$0.10`) | `DENY` |
| Daily UTC spend | `spent_today + amount <= 1000000` (`$1.00`) | `DENY` |

Solana rails are checked first; if none match, the gate falls back to Base. Dry-run decisions are written to the audit table but do not count toward `spent_today`.

## MCP stdio bridge
Requests are forwarded to `POST <base_url>/mcp`. If the server returns a `payment_required` error, the bridge attaches the gate verdict under `_solpay_gate`.

```json
{
  "mcpServers": {
    "solpay-mcp": {
      "command": "python3",
      "args": ["-m", "solpay_mcp.cli", "stdio"],
      "env": {"SOLPAY_BASE_URL": "http://127.0.0.1:8790/demo-api"}
    }
  }
}
```

## Docker, tests, files
```bash
docker build -t solpay-mcp .
docker run --rm -p 127.0.0.1:8790:8790 -v solpay-data:/home/app/.cache/solpay-mcp solpay-mcp
python3 -m unittest discover -s tests -v
```

The volume keeps the SQLite ledger across container restarts. `pip install .` works too and bundles `solpay_mcp/web/index.html` via package data, so the installed server serves the dashboard as well.

The server is meant for loopback only. `/api/*` rejects unknown `Host` headers (DNS rebinding) and, on POST, requires any `Origin` header to match `Host` (CSRF). Main files: `solpay_mcp/policy.py` (allowlist checks, atomic SQLite ledger), `solpay_mcp/client.py` (x402 decoder, HTTP helpers, stdio proxy), `solpay_mcp/server.py` (local server for `/`, `/api/*`, `/demo-api/*`), `solpay_mcp/cli.py` (CLI entry point), and `solpay_mcp/web/index.html` (single-file dashboard using system fonts, no CDN, no build step).

## Security
Non-custodial by design. `solpay-mcp` never reads, stores, or transmits private keys or seed phrases. Signing stays outside the gate.

## License
MIT.
