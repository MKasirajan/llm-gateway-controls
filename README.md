# llm-gateway-controls

**Status: v0.1.0, 27 Dec 2026. See [CHANGELOG.md](CHANGELOG.md).**

When several teams call LLMs, the controls that matter to a budget owner sit in one place: the gateway in front of the models. Who called, for which product, at what cost, inside which budget — and what happens when the budget runs out.

This repo is a small, readable reference gateway that runs entirely offline against a mock model provider, so the controls can be read and tested without an API key.

## What it does

- **Attribution** — every request carries team, product and use-case headers; requests without them are refused.
- **Logging** — one row per call (tokens, latency, cost, cache hit, route) in SQLite.
- **Budgets** — per team and per product, with soft (warn) and hard (block) limits.
- **Routing and caching** — send simple requests to a cheaper model tier; cache repeated prompts.
- **Chargeback** — a monthly report of spend by team and product.
- **Traces** — OpenTelemetry spans for each call, exportable to any OTLP backend.

## Walkthrough

Five minutes, no API key: start the gateway, make a call, run a team into its budget
and read the bill. Everything below is real output from v0.1.0 against the mock
provider. The team, product and use-case names are made up.

**1. Start the gateway** with a deliberately tiny budget,
[`examples/walkthrough-budgets.yaml`](examples/walkthrough-budgets.yaml) (team `support`:
warn at $0.0005, block at $0.001), so a handful of calls is enough to cross it:

```bash
uv sync
GATEWAY_BUDGETS=examples/walkthrough-budgets.yaml GATEWAY_TRACES=off \
  uv run uvicorn llm_gateway_controls.app:app
```

**2. Make a call.** Without the attribution headers it is refused before any tokens
are spent:

```bash
curl -s localhost:8000/v1/chat -H 'content-type: application/json' \
  -d '{"model": "economy", "messages": [{"role": "user", "content": "Where is my parcel?"}]}'
```

```json
{"detail":"Missing attribution header(s): X-Team, X-Product, X-Use-Case. Every call must send X-Team, X-Product, X-Use-Case so its cost can be charged back."}
```

With them it goes through, is logged as call 1, and says what it cost:

```bash
curl -si localhost:8000/v1/chat -H 'content-type: application/json' \
  -H 'X-Team: support' -H 'X-Product: help-centre' -H 'X-Use-Case: parcel-tracking' \
  -d '{"model": "economy", "messages": [{"role": "user", "content": "Where is my parcel?"}]}'
```

```text
HTTP/1.1 200 OK
x-call-id: 1
x-route: economy
x-route-reason: requested

{"model":"economy","message":{"role":"assistant","content":"[economy] You said: Where is my parcel?"},"usage":{"prompt_tokens":5,"completion_tokens":10,"total_tokens":15,"cost_usd":0.0000175}}
```

**3. Hit the budget.** Send the same team's returns bot to the premium tier four
times. Each call costs $0.000295. From the second one the team is past its soft limit,
so the call still goes ahead but carries a warning with the spend so far, this call
included:

```bash
for i in 1 2 3 4; do
  curl -s -o /dev/null -w '%{http_code}  %header{x-budget-warning}\n' \
    localhost:8000/v1/chat -H 'content-type: application/json' \
    -H 'X-Team: support' -H 'X-Product: returns-bot' -H 'X-Use-Case: policy-summary' \
    -d '{"model": "premium", "messages": [{"role": "user", "content": "Summarise the returns policy for a customer."}]}'
done
```

```text
200
200  team 'support' has spent $0.0006075 this month (soft limit $0.0005, hard limit $0.001)
200  team 'support' has spent $0.0009025 this month (soft limit $0.0005, hard limit $0.001)
200  team 'support' has spent $0.0011975 this month (soft limit $0.0005, hard limit $0.001)
```

Now past the hard limit, the fifth call is blocked until the month rolls over. A
call for another team (`X-Team: claims`) still goes through.

```text
HTTP/1.1 429 Too Many Requests
retry-after: 380497

{"detail":"Monthly budget exhausted: team 'support' has spent $0.0011975 this month (soft limit $0.0005, hard limit $0.001). Calls resume on 2027-01-01 (UTC), or ask the budget owner to raise the hard limit."}
```

**4. Read the chargeback.** Stop the gateway and ask for the month's bill, here after
one more call from the `claims` team:

```bash
uv run gateway chargeback --month 2026-12
```

```text
Chargeback for 2026-12 (UTC)

team     product       calls  cache hits  tokens  cost (USD)
-------  ------------  -----  ----------  ------  ----------
claims   triage            1           0      27      0.0000
claims   (team total)      1           0      27      0.0000
support  help-centre       1           0      15      0.0000
support  returns-bot       4           0     108      0.0012
support  (team total)      5           0     123      0.0012
-------  ------------  -----  ----------  ------  ----------
TOTAL                      6           0     150      0.0012
```

The blocked call is not on the bill. Mock-provider prices are tiny, so the table's
rounding hides the economy calls; the CSV keeps the exact cost of each line:

```bash
uv run gateway chargeback --month 2026-12 --format csv
```

```text
month,team,product,calls,cache_hits,prompt_tokens,completion_tokens,cost_usd
2026-12,claims,triage,1,0,11,16,0.0000295
2026-12,support,help-centre,1,0,5,10,0.0000175
2026-12,support,returns-bot,4,0,44,64,0.001180
```

This walkthrough is also a test ([`tests/test_walkthrough.py`](tests/test_walkthrough.py)),
so the output above is checked on every pull request. The log is `gateway.db` in the
working directory; delete it to start again.

## Plan

The day-by-day build plan, and what comes after v0.1.0, is in [ROADMAP.md](ROADMAP.md).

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
