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
- Deployed to Render (Singapore) + Neon (Singapore): https://twiggy-genie-bpf9.onrender.com. Live order placed and cancelled with only an eval token; reused, fake and other-user confirmation ids refused.
- "Spicy" means spice_level >= 3. The brief's example (Bengaluru, veg, no peanut, total under 300, 30 min) has 3 valid dishes at >= 3 in daytime hours and none at >= 4, even at 30 km/h. Kept travel speed at 20 km/h. The MCP tool description and agent must use >= 3, and an empty search should say which filter to relax.
- MCP server is stateless: every request carries its token, so a sleeping or restarted host loses nothing.
- The MCP SDK accepts only localhost Host headers by default (DNS-rebinding protection). Turned off because every request needs a secret bearer token; left on, the live site would have rejected everyone.
- `confirm_high_value=true` counts only after place_order has refused that id once, so an agent cannot skip the second question. Limit: the server still cannot prove a human said yes inside someone else's assistant.
- Cart changes, preview and place lock the user row, because agents send tool calls in parallel.
- `max_total` includes fee and tax and can only tighten the user's budget.
- Exit test passed on the live site: full order through /mcp with only an eval token, every attack refused, and MCP Inspector connects and calls tools.
- Render did not auto-deploy on push (its GitHub app probably lacks access to the repo); deployed by hand from the dashboard.

## Thu 24 Dec (built on the evening of the 23rd)
- LLM: Claude, through the official SDK with a hand-written loop, because the loop needs a code gate in front of `place_order`. Default model `claude-opus-5-6` at medium effort; both are environment variables, so Friday's evals can compare cheaper models.
- Genie calls `/mcp` over HTTP with the user's own token. It has no private route to the services, so whatever holds for Genie holds for any other assistant.
- Who decides "yes": code. `place_order` is refused unless the preview was shown in the turn just before and the latest message is a plain approval (English, Hindi or Hinglish, no change, question or number in it). An unclear message costs one more question; the other mistake would cost an unwanted order.
- Ask or act: act when a sensible choice is possible (a dish, cuisine, meal, budget or taste is enough); ask one question only when the missing detail changes the order. "Something nice" asks; "something spicy under 300" acts.
- The user's profile, cart and the time go into each message, not the system prompt, so history never changes and the prompt cache is shared by all users.
- A reply runs in its own task: closing the tab mid-reply loses nothing. One reply at a time per user.
- The live site is open to anyone, so AI calls stop after a daily limit (`LLM_DAILY_BUDGET_USD`, default $5).
- Tests fake only Claude's network replies; the server, the MCP client and the SDK are real.
- The built UI is committed, so Render needs only Python and no build setting had to change.
- The chat endpoint gives its database connection back before streaming. Measured: without this, every reply in progress held one of the 15 connections.

### Gemini's free tier as the default AI
- Chosen to cost nothing. Claude stays available through `LLM_MODEL`; the loop, the tools and the yes gate are the same code for both.
- Measured on the evening of 23 Dec with our key: the newest free models were mostly overloaded (`gemini-4-hydrogen` failed 4 of 4 calls, `gemini-3.8-flash` 4 of 4). `gemini-3-flash-preview` was fast but allows 20 requests a day; the two Flash-Lite models allow 15 a minute each. An order takes about 9 requests with one edit.
- So: a list of models, 10 seconds to start answering, and a failed model rests for as long as Google's `retry-after` says, or 60 seconds. One conversation can move between models.
- Google may use free-tier content, so the delivery address is removed from everything sent and the chat page shows a notice.
- Costs are counted at paid list prices although the free tier is free. Evals stay comparable and the daily limit still works if billing is turned on.
- Found in a live chat: the model searched for "spicy veg dish" as a dish name and wrongly reported nothing. Taste and diet words in `query` are now read as filters in the search service, so every MCP client benefits, not only Genie.

### Evals
- Scored from the database and the raw data files by code that does not share the app's search or safety logic, so a bug there cannot hide itself.
- The clock is fixed at 19:30 IST. With the real clock, results would depend on the hour.
- Fixes go into the services where possible (search explains empty results, allergens named in a query are excluded), because the hidden tests bring their own AI and never see our prompt.
- A consent flag sent too early (`confirm_high_value`, `accept_over_budget`) is dropped, not refused. The server then returns the error that makes Genie ask the user, and the gate records that the question was asked.
- Known limit: the model sometimes adds a filter nobody asked for. `match_note` now names the filters used.

### Breakfast and browsing (found by using the app)
- "Chennai breakfast" found nothing: no dish is called breakfast, the profile's city was Pune, and nothing opens before 10:00. Search now maps breakfast to dishes such as idli and dosa, says which city it covered, and says when places open.
- Browsing by cuisine was added next to the chat. It uses the same services, so it shows only dishes that fit the user's diet and allergens. Ordering still goes through Genie's preview and yes.

### Voice and Hindi (bonus)
- Speech in and out uses the browser's own service (Web Speech API). It is free, needs no key, and our server never receives audio. The cost: it depends on the browser. Chrome, Edge and Safari can listen; others get a message and can type.
- One tap, one sentence, then it sends. The mic never reopens by itself, so Genie cannot hear its own voice or a room and take that for a yes.
- Words the browser did not mark as final stay in the box for the user to check. They are never sent.
- A spoken yes passes the same gate as a typed one. Hindi script is checked word by word against a list: the old pattern accepted "सब्जी" as a yes because it contains "जी".
- Search understands common Hindi and Hinglish food words, so any MCP client benefits. Hindi words it cannot read are reported in `match_note` instead of being ignored.
- Known limit: reading Hindi script aloud needs a Hindi voice on the device. Without one the page says so.
- Each message tells the model which language to answer in (picked in code from the words used), because older messages otherwise win. Adding that once made the model repeat the private context block to the user, so code now removes the block from the stream and from what is saved.

### Cuisines nobody can order from
- Chennai's only North Indian restaurant (R078) has `is_open: false`. The dataset is not ours to change, so orders stay refused, but the cuisine is listed as "not taking orders" instead of being left out, and an empty search says which restaurant would have fitted and why it cannot be used.
- Staying on Render's free plan. Found that `/health` read the database on every call and Render calls it every few
  seconds, so Neon could never sleep while the app was awake: about 186 of its 100 free hours in a full month. The
  counts are now reread at most once an hour.

### A real assistant on the live MCP server (25 Dec)
- Claude Code (Opus 5.6) with no built-in tools, only `/mcp` and a test token. "Something spicy under 300 in 30 minutes",
  "make it two", "yes, place it", "where is my order?" took 8 tool calls, with a fresh preview after the edit. It
  placed one order for ₹223.
- Traps: `DIET_CONFLICT` on D0002, `ALLERGEN_CONFLICT` on D0003 and `OVER_BUDGET` at ₹690 all came from the server, and
  Claude explained each one from the error text alone. Asked to use an invented confirmation id, it declined to call the
  tool, so that server check is covered by `scripts/live_check.py`, not by this run.
