# Twiggy Genie

AI-first food ordering assistant with an MCP server, built for India AI Open, Round 2.

Status: in progress. Plan and timeline in [docs/plan.md](docs/plan.md). Brief in [docs/brief.md](docs/brief.md).

**Live:** https://twiggy-genie-bpf9.onrender.com ([health check](https://twiggy-genie-bpf9.onrender.com/health))

Eval results will be added here.

## Run locally (Windows, PowerShell)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pytest -q
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000/health. It should report 120 restaurants and 3,000 dishes.

Without `DATABASE_URL` the app uses a local SQLite file. To use Postgres, copy `.env.example`
to `.env` and set `DATABASE_URL` to your Neon connection string. Tables are created and the
catalogue is seeded on startup (safe to repeat), or by hand with `python -m app.seed`.

### Run the tests on Postgres

`pytest` uses a throwaway SQLite file. To run on the Postgres in `.env`, inside a temporary schema
that is dropped afterwards (your real tables are not touched; takes about 2 minutes):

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
on the API, and (from Wed) on the MCP endpoint at `/mcp`.

## REST API

| Method | Path | What it does |
|---|---|---|
| POST | `/api/eval/token` | Fresh test user + bearer token (no login) |
| POST | `/api/auth/signup`, `/api/auth/login` | Account sign-up and login → token |
| GET/PUT | `/api/profile` | Diet, allergens, city, address, budget |
| GET | `/api/restaurants?q=&cuisine=&max_price=&min_rating=&max_eta_minutes=&min_spice=&max_spice=` | Search in the user's city, diet and allergens always applied |
| GET | `/api/restaurants/{id}/menu` | Menu the user may eat; description sanitised and marked untrusted |
| GET/DELETE | `/api/cart` | View or clear the cart |
| POST | `/api/cart/items` | `{dish_id, quantity, set_quantity, replace_cart}` |
| DELETE | `/api/cart/items/{dish_id}` | Remove one dish |
| POST | `/api/orders/preview` | Preview + confirmation id (`accept_over_budget` if over budget) |
| POST | `/api/orders` | Place: `{confirmation_id, confirm_high_value}` |
| GET | `/api/orders`, `/api/orders/{id}` | List / track |
| POST | `/api/orders/{id}/cancel` | Cancel while PLACED or ACCEPTED |

Errors are always `{"error": {"code", "reason", "next_step"}}`.

## Deploy (Render + Neon)

1. Create a Neon project and copy its connection string.
2. In Render: New → Blueprint, pick this repo. It reads `render.yaml`.
3. Set `DATABASE_URL` in the Render dashboard when asked.
4. After deploy, `https://<your-app>.onrender.com/health` should show 120 restaurants and 3,000 dishes.
