# Twiggy Genie

AI-first food ordering assistant with an MCP server, built for India AI Open, Round 2.

Status: in progress. Plan and timeline in [docs/plan.md](docs/plan.md). Brief in [docs/brief.md](docs/brief.md).

Live link, test-token steps and eval results will be added here.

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

## Deploy (Render + Neon)

1. Create a Neon project and copy its connection string.
2. In Render: New → Blueprint, pick this repo. It reads `render.yaml`.
3. Set `DATABASE_URL` in the Render dashboard when asked.
4. After deploy, `https://<your-app>.onrender.com/health` should show 120 restaurants and 3,000 dishes.
