# solpay-mcp — Hackathon Submission Kit (VI + EN)

Author / maintainer: **HoangQuan28**
Repo: `solpay-mcp` · License: MIT · Live upstream: `https://dietpi.tail74caed.ts.net/x402`
MCP remote: `https://dietpi.tail74caed.ts.net/x402/mcp` · Server Card: `https://dietpi.tail74caed.ts.net/x402/.well-known/mcp/server-card.json`
Pricing: **$0.10/call USDC** (PayAI facilitator enabled on Solana + Base). Zero external dependencies.

> Safety: never paste private keys, API keys, seed phrases, personal phone numbers, or passwords into any submission form, video, or screenshot.

---

## A. Superteam Vietnam — Build Station: Winter Challenge

- Prize pool: **$10,000 USDC**
- Deadline: **2027-01-16**
- Rule of thumb: every valid, registered submission receives a share — register early, ship tight, complete every Lap.

### A.1 Short description (EN)

**solpay-mcp — a fail-closed x402 policy gate for AI agents paying with Solana USDC.**
Agents can now call API tools over MCP, but handing an agent a wallet without a spend policy is reckless. solpay-mcp sits between the agent and any HTTP 402 API: it discovers the paid endpoints, decodes the x402 challenge (CAIP-2 network, SPL mint, `payTo`, PayAI facilitator `feePayer`), enforces a hard `max_per_call_atomic` and daily cap with a strict path/mint/payTo/feePayer allowlist, defaults to dry-run simulation, and only emits `ALLOW` when every policy rule passes (signing stays strictly outside the gate in the caller's own wallet). Every decision (`ALLOW`, `DRY_RUN_ALLOW`, `DENY`) is written to a local audit ledger and shown in a zero-CDN obsidian/emerald telemetry dashboard. Live upstream: dietpi-x402-api — perp funding/OI anomalies, perp microstructure, and verified escrowed bounties, at $0.10 USDC per call on Solana. Pure Python stdlib, non-custodial, fail-closed.

### A.2 Mô tả ngắn (VI)

**solpay-mcp — cổng chính sách x402 "fail-closed" cho AI agent thanh toán bằng USDC trên Solana.**
Agent gọi API qua MCP rất tiện, nhưng đưa ví cho agent mà không có hạn mức là rủi ro. solpay-mcp đứng giữa agent và API HTTP 402: tự khám phá endpoint trả phí, giải mã thách thức x402 (CAIP-2, SPL mint, `payTo`, `feePayer` của PayAI facilitator), áp hạn mức cứng `max_per_call_atomic` cùng allowlist đường dẫn, mặc định chạy dry-run, và chỉ ký thanh toán khi mọi quy tắc đều đạt. Mọi quyết định (`ALLOW`, `DRY_RUN_ALLOW`, `DENY`) được ghi vào sổ cái cục bộ và hiển thị trên dashboard telemetry (obsidian/emerald, không CDN). Dịch vụ thật: dietpi-x402-api — dữ liệu funding/OI bất thường, microstructure, bounty đã escrow, $0.10 USDC/lượt trên Solana. Thuần Python stdlib, non-custodial, fail-closed.

### A.3 Lap 01–04 checklist

- [ ] **Lap 01 — Idea & registration:** Register the project on Superteam Earn (team = HoangQuan28), submit repo URL, one-liner, and this README. Confirm the submission is *valid* (all required fields + demo link).
- [ ] **Lap 02 — Working product:** Ship the policy gate MCP server + CLI + dashboard. Verify `solpay-mcp discover`, `solpay-mcp preview`, `solpay-mcp probe --dry-run`, `python3 -m solpay_mcp.cli stdio` and Docker on `:8790`. Screenshot the dashboard showing Discovery & Health, preview tables, a `DRY_RUN_ALLOW` verdict, and the Spend Ledger.
- [ ] **Lap 03 — Public proof:** Push to a public GitHub repo (MIT, secrets gitignored). List on Glama.ai, Smithery.ai, and PayAI Bazaar (Section D). Post a build update on X tagging `@SuperteamVN @solana #WinterChallenge #RaceUpdates` with the dashboard screenshot and a 20–30s clip.
- [ ] **Lap 04 — Demo Day prep:** Finalize pitch deck (problem → live demo → architecture → non-custodial safety → traction/next steps). Record a backup demo video. Register for Demo Day and submit before **2027-01-16**.

### A.4 Demo Day pitch outline (VI)

1. **Hooks (15s):** "Agent có thể gọi API, nhưng ai kiểm soát ví của nó?" — chiếu dashboard, một nút bấm ra verdict `DRY_RUN_ALLOW` / `DENY`.
2. **Problem (20s):** API trả phí HTTP 402 đang đến; agent tự ý trả tiền không hạn mức = mất tiền thật.
3. **Solution (30s):** solpay-mcp chặn theo chính sách: allowlist path, cap `max_per_call_atomic`, kiểm tra CAIP-2/mint/payTo/feePayer, fail-closed khi challenge lỗi.
4. **Live demo (40s):** probe quá hạn mức → `DENY`; đúng hạn mức + dry-run → `DRY_RUN_ALLOW`; ledger ghi lại toàn bộ.
5. **Why now / traction (20s):** live dietpi-x402-api ($0.10 USDC/call, PayAI trên Solana + Base), zero deps, MCP stdio, một lệnh Docker.
6. **Ask / next (15s):** tích hợp ví, đa API 402, chính sách cho tổ chức. Non-custodial — khóa luôn ở phía bạn.

---

## B. Race Updates — $1,000 USDC side bounty

**Submit on Superteam Earn. Video length: 2 minutes max (aim 110–115s).**

**Post caption:**
> Built solpay-mcp for the Winter Challenge: a fail-closed x402 policy gate so AI agents only pay for Solana USDC APIs when a strict spend policy passes. Dry-run first. Local ledger. Live on dietpi-x402-api at $0.10/call. @SuperteamVN @solana #WinterChallenge #RaceUpdates

**2-minute video script:**

| Time | Visual | Voiceover / on-screen text |
| --- | --- | --- |
| 0:00–0:15 | Dashboard at `/` with emerald status pills | "Every agent needs a wallet. No agent should have unlimited spending power." |
| 0:15–0:35 | Terminal: `solpay-mcp discover` + `preview` | "solpay-mcp starts with free discovery: perp funding/OI anomalies and verified bounties, no payment needed." |
| 0:35–1:05 | Inspector: pick `/v1/pro/perp-microstructure`, set max 0.05 USDC, dry-run on → **DENY**; set 0.10 USDC → **DRY_RUN_ALLOW** | "The policy gate is fail-closed. Over the cap, it denies before anything is signed. Within the cap, dry-run decodes the exact 402 challenge." |
| 1:05–1:35 | Zoom on Solana cards: CAIP-2 `solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp`, USDC mint `EPjF…Tdt1v`, `payTo`, PayAI facilitator `feePayer` | "Under the hood: exact-scheme USDC on Solana, with the PayAI facilitator sponsoring the feePayer. No keys ever touch this server." |
| 1:35–1:55 | Spend Ledger updating; MCP stdio config snippet on screen | "Every ALLOW, DRY_RUN_ALLOW and DENY lands in a local ledger. One line of MCP config connects Claude or Cursor." |
| 1:55–2:00 | Logo + repo URL + `$0.10/call` | "solpay-mcp. Non-custodial x402 payments for agents. Built by HoangQuan28. #WinterChallenge #RaceUpdates @SuperteamVN @solana" |

**On-screen hashtags/mentions:** `@SuperteamVN @solana #WinterChallenge #RaceUpdates`

---

## C. Circle Developer Bounties (DoraHacks) — BUIDL draft

**Title:** solpay-mcp — Fail-Closed x402 Policy Gate for Solana USDC Agent Payments

**Elevator pitch (EN):**
solpay-mcp is an MCP server and telemetry dashboard that lets AI agents safely purchase data from HTTP 402 APIs using USDC on Solana. Before any payment signature is produced, the gate discovers the 402 challenge, validates CAIP-2 network, SPL mint, `payTo` and PayAI facilitator `feePayer`, enforces a path allowlist and atomic per-call cap, and defaults to dry-run. All decisions go to a local audit ledger.

**Problem:** HTTP 402 + MCP lets agents transact autonomously, but without a policy layer one prompt injection or bug becomes an unbounded USDC drain. Existing x402 clients are "sign and send" optimizations, not spend-control systems.

**Solution:** A single stdlib-only Python service that (1) acts as an MCP stdio server, (2) exposes a same-origin web dashboard with discovery, preview, 402 inspector, and spend ledger, (3) fails closed on malformed challenges, wrong mints, oversized amounts, or transport errors.

**Traction / why now:** Live upstream `dietpi-x402-api` at `$0.10 USDC/call`, PayAI facilitator enabled on Solana + Base; zero-dependency packaging (Docker, pip, Smithery, Glama); deterministic, zero-LLM-token requests.

**How it uses Circle / USDC:** All payments are exact-scheme USDC transfers (SPL mint `EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v` on Solana; Base USDC `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913`). The policy gate verifies the asset address matches USDC before allowing a request, making stablecoin spend predictable and auditable.

**Links:** GitHub repo, demo dashboard URL, Glama / Smithery / PayAI Bazaar listings, README.

**Team:** HoangQuan28 (solo).

**Roadmap:** v0.1 policy gate + dashboard + ledger → v0.2 per-session budgets & allowlisted counterparties → v0.3 multi-upstream marketplace and org-level policy bundles.

---

## D. Listing steps

### D.1 Glama.ai

1. Ensure the repo is public and `glama.json` exists at the repository root (contains `"maintainers": ["HoangQuan28"]`, upstream remote `https://dietpi.tail74caed.ts.net/x402/mcp`, and server card URL).
2. Go to `https://glama.ai/mcp/servers`, sign in with GitHub, click **Add Server / Claim**.
3. Select the `HoangQuan28/solpay-mcp` repository; Glama reads `glama.json` and validates ownership of the maintainer account.
4. Set install/run command: `python3 -m solpay_mcp.cli stdio` (or connect the remote streamable-http URL `https://dietpi.tail74caed.ts.net/x402/mcp`).
5. Verify the listing renders, copy the public listing URL into README and the Superteam submission.

### D.2 Smithery.ai

1. Repo root contains `smithery.yaml` with `startCommand.type: stdio`, command `python3 -m solpay_mcp.cli stdio`, and optional `baseUrl` config defaulting to the live upstream.
2. Visit `https://smithery.ai`, sign in with GitHub, click **Deploy / New Server**, pick `HoangQuan28/solpay-mcp`.
3. Let Smithery build from `smithery.yaml`; run the config schema form once with default `baseUrl`.
4. Confirm the server exposes its tools in the Smithery playground, copy the install snippet (`npx -y @smithery/cli install ...`) into the submission.

### D.3 PayAI Bazaar ($0.10 first tx)

1. Ensure the upstream paywall challenge is live and the first paid call succeeds: probe `/v1/pro/perp-microstructure` with `dry_run=false` and a funded Solana wallet holding ≥0.10 USDC (plus negligible SOL if needed).
2. Confirm the 402 challenge shows `scheme: exact`, `network: solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp`, asset `EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v`, amount `100000`, and the `extra.feePayer` from the PayAI facilitator.
3. Pay the invoice (`inv_…`) memo, retry with `PAYMENT-SIGNATURE` / `X-PAYMENT`, and capture the returned 200 response + settlement receipt.
4. Submit the resource + server card to the PayAI Bazaar directory: title `dietpi-x402-api` (or `solpay-mcp`), endpoint `https://dietpi.tail74caed.ts.net/x402/mcp`, price `$0.10 USDC per call`, networks Solana + Base, maintainer `HoangQuan28`. Include the first successful transaction signature as proof.
5. Screenshot the listing + first tx for the Superteam submission evidence.

---

## Evidence checklist (for every submission)

- [ ] Public repo URL with README, LICENSE, Dockerfile, `glama.json`, `smithery.yaml`, `pyproject.toml`
- [ ] Dashboard screenshot (emerald status pills, preview tables, `DRY_RUN_ALLOW`, ledger)
- [ ] `DENY` screenshot (cap exceeded)
- [ ] MCP stdio proof (tool call transcript)
- [ ] Glama / Smithery / PayAI Bazaar listing URLs
- [ ] 2-minute Race Updates video with `@SuperteamVN @solana #WinterChallenge #RaceUpdates`
- [ ] No secrets, no keys, no personal phone/password anywhere in repo, screenshots, or forms
