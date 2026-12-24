# llm-gateway-controls

**Status: work in progress — first release (v0.1.0) planned for 27 Dec 2026.**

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

## Development

Needs [uv](https://docs.astral.sh/uv/) and Python 3.11 or later.

```bash
uv sync                  # create the environment
uv run ruff check .      # lint
uv run ruff format .     # format
uv run mypy              # type-check (strict)
uv run pytest            # tests
```

To run the gateway locally against the mock provider:

```bash
uv run uvicorn llm_gateway_controls.app:app --reload
curl -si localhost:8000/v1/chat -H 'content-type: application/json' \
  -H 'X-Team: support' -H 'X-Product: help-centre' -H 'X-Use-Case: parcel-tracking' \
  -d '{"model": "economy", "messages": [{"role": "user", "content": "Where is my parcel?"}]}'
```

Every call must carry `X-Team`, `X-Product` and `X-Use-Case`; a call without them is
refused with a 400 before any tokens are spent. Each forwarded call is written to a
SQLite log (`gateway.db`, or the path in `GATEWAY_DB`) with its tokens, latency, cost,
the model that answered and whether it was a cache hit. The response's `X-Call-Id`
header is the row id.

### Budgets

Set monthly limits per team and per product in a YAML file and point `GATEWAY_BUDGETS`
at it (see [`examples/budgets.yaml`](examples/budgets.yaml)):

```yaml
teams:
  support:
    soft_usd: 400   # warn
    hard_usd: 500   # block
products:
  help-centre:
    hard_usd: 300
```

```bash
GATEWAY_BUDGETS=examples/budgets.yaml uv run uvicorn llm_gateway_controls.app:app --reload
```

Spend is summed from the call log for the current calendar month (UTC). Past a soft
limit the call still goes ahead and the response carries an `X-Budget-Warning` header
saying who has spent what. Once a hard limit is reached, further calls for that team or
product get a `429` with a plain-English message and a `Retry-After` until the month
rolls over. The check runs before each call, so a budget can be overshot by at most
one call. Teams and products not in the file have no budget.

### Routing and caching

Routing rules live in a YAML file named by `GATEWAY_ROUTING` (see
[`examples/routing.yaml`](examples/routing.yaml)). Rules are tried in order and the
first match picks the model tier, whatever the caller asked for:

```yaml
default_tier: economy              # for calls that ask for model "auto"
rules:
  - name: contract-review-needs-premium
    use_cases: [contract-review]
    tier: premium
  - name: short-prompts-to-economy
    max_prompt_tokens: 200
    tier: economy
```

With no matching rule a call goes to the tier it asked for. Every response says where
it went and why in `X-Route` and `X-Route-Reason` (`rule:<name>`, `requested` or
`default`), and the call log keeps both the requested model and the route.

Set `GATEWAY_CACHE_TTL_SECONDS` to turn on an exact-match prompt cache. A call with
the same team, routed tier and messages as one made within the TTL is answered from
memory: the response carries `X-Cache: hit` and the log row has a cost of zero. The
cache is per team, so one team is never served another team's reply, and it lives in
the gateway process.

```bash
GATEWAY_ROUTING=examples/routing.yaml GATEWAY_CACHE_TTL_SECONDS=300 \
  uv run uvicorn llm_gateway_controls.app:app --reload
```

### Chargeback

The `gateway` command reads the same call log and reports one calendar month (UTC) of
spend by team and product, with team subtotals and a grand total:

```bash
uv run gateway chargeback --month 2026-12               # table
uv run gateway chargeback --month 2026-12 --format csv  # exact costs, for a spreadsheet
```

```text
Chargeback for 2026-12 (UTC)

team     product       calls  cache hits  tokens  cost (USD)
-------  ------------  -----  ----------  ------  ----------
claims   triage            1           0      27      0.0003
claims   (team total)      1           0      27      0.0003
support  help-centre       1           0      27      0.0003
support  returns-bot       1           0      27      0.0003
support  (team total)      2           0      54      0.0006
-------  ------------  -----  ----------  ------  ----------
TOTAL                      3           0      81      0.0009
```

The table rounds to a hundredth of a cent; the CSV keeps the exact cost from the log.
Without `--month` it reports the current month, and `--db` (or `GATEWAY_DB`) points
at the log.

### Traces

Every call is one OpenTelemetry span, `gateway.chat`, carrying the team, product and
use case, the requested and answering model, input and output tokens, the route reason,
whether it was a cache hit, the cost and the call id. A call blocked by a budget is an
error span with the reason and status code. `GATEWAY_TRACES` picks where spans go:

- `console` (default): one JSON line per span on standard output.
- `otlp`: any OpenTelemetry backend over OTLP/HTTP. Install the extra with
  `uv sync --extra otlp` and set the usual `OTEL_EXPORTER_OTLP_ENDPOINT`.
- `off`: nothing.

The gateway uses its own tracer provider and leaves the global one alone.

CI runs the same checks on Python 3.11, 3.12 and 3.13 for every pull request.

## License

MIT — see [LICENSE](LICENSE).
