# solpay-mcp Submission Notes

Copy-paste drafts written in plain, direct language. Double-check your name, email, and wallet before submitting. Never paste private keys, API keys, or passwords into any form.

## 1. Superteam Vietnam: Build Station (Winter Challenge)

- Portal: `https://vn.superteam.fun/winter-challenge/`
- Form: `https://forms.gle/uyWChBzPfz81TL1z5`
- Deadline: `2027-01-16`
- Pool: `$10,000 USDC` (registered teams with a valid submission share the pool)

### Project Name
`solpay-mcp`

### One-Sentence Pitch (EN)
`A local spending-limit gate that sits between AI agents and paid x402 APIs on Solana so a buggy agent cannot drain your USDC.`

### One-Sentence Pitch (VI)
`Một lớp chặn hạn mức chi tiêu chạy cục bộ giữa AI agent và các API trả phí x402 trên Solana, tránh việc agent chạy lỗi làm cạn ví USDC.`

### Overview (EN)
```text
I run a small paid MCP API on a 4GB DietPi at home (perp funding/OI snapshots and escrowed bounties, $0.10 USDC per call via PayAI). Once I hooked up AI agents to call it, I realized I did not want to hand an agent raw wallet access with no hard cap.

solpay-mcp sits in between. When an API replies HTTP 402, it decodes the PAYMENT-REQUIRED header (v2 base64, v1 JSON, or MCP JSON-RPC error text), checks the Solana network, USDC mint, payTo address, PayAI feePayer, per-call cap, and daily UTC budget stored in SQLite, then returns DRY_RUN_ALLOW, ALLOW, or DENY. It never holds private keys and defaults to dry-run. Everything is plain Python stdlib with a small local dashboard (no CDN, no build step) and a stdio MCP bridge.

What I want to build during the sprint: plug in optional external wallet signing (so users can sign approved 402 invoices cleanly without giving keys to the gate), add a short pitch deck and demo video, and test it against more Solana x402 endpoints.
```

### Overview (VI)
```text
Mình chạy sẵn một API MCP trả phí nhỏ trên máy DietPi 4GB ở nhà (trả dữ liệu funding/OI perp và danh sách bounty có escrow, $0.10 USDC/lượt qua PayAI). Lúc nối AI agent vào gọi thử, mình thấy giao thẳng ví cho agent mà không có trần chi tiêu khá rủi ro nếu prompt hoặc vòng lặp bị lỗi.

solpay-mcp đứng ở giữa. Khi API trả HTTP 402, tool giải mã header PAYMENT-REQUIRED (hỗ trợ v2 base64, v1 JSON và lỗi JSON-RPC từ MCP), đối chiếu mạng Solana, USDC mint, địa chỉ payTo, feePayer của PayAI, trần mỗi lệnh và trần theo ngày UTC lưu trong SQLite. Nếu đạt thì trả DRY_RUN_ALLOW hoặc ALLOW, sai/thiếu gì thì chặn DENY. Tool không giữ private key và mặc định chạy thử (dry-run); việc ký giao dịch nằm hoàn toàn ở ví của người dùng. Toàn bộ viết bằng Python stdlib, kèm dashboard cục bộ một file (không CDN) và cầu nối MCP stdio.
```

### Project Links
```text
GitHub: https://github.com/HoangQuan28/solpay-mcp
Live x402 upstream API: https://dietpi.tail74caed.ts.net/x402/
Server Card: https://dietpi.tail74caed.ts.net/x402/.well-known/mcp/server-card.json
```

### Sprint checklist
- [ ] Fill registration form (name, email, Telegram, consent).
- [ ] Join community chat and Luma workshops (`https://luma.com/superteam-vietnam`).
- [ ] Capture dashboard screenshots (`./bin/solpay-mcp serve` -> `http://127.0.0.1:8790`).
- [ ] Record a 1-2 minute demo clip showing `DRY_RUN_ALLOW` at `$0.10` and `DENY` at `$0.05`.
- [ ] Submit final project before `2027-01-16`.

## 2. Race Updates Side Bounty (`$1,000 USDC`)

- Listing: `https://earn.superteam.fun/listing/build-station-winter-challenge-race-updates`
- Tags: `@SuperteamVN @solana #WinterChallenge #RaceUpdates`
- Simple 90-second clip outline:
  1. **0:00-0:15:** Show the live terminal running `./bin/solpay-mcp probe /v1/pro/perp-microstructure`. Say: "I built a tiny gate so my AI agents can call paid Solana x402 APIs without draining my wallet."
  2. **0:15-0:45:** Open `http://127.0.0.1:8790`. Click probe with `max_per_call = 0.10` (dry-run). Point out the decoded Solana mint, `payTo`, PayAI `feePayer`, and `DRY_RUN_ALLOW`.
  3. **0:45-1:10:** Lower `max_per_call` to `0.05` and click again. Show `DENY` and the row in the SQLite ledger. Mention dry-run keeps `spent_today` at 0.
  4. **1:10-1:30:** Show the GitHub repo URL. Note it's pure Python stdlib and never stores keys.

## 3. MCP Directories & PayAI Bazaar (later)

1. Send one real `$0.10` USDC call (Solana or Base) to `https://dietpi.tail74caed.ts.net/x402/v1/pro/perp-microstructure` so PayAI Bazaar / x402scan indexes the endpoint.
2. Submit `https://github.com/HoangQuan28/solpay-mcp` on `glama.ai` (reads `glama.json`) and `smithery.ai` (reads `smithery.yaml`).
