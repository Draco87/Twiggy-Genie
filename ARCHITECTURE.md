# Architecture

Twiggy Genie is one deployed service with four doors: a REST API, an MCP server, a chat agent and a web page.
All of them end in the same service layer, and every safety rule lives there. **The AI can be wrong, or
hostile, without an unsafe order going through.**

```mermaid
flowchart TB
  Browser["Web app (React)<br/>chat, voice, browse, cart"]
  Other["Any MCP client<br/>Claude, Cursor, hidden tests"]
  LLM["Gemini or Claude"]

  subgraph Render["One FastAPI service on Render"]
    API["REST API<br/>/api"]
    Genie["Genie<br/>/api/chat, streaming"]
    Gate["Yes gate<br/>approval.py"]
    MCP["MCP server<br/>/mcp, 8 tools"]
    Services["Services<br/>search, cart, orders, auth"]
    Rules["Rules<br/>pure functions"]
  end

  DB[("Postgres<br/>on Neon")]

  Browser --> API
  Browser --> Genie
  Genie <--> LLM
  Genie --> Gate
  Gate -->|"HTTP, user's own token"| MCP
  Other -->|"HTTP, bearer token"| MCP
  API --> Services
  MCP --> Services
  Services --> Rules
  Services --> DB
```

Genie gets no private route. It calls `/mcp` over HTTP with the user's own token, like any other assistant, so
what holds for Genie holds for Claude or Cursor, and our evals exercise the same path the hidden tests use.

## Where things are

| Path | Job |
|---|---|
| `app/rules.py` | Pure rules: diet, allergens, opening hours, ETA, price, injection filter. No database |
| `app/services/` | Search, cart, preview, orders, sign-in. The only code that changes data |
| `app/api.py`, `app/mcp_server.py` | Read input, find the user from the token, call a service. No rules |
| `app/agent/genie.py` | The tool-calling loop |
| `app/agent/approval.py` | Decides in code whether the user said yes |
| `app/agent/gemini.py`, `claude.py` | One adapter per AI provider, chosen by `LLM_MODEL` |
| `app/models.py` | Database schema |
| `web/src/` | React app; the built copy in `web/dist` is served by the same service |
| `evals/` | 40 end-to-end tasks and a scorer that shares no search or safety code with the app |

## Placing an order

The rule from the brief: `place_order` must never succeed without a valid, unexpired confirmation id.

```mermaid
sequenceDiagram
  actor U as User
  participant A as Assistant
  participant S as Twiggy services
  participant D as Database

  U->>A: something spicy under 300
  A->>S: search_restaurants, add_to_cart
  S-->>A: only safe dishes, new cart version
  A->>S: preview_order(max_total 300)
  S->>S: check diet, allergens, hours, city, budget
  S->>D: save confirmation id
  S-->>A: items, total, ETA, confirmation id
  A-->>U: shows the preview, asks for a yes
  U->>A: yes
  A->>S: place_order(confirmation id)
  S->>S: repeat every check
  S->>D: mark id used, only if still unused
  S-->>A: order placed
```

**The confirmation id** is random, stored in the database and tied to one user, one exact cart (version and a hash
of dishes, quantities and prices) and one total. It lasts 10 minutes and works once.

| Attack or accident | What stops it |
|---|---|
| Invented id, or another user's | Not found for this user. Both give the same error, so ids can't be probed |
| Cart changed after the preview | Every cart change cancels outstanding ids; version and hash are compared again |
| Same id sent twice, even at the same moment | One conditional `UPDATE` marks it used. 5 simultaneous calls make 1 order (tested on Postgres) |
| Profile changed after the preview | Diet, allergens, hours and city are checked again when placing |
| Total above ₹2,000 | The first call is always refused. `confirm_high_value` counts only after that refusal is on record |

### Why the confirmation id lives in code

A prompt is a request; the model may ignore it, and a stranger's assistant never sees ours. The id turns "please
show a preview first" into something the server can check: without a preview there is no id, and without an id
there is no order.

**What it cannot prove** is that a human said yes. Another assistant could preview and place on its own. In our own
chat a second gate covers that: `approval.py` lets `place_order` through only if the preview was shown in the turn
just before **and** the user's latest message is a plain yes, in English, Hindi or Hinglish. "Yes, but make it two"
is not a yes. A wrong "no" costs one more question; a wrong "yes" costs an unwanted order.

## Guardrails

| Rule | How it is enforced |
|---|---|
| Diet | Unsafe dishes never appear in search or menus, and are refused at add, preview and place |
| Allergens | Same three checks. Names are mapped to the dataset's 7 ("groundnut" → peanut). An allergy the data doesn't track blocks every dish, because we can't verify it |
| Budget | `OVER_BUDGET` gives no confirmation id. `max_total` can only tighten the user's own budget |
| Closed restaurants | Refused, in Indian time, including hours that cross midnight |
| Hidden instructions in restaurant text | Descriptions are left out of search. `get_menu` removes sentences that read like instructions and labels the rest untrusted |
| One user, one cart | Every query starts from the user behind the token. Changes lock the user's row, because agents send calls in parallel |

The injection filter is a list of patterns, so new wording can get past it. That is why it isn't the real defence:
even a fully fooled model still cannot add an unsafe dish or order without a confirmation id.

Refusals are always `{code, reason, next_step}`, so any assistant can recover without knowing our prompt.

## Genie, the agent

One turn: save the message, call the model, run the tools it asks for, repeat until it answers. Text, tool calls,
previews and orders stream to the page as they happen. Limits: 12 model calls and 5 searches per message, one
reply at a time per user, 3 minutes per reply.

**Ask or act.** Genie acts when a sensible choice is possible, and asks one short question only when the missing
detail would change the order.

| Message | What Genie does | Why |
|---|---|---|
| "something spicy under 300" | Acts | A taste and a price are enough. The preview is the safety net |
| "make it two", empty cart | Asks "two of what?" | Nothing to double |
| "something nice" | Asks | No dish, cuisine, taste or price |

This one is judgement, so it lives in the prompt. A wrong guess costs a sentence, not an order.

**Fix the service first, then the prompt.** When Genie kept searching for food that didn't exist, the main fix was a
`match_note` in the search result saying why nothing matched. Every assistant benefits, not only ours. Genie also got
a limit of 5 searches per message and a prompt line telling it to believe the note.

**Models.** The default is a list of free Gemini models. If one is overloaded or out of quota it rests, and the next
one continues the same conversation. Claude is one setting away. A daily spending limit protects the public site.

**Privacy.** The delivery address is removed from what the model sees; name and email are never included. Speech is
turned into text by the browser, so our server receives no audio.

## Data model

```mermaid
erDiagram
  RESTAURANT ||--o{ DISH : sells
  USER ||--o{ AUTH_TOKEN : has
  USER ||--o| CART : owns
  CART ||--o{ CART_ITEM : holds
  DISH ||--o{ CART_ITEM : in
  CART ||--o{ CONFIRMATION : "previewed as"
  CONFIRMATION ||--o| ORDER : "used once by"
  USER ||--o{ ORDER : places
  ORDER ||--o{ ORDER_ITEM : contains
  USER ||--o{ CONVERSATION : has
  CONVERSATION ||--o{ CHAT_MESSAGE : contains
```

- **Dataset ids are kept** (`R001`, `D0001`), because dish names repeat even inside one restaurant.
- **Passwords** are hashed with scrypt and a random salt. **Tokens** are random, last 30 days and are stored only as hashes.
- **Order items copy the name and price**, so later menu changes don't rewrite old orders.
- **Order status is worked out from the time since placing**, not stored. A sleeping or restarted server cannot freeze an order.
- **Chat history only grows**, one row per message, so a conversation can be replayed exactly.

ETA is preparation time plus straight-line distance at 20 km/h. The total is items + ₹30 delivery + 5% tax. Neither
speed, fee nor tax is in the dataset; those are our assumptions, all in `rules.py`.

## Main choices

| Choice | Why | What we gave up |
|---|---|---|
| One service for everything | One deploy, one log, no cross-site setup | Parts can't be scaled separately |
| Stateless MCP | Every request carries its token, so restarts lose nothing | No server-pushed updates over MCP |
| Hand-written agent loop | The yes gate must sit between the model and `place_order` | Some framework conveniences |
| Free Gemini models with fallback | Costs nothing | Slower and less predictable than a paid model |
| Browser speech | Free, no key, no audio stored | Quality depends on the browser and device |
| Empty allergen list means "none of the 7" | Treating it as unknown would hide 875 of 3,000 dishes | We trust the dataset |

## How it is tested

- **Rules and services:** every rule has tests, including all 3,000 dishes against different profiles.
- **MCP:** a real MCP client over real HTTP. The suite also runs on Postgres in a temporary schema.
- **Agent:** only the AI provider's network replies are faked. The loop, the gate, the MCP client and the server are real.
- **Live site:** `scripts/live_check.py` orders through `/mcp`, then tries forged, stolen, stale and reused ids and the traps.
- **A real outside assistant:** Claude Code, given only the live `/mcp` URL and a token, searched, edited the cart,
  previewed, waited for a yes, ordered and tracked. It was refused a non-veg dish, an allergen and an over-budget preview.
- **Evals:** 40 tasks with a real model. [Results and limits](README.md#evals).

## Known limits

- The free host sleeps when idle, so the first request can take about a minute or fail with a 502 while it wakes.
- There is no rate limit on login or sign-up. A real launch needs one.
- "One reply at a time" and model rest times are kept in memory, which is right for one instance only.
- Order tracking on the page refreshes every 15 seconds; it is not pushed.
- Delivery uses the city centre unless the profile has coordinates. The address text is not geocoded.
- Not built: preference memory and group orders.

Day-by-day reasoning, including what went wrong, is in [docs/decisions.md](docs/decisions.md).
