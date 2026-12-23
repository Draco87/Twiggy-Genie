"""Settings read from environment variables (and .env locally)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
WEB_DIST = ROOT / "web" / "dist"


def _normalise_db_url(url: str) -> str:
    # Neon and Render hand out postgres:// or postgresql:// URLs; SQLAlchemy needs the driver named.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


DATABASE_URL = _normalise_db_url(os.getenv("DATABASE_URL", f"sqlite:///{ROOT / 'twiggy.db'}"))


# ---------- Genie's LLM ----------

LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_MODEL = os.getenv("LLM_MODEL", "").strip() or "claude-opus-5-6"
LLM_EFFORT = os.getenv("LLM_EFFORT", "").strip() or "medium"
# Anyone can open the live site, so stop calling the paid API after this much in 24 hours.
LLM_DAILY_BUDGET_USD = float(os.getenv("LLM_DAILY_BUDGET_USD", "").strip() or 5)
