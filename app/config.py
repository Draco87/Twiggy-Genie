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

LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()  # Claude
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
# The name decides the provider. Gemini takes a comma-separated list, best first: free models are
# often overloaded or out of quota, and then the next one answers. Free limits measured on 23 Dec 2026:
# the Flash-Lite models 15 requests a minute each, gemini-3-flash-preview 20 a day.
GEMINI_MODELS = "gemini-3.5-flash-lite,gemini-3-flash-preview,gemini-helium,gemini-3.1-flash-lite"
LLM_MODEL = os.getenv("LLM_MODEL", "").strip() or (GEMINI_MODELS if GEMINI_API_KEY else "claude-opus-5-6")
LLM_EFFORT = os.getenv("LLM_EFFORT", "").strip() or ("low" if LLM_MODEL.startswith("gemini") else "medium")
# Anyone can open the live site, so stop calling the paid API after this much in 24 hours.
LLM_DAILY_BUDGET_USD = float(os.getenv("LLM_DAILY_BUDGET_USD", "").strip() or 5)
