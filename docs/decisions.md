# Decisions log

Two lines a day. Feeds the walkthrough answers.

## Mon 21 Dec
- Single FastAPI service for API, `/mcp`, agent and React build: one deploy, no CORS.
- Dataset audit: 875 dishes have empty allergen lists; proposed reading is "declares none of the 7" (pending decision D1 in plan.md).

## Tue 22 Dec
- All rules live in `app/rules.py` (pure) and `app/services/` (DB). API and MCP only parse input and call services, so the LLM can be wrong without causing harm.
- Empty dish allergen list = declares none (D1). Unknown *user* allergen (e.g. sesame) blocks every add, because we can't verify it.
- Confirmation id: random `cnf_…`, stored, bound to user + cart version + cart hash + total, 10 min, consumed by a conditional UPDATE so only one caller can ever use it. Another user's id gets the same error as a fake one, so ids can't be probed.
- `HIGH_VALUE_CONFIRMATION_REQUIRED` does not consume the id: the same id works once the user approves the amount. The ₹2,000 check uses the final total including ₹30 fee and 5% tax.
- Hours-closed restaurants (e.g. 18:00–02:00 at noon) can be added to the cart with a warning but can't be previewed or ordered; `is_open: false` ones can't even be added.
- Bug found by tests: SQLite drops timezones, so a stored IST time read back as UTC and orders looked 5½ h in the future. Fix: the clock always returns UTC.

## Wed 23 Dec
- Ran the suite on Neon Postgres in a temporary schema: 99 passed, no Postgres-only bugs. The 10 every-dish tests run on SQLite only, because they are slow over the network.
- Concurrency test: 5 simultaneous place_order calls with one confirmation id create exactly 1 order; the other 4 get CONFIRMATION_USED.
