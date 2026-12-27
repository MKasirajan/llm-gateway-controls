# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-27

First release: a small reference LLM gateway that runs offline against a mock provider.

### Added

- FastAPI gateway with one `/v1/chat` route forwarding to a deterministic mock provider
  with two priced model tiers, `economy` and `premium`.
- Attribution: every call must carry `X-Team`, `X-Product` and `X-Use-Case`; a call
  without them is refused with a 400 before any tokens are spent.
- SQLite call log with tokens, latency, exact cost, requested model, route and cache
  hit for each call; the row id comes back in `X-Call-Id`.
- Monthly budgets per team and per product from YAML: a soft limit adds an
  `X-Budget-Warning` header, a hard limit returns 429 with `Retry-After` until the month
  rolls over.
- Rule-based routing by use case and prompt length, reported in `X-Route` and
  `X-Route-Reason`.
- Exact-match prompt cache with a TTL, scoped per team; cache hits cost nothing.
- `gateway chargeback` command: a month of spend by team and product as a table or CSV.
- One OpenTelemetry span per call, to the console by default, OTLP with the `otlp`
  extra, or off.
- README walkthrough (start, call, hit a budget, read the chargeback), checked by a test.
- CI on Python 3.11, 3.12 and 3.13: ruff, strict mypy and pytest.

[0.1.0]: https://github.com/MKasirajan/llm-gateway-controls/releases/tag/v0.1.0
