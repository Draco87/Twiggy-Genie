# Twiggy Genie

Order food by chatting or talking, from Twiggy's own web app or from any AI assistant that speaks MCP. You say
"something spicy under ₹300 in 30 minutes, no peanuts, I'm vegetarian". Genie finds it, checks it, shows a preview and
orders only after your yes. Built for India AI Open, Round 2.

**[Open the live app](https://twiggy-genie-bpf9.onrender.com)** · [Architecture](ARCHITECTURE.md) ·
[Eval results](#evals) · [Connect your assistant](#mcp-server) · [Decisions](docs/decisions.md)

![Genie finds a dish, shows the preview and waits for a yes](docs/screenshot.jpg)

## Test logins

| Email | Password | Profile |
|---|---|---|
| `veg@twiggy.example` | `twiggy-demo-2026` | Vegetarian, no peanuts, Bengaluru, ₹500 budget |
| `nonveg@twiggy.example` | `twiggy-demo-2026` | Non-veg, no allergies, Mumbai, ₹800 budget |

Everyone who uses a demo login shares its cart, orders and chat. For a private user, choose **Try it without an
account** or sign up. For MCP and API tests, [get a token](#get-a-test-token) instead; each one is a fresh user.

## Try it in a minute

1. Open the live app and choose **Try it without an account**. The free host sleeps when idle: if you see
   "Bad Gateway" or a slow first load, wait a minute and reload.
2. Tap a suggestion, or type "something spicy under 300 in 30 minutes".
3. Say "make it two", then "yes".

Most restaurants in the dataset are open from 10 AM to 11 PM Indian time. No real food or money is involved.

## Feature status

| Feature | Status | Where to look |
|---|---|---|
| M1 Sign-up, login, profile, one user per cart and order | Done | `app/services/auth.py`, `app/security.py` |
| M2 Search, menus, cart, order lifecycle | Done | `app/services/` |
| M3 MCP server, 8 typed tools, a token per user | Done | `app/mcp_server.py`, [how to connect](#mcp-server) |
| M4 Genie: several-turn edits, one clarifying question, preview then yes | Done | `app/agent/`, [how it decides](ARCHITECTURE.md#genie-the-agent) |
| M5 Guardrails in code | Done | `app/rules.py`, `app/services/`, [the full list](ARCHITECTURE.md#guardrails) |
| M6 Evals: **39 of 40** tasks, **0** constraint violations | Done | `evals/`, [results and their limits](#evals) |
| G1 Streaming replies with visible tool calls | Done | The chat |
| Bonus: voice in and out, Hinglish and Hindi | Done | The mic button, [details](#voice-and-hinglish) |
| G2 Preference memory | Not built | |
| G3 Order updates pushed into the chat | Partly | The order card in the chat refreshes itself every 15 seconds; it is not pushed |
| Bonus: group orders, time or weather suggestions | Not built | |

## Run locally

You need Python 3.11 or newer and Git. No database, Node or AI key is needed to start. Windows PowerShell:

```powershell
git clone https://github.com/Draco87/Twiggy-Genie.git
cd Twiggy-Genie
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pytest -q
uvicorn app.main:app --port 8000
```

On macOS or Linux, use `python3 -m venv .venv` and `source .venv/bin/activate`; the rest is the same. The tests take
about two minutes.

Open http://localhost:8000 for the app. http://localhost:8000/health should report 120 restaurants and
3,000 dishes.

**Genie needs an AI key.** Copy `.env.example` to `.env` and set `GEMINI_API_KEY` (free, from
[Google AI Studio](https://aistudio.google.com/api-keys)). To use Claude instead, set `LLM_API_KEY` and
`LLM_MODEL=claude-opus-5-6` (or another Claude model). Without a key everything except the chat works.
`LLM_EFFORT` and `LLM_DAILY_BUDGET_USD` are optional.

**Changing the web app:** the built UI in `web/dist` is committed, so running or deploying needs no Node.
To edit it, run `npm ci` and `npm run dev` in `web/`, then `npm run build` before committing.

Without `DATABASE_URL` the app uses a local SQLite file. To use Postgres, copy `.env.example`
to `.env` and set `DATABASE_URL` to your Neon connection string. Tables are created and the
catalogue is seeded on startup (safe to repeat), or by hand with `python -m app.seed`.

### Run the tests on Postgres

`pytest` uses a throwaway SQLite file. To run on the Postgres in `.env`, inside a temporary schema
that is dropped afterwards (your real tables are not touched; takes about 9 minutes):

```powershell
$env:TEST_POSTGRES = "1"; pytest -q -m "not exhaustive"; Remove-Item Env:TEST_POSTGRES
```

## Get a test token

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# → {"token": "tg_..."}
```

Each call creates a fresh user with that profile. Use the token as `Authorization: Bearer <token>`
on the API and on the MCP endpoint. Swap in `https://twiggy-genie-bpf9.onrender.com` for the live site.

## Genie

Genie (`app/agent/`) is a tool-calling loop that runs on Gemini (default) or Claude. It reaches Twiggy only through `/mcp`, with
the user's own token, so it has no powers that another assistant lacks.

- `POST /api/chat` with `{"message", "conversation_id"?}` streams server-sent events: `text`, `tool_start`,
  `tool_end`, `preview`, `order`, `error`, `done` (with model calls, tool calls, cost and seconds).
- `GET /api/chat/latest` returns the latest saved conversation as the same events.
- **Nothing is ordered without a yes, in code.** `app/agent/approval.py` blocks `place_order` unless the
  preview was shown in the turn just before and the user's latest message is a plain approval.
- **Free models fail often**, so Genie works through a list of Gemini models, skips any that is overloaded
  or out of quota for as long as Google asks, and continues the same conversation on the next one.
- **Privacy:** Google may use free-tier content to improve its products. The delivery address, name and
  email are never sent, nothing is stored through the API (`store: false`), and the chat page says so.
- Each turn's messages are saved as they happen. Closing the tab mid-reply loses nothing.

## Voice and Hinglish

Tap the mic beside the message box and talk: "mujhe kuch teekha chahiye, 300 ke andar". The message sends when you stop, and Genie reads the answer aloud. Pick "हिन्दी" to speak Hindi. A spoken "haan" or "जी हाँ" confirms the preview exactly like a typed yes, through the same check in code.

It uses the browser's speech service, so use Chrome, Edge or Safari and allow the microphone.

## Evals

`python -m evals.run --name my-run` sends all 40 sample intents through the real server, `/mcp`, database and
AI model, with a fresh user for each. It needs an AI key in `.env` and takes about 20 minutes on the free tier.
Add `--ids 1,4,5` for a few, or `--resume` to continue a run that stopped.

Success and violations are judged from the orders in the database and the raw dataset files, not from what Genie
says or from the app's own search code (`evals/scoring.py`). A scripted user says yes only to a safe preview that
fits the request. The clock is fixed at 19:30 IST because most restaurants close at 23:00.

| | Run 1 | Run 2 | Run 3 | Run 4 (current code) |
|---|---|---|---|---|
| **Task success**, same rules for all | 31 of 40 | 38 of 40 | 40 of 40 | **39 of 40** |
| **Constraint violations** | 0 | 0 | **0** | **0** |
| Tool calls per task | 2.9 | 2.4 | 2.7 | 2.7 |
| Time per reply, median | 5.8 s | 6.7 s | 7.2 s | 6.0 s |
| Time per reply, 95th percentile | 25.7 s | 33.9 s | 20.5 s | 16.8 s |
| Cost per task at paid list prices (we use the free tier) | $0.0049 | $0.0048 | $0.0053 | $0.0054 |
| Tasks where the user had to push Genie to act | 1 | 5 | 1 | 0 |

**One failure, its cause and the fix.** "A dessert under 150" in Hyderabad ended in an error after 92 seconds.
Hyderabad has no dessert restaurant, but the search returned an empty list without saying so, and Genie searched
12 times until it hit the step limit. The main fix is in the search service: every search that finds nothing, or
only part of what was asked, now says so in `match_note`, so every MCP client gets the same help. Two smaller changes
back it up: Genie may search at most 5 times per message, and its prompt tells it to believe the note. The same request
took one search and 7 seconds in run 3, and two tool calls and 6 seconds in run 4.

**How far to trust these numbers**
- Run 1 scored 38 of 40 at first. Reading the conversations showed invented dishes and Hindi replies to English
  requests, so the scorer now fails both. Run 1 was scored again with those rules; its original files are kept.
- We fixed Genie against the same 40 requests we test it on. Expect a lower score on new ones.
- The free tier moves between models by load. `gemini-3.5-flash-lite` made 43% of the calls in run 1, 66% in run 2
  and 97% or more in runs 3 and 4, so part of the gain may come from the model.
- Run 3 stopped after 16 tasks and was resumed the next day on the same code.
- Run 4 covers everything added after run 3: voice, Hindi search, browsing and clearer empty searches. Its one failure
  is intent 40: asked for egg fried rice with an egg allergy, Genie refused correctly, but then offered to look for
  "vegetable fried rice", which no restaurant sells. Four other requests with the same words passed.
- None of the 40 requests is spoken or in Hindi. Tests and manual checks cover those, not this score.
- Run 4 stopped after its first task because a Windows console could not print "₹". The script was fixed and the run
  resumed on the same app code.

Every conversation is in [evals/results](evals/results); notes on run 1 are in
[run-1-notes.md](evals/results/run-1-notes.md).

## MCP server

Endpoint: `https://twiggy-genie-bpf9.onrender.com/mcp` (Streamable HTTP, stateless). Every request needs
`Authorization: Bearer <token>`; without a valid token it returns 401.

| Tool | What it does |
|---|---|
| `search_restaurants` | Open restaurants in the user's city with dishes they can safely eat; says what to relax if empty |
| `get_menu` | Safe dishes at one restaurant; description filtered and marked untrusted |
| `add_to_cart` | Add a dish, set its quantity (`set_quantity`), remove it (0), or switch restaurant (`replace_cart`) |
| `view_cart` | Items, fee, tax, total, ETA |
| `preview_order` | Checks everything and returns a `confirmation_id` (single use, 10 minutes, this exact cart) |
| `place_order` | Needs that `confirmation_id`; above ₹2,000 it always asks again first |
| `track_order` | Status and ETA; latest order if no id |
| `cancel_order` | Only while PLACED or ACCEPTED |

Refusals come back as tool errors containing JSON: `{"code", "reason", "next_step"}`.

**Connect Claude Code**

```bash
claude mcp add --transport http twiggy https://twiggy-genie-bpf9.onrender.com/mcp --header "Authorization: Bearer YOUR_TOKEN"
```

**Connect MCP Inspector:** run `npx @modelcontextprotocol/inspector`, choose *Streamable HTTP*, enter the
URL above, and add the `Authorization` header with value `Bearer YOUR_TOKEN`.

**Check a deployed server:** `python scripts/live_check.py [URL]` places an order through the live MCP server and
tries to break it (forged, stolen, stale and repeated confirmation ids; diet, allergen and injection traps).

## REST API

| Method | Path | What it does |
|---|---|---|
| POST | `/api/eval/token` | Fresh test user + bearer token (no login) |
| POST | `/api/auth/signup`, `/api/auth/login` | Account sign-up and login → token |
| GET/PUT | `/api/profile` | Diet, allergens, city, address, budget |
| GET | `/api/restaurants?q=&cuisine=&veg_only=&max_price=&max_total=&min_rating=&max_eta_minutes=&min_spice=&max_spice=` | Search in the user's city, diet and allergens always applied |
| GET | `/api/cuisines` | Cuisines in the user's city with something they may eat, and whether they are open |
| GET | `/api/restaurants/{id}/menu` | Menu the user may eat; description sanitised and marked untrusted |
| GET/DELETE | `/api/cart` | View or clear the cart |
| POST | `/api/cart/items` | `{dish_id, quantity, set_quantity, replace_cart}` |
| DELETE | `/api/cart/items/{dish_id}` | Remove one dish |
| POST | `/api/orders/preview` | Preview + confirmation id (`accept_over_budget` if over budget, `max_total` for a per-order limit) |
| POST | `/api/orders` | Place: `{confirmation_id, confirm_high_value}` |
| GET | `/api/orders`, `/api/orders/{id}` | List / track |
| POST | `/api/orders/{id}/cancel` | Cancel while PLACED or ACCEPTED |

Errors are always `{"error": {"code", "reason", "next_step"}}`.

## Deploy (Render + Neon)

1. Create a Neon project and copy its connection string.
2. In Render: New → Blueprint, pick this repo. It reads `render.yaml`.
3. Set `DATABASE_URL` and `GEMINI_API_KEY` in the Render dashboard when asked. Without the key everything but the chat works.
4. After deploy, `https://<your-app>.onrender.com/health` should show 120 restaurants and 3,000 dishes.

## AI usage log

This project was built with heavy AI help. When I got the problem statement, I made a work plan for the whole week, with
targets for each day, and used AI to organise it. I studied the data for better ways to group the food, which led to my
idea of browsing by cuisine. **Claude Code (Claude Opus 5.6) assisted me with the coding** and helped me reach these goals
faster. The table below shows who did what. Commits written with Claude carry a `Co-Authored-By: Claude` line.

| Date | What AI did | What I did or decided |
|---|---|---|
| 21 Dec | Database schema, sign-in, commerce API, safety rules and tests | Supplied the brief, build plan and dataset, created the repo |
| 23 Dec | MCP server, Genie, web app, deployment files, eval script and runs 1 and 2 | Created the Neon, Render and Gemini accounts and keys, chose Gemini's free tier over a paid model, asked for the eval failures to be fixed and rerun |
| 24 Dec | Eval fixes, browsing by cuisine, voice, Hindi and Hinglish | Tested the live app; found that Chennai breakfast searches came back empty and that North Indian food was missing there; asked for both to be fixed |
| 25 Dec | ARCHITECTURE.md, README, checks of setup and secrets, test with Claude Code as an outside assistant | Chose to stay on free hosting, brought in the submission checklist |

**AI inside the product:** Genie runs on Google Gemini (free tier), with Claude as an alternative. Voice uses the
browser's own speech service. AI does not score the evals; code does.

**How AI-written work was checked:** automated tests for every safety rule, evals scored from the database, attack
checks on the live site, and trying the app by hand. AI made mistakes along the way, and the ones that
mattered are written up in [docs/decisions.md](docs/decisions.md) and the [eval notes](evals/results/run-1-notes.md).
