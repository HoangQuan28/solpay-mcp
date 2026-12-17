# solpay-mcp

A **fail-closed x402 policy gate** for AI agents that pay for APIs in Solana USDC.

`solpay-mcp` sits between your agent (MCP tool call or HTTP request) and a paid **HTTP 402** API. It discovers the price, checks the spend policy **before** any money moves, demonstrates the exact payment requirements (CAIP-2 network, SPL mint, `payTo`, PayAI facilitator `feePayer`), and records every decision in a local audit ledger. Live upstream: `https://dietpi.tail74caed.ts.net/x402` — **$0.10 USDC per call**, PayAI facilitator enabled on Solana + Base.

## Architecture

```
+-----------------------------+        +----------------------------------+
|   Agent / Web Telemetry UI  |        |  Solana USDC wallet (yours)      |
|   (MCP stdio or HTTP)       |        |  signs ONLY when ALLOW is given  |
+--------------+--------------+        +-----------------+----------------+
               | tool call / probe                       ^
               v                                         | signed tx (optional)
+-----------------------------------------------------------------------------+
|                     solpay-mcp  Fail-Closed Policy Gate                     |
|  discover 402  ->  parse accepts (CAIP-2 / mint / payTo / feePayer)         |
|  verdict: DENY  |  DRY_RUN_ALLOW  |  ALLOW   ->  local ledger (SQLite)      |
|  path allowlist + max_per_call_atomic cap + dry-run default                 |
+------------------------------------+----------------------------------------+
                                     | HTTP GET /v1/pro/*  (PAYMENT-SIGNATURE)
                                     v
                      +-------------------------------+
                      | dietpi-x402-api (live)        |
                      | perp microstructure, funding  |
                      | / OI anomalies, bounties      |
                      +---------------+---------------+
                                      | verify / settle
                                      v
                      +-------------------------------+
                      | PayAI Facilitator (Solana,    |
                      | Base; feePayer sponsor)       |
                      +---------------+---------------+
                                      | on-chain transfer
                                      v
                      +-------------------------------+
                      | Solana USDC (SPL mint)        |
                      +-------------------------------+
```

## Quickstart

```bash
# 1. Install (pure stdlib, no external dependencies)
pip install -e .

# 2. Discover the upstream service and its HTTP 402 offers
solpay-mcp discover

# 3. Fetch the free, rate-limited preview (no payment)
solpay-mcp preview

# 4. Inspect the policy gate decision without paying
solpay-mcp probe --path /v1/pro/perp-microstructure \
  --max-per-call-atomic 100000 --dry-run

# 5. Run the MCP server over stdio (for Claude Desktop, Cursor, Smithery, ...)
python3 -m solpay_mcp.cli stdio

# 6. Run the telemetry dashboard + same-origin API on :8790
python3 -m solpay_mcp.cli serve --host 0.0.0.0 --port 8790
#    -> http://localhost:8790/  (web/index.html)
#    -> GET /api/discover, GET /api/preview, POST /api/probe, GET /api/ledger
```

Environment variables (optional):

| Variable | Default | Purpose |
| --- | --- | --- |
| `SOLPAY_BASE_URL` | `https://dietpi.tail74caed.ts.net/x402` | Paid API base URL |
| `SOLPAY_MAX_PER_CALL_ATOMIC` | `100000` | Hard per-call cap in atomic USDC (6 decimals) |
| `SOLPAY_DRY_RUN` | `1` | Default to dry-run unless explicitly disabled |
| `SOLPAY_LEDGER_DB` | `solpay_ledger.db` | Local audit ledger path |

## Policy Gate Rules

The gate is **fail-closed**: anything unexpected produces `DENY`.

| # | Condition | Verdict | Effect |
| --- | --- | --- | --- |
| 1 | Path not in allowlist (`/v1/pro/perp-microstructure`, `/v1/pro/perp-anomalies`, `/v1/pro/bounties`) | `DENY` | Request never leaves the process |
| 2 | Missing, malformed, or non-decodable 402 challenge | `DENY` | No signing, no spend |
| 3 | `amount` (atomic) exceeds `max_per_call_atomic` | `DENY` | No signing, ledger records denial |
| 4 | Unsupported scheme or network (only `exact` on `solana:*` accepted) | `DENY` | No signing |
| 5 | Missing `payTo` or SPL mint mismatch (must be USDC mint) | `DENY` | No signing |
| 6 | Policy passes and `dry_run=true` | `DRY_RUN_ALLOW` | Returns decoded 402 challenge, no payment |
| 7 | Policy passes, `dry_run=false` | `ALLOW` | Gate approves; caller may sign & retry with `PAYMENT-SIGNATURE` / `X-PAYMENT` |
| 8 | Upstream transport error / timeout / non-JSON 402 | `DENY` | Fail-closed; logged |

Every verdict — `ALLOW`, `DRY_RUN_ALLOW`, `DENY` — is appended to the local ledger (`/api/ledger`).

## MCP stdio configuration

```json
{
  "mcpServers": {
    "solpay-mcp": {
      "command": "python3",
      "args": ["-m", "solpay_mcp.cli", "stdio"],
      "env": {
        "SOLPAY_BASE_URL": "https://dietpi.tail74caed.ts.net/x402",
        "SOLPAY_MAX_PER_CALL_ATOMIC": "100000",
        "SOLPAY_DRY_RUN": "1"
      }
    }
  }
}
```

Remote upstream MCP endpoint (read-only server card):
`https://dietpi.tail74caed.ts.net/x402/mcp` · `https://dietpi.tail74caed.ts.net/x402/.well-known/mcp/server-card.json`

## Web dashboard

`web/index.html` is a single self-contained file — no CDN, no build step, no external fonts or scripts. It renders Discovery & Health, the free preview tables, the HTTP 402 & Policy Gate Inspector, and the Spend Ledger, using only `textContent` and DOM builders (no HTML string injection). Open it through `solpay-mcp serve` so the local `/api/*` endpoints are same-origin.

## Security & non-custodial note

- **Non-custodial.** `solpay-mcp` never holds, stores, or transmits private keys or seed phrases. Signing happens in your own wallet or environment; the gate only decides whether a payment request is within policy.
- **Fail-closed by default.** Unknown paths, unparseable challenges, oversized amounts, or wrong mints are denied.
- **No secrets in the repo.** API keys, `.env*` files, keypairs, and local databases are gitignored.
- **Zero LLM tokens** spent per request; the upstream API is deterministic JSON.
- Never commit real wallet files or API keys when deploying.

## Packaging

- `Dockerfile` — `python:3.12-slim`, non-root `app` user, serves the dashboard/API on `:8790`.
- `glama.json` — Glama MCP directory metadata.
- `smithery.yaml` — Smithery stdio launch config with optional `baseUrl`.
- `pyproject.toml` — setuptools build, console script `solpay-mcp`.

## License

MIT © 2026 HoangQuan28
