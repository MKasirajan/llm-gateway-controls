# Roadmap

One step per working day. Each step lands as its own pull request, reviewed and merged by me.

## v0.1.0 — 18 to 27 Dec 2026

- [x] **1. Skeleton and mock provider (Fri 18 Dec)** — `pyproject.toml` (uv, Python 3.11+), `src/` layout, ruff + mypy + pytest, GitHub Actions CI. Minimal FastAPI gateway with one `/v1/chat` route forwarding to a deterministic mock provider (two model tiers with different prices). Tests with FastAPI's test client.
- [x] **2. Attribution and logging (Sat 19 Dec)** — required `X-Team`, `X-Product`, `X-Use-Case` headers; SQLite call log (tokens, latency, cost, route, cache hit). Tests for refusal and for the log row.
- [x] **3. Budgets (Mon 21 Dec)** — YAML budget config per team/product; soft limit adds a warning header, hard limit returns 429 with a clear message. Tests for both.
- [x] **4. Routing and caching (Tue 22 Dec)** — rule-based router (prompt length / use case → tier); exact-match prompt cache with TTL. Tests that routing and cache hits change cost as expected.
- [x] **5. Chargeback and traces (Thu 24 Dec)** — `gateway chargeback --month 2026-12` report by team and product; OpenTelemetry spans per call with a console exporter by default and OTLP optional.
- [x] **6. Docs and release (Sun 27 Dec)** — README with a walkthrough (start, call, hit a budget, read the chargeback), CHANGELOG, tag v0.1.0. Ready to make public after a final review.

## Later (January 2027)

- Feed the call log into `cost-per-resolved-case`.
- Semantic cache option.
- Per-request redaction hook.

## Working rules

- Offline by default: the mock provider is the only provider in tests and examples. No real API keys anywhere in the repo.
- Every step keeps CI green; tests ship with the code they test.
- Plain-English PR descriptions: what changed, why, how to check it.
