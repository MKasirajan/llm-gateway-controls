# llm-gateway-controls

**Status: work in progress — first release (v0.1.0) planned for 26 Dec 2026.**

When several teams call LLMs, the controls that matter to a budget owner sit in one place: the gateway in front of the models. Who called, for which product, at what cost, inside which budget — and what happens when the budget runs out.

This repo is a small, readable reference gateway that runs entirely offline against a mock model provider, so the controls can be read and tested without an API key.

## What it will do (v0.1.0)

- **Attribution** — every request carries team, product and use-case headers; requests without them are refused.
- **Logging** — one row per call (tokens, latency, cost, cache hit, route) in SQLite.
- **Budgets** — per team and per product, with soft (warn) and hard (block) limits.
- **Routing and caching** — send simple requests to a cheaper model tier; cache repeated prompts.
- **Chargeback** — a monthly report of spend by team and product.
- **Traces** — OpenTelemetry spans for each call, exportable to any OTLP backend.

## Plan

The day-by-day build plan is in [ROADMAP.md](ROADMAP.md).

## License

MIT — see [LICENSE](LICENSE).
