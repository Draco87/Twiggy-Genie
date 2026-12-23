"""Create tables and load the catalogue from data/*.json.

Idempotent: inserts only rows whose id is missing, so it is safe to run on every startup.
Run by hand with:  python -m app.seed
"""
import json

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import DATA_DIR
from app.db import Base, SessionLocal, engine
from app.models import Dish, Restaurant

RESTAURANT_FIELDS = (
    "id", "name", "city", "cuisine", "description", "lat", "lng",
    "rating", "open_hours", "is_open", "price_band",
)
DISH_FIELDS = (
    "id", "restaurant_id", "name", "veg_type", "jain_friendly", "spice_level",
    "allergens", "price", "prep_minutes", "rating",
)


def _load(name: str) -> list[dict]:
    with open(DATA_DIR / name, encoding="utf-8") as f:
        return json.load(f)


def seed(session: Session) -> dict[str, int]:
    """Insert missing restaurants and dishes. Returns how many of each were added."""
    restaurants = _load("restaurants.json")
    dishes = _load("dishes.json")

    have_r = set(session.scalars(select(Restaurant.id)))
    have_d = set(session.scalars(select(Dish.id)))

    new_r = [Restaurant(**{k: r[k] for k in RESTAURANT_FIELDS}) for r in restaurants if r["id"] not in have_r]
    session.add_all(new_r)
    session.flush()  # dishes reference restaurants

    new_d = [Dish(**{k: d[k] for k in DISH_FIELDS}) for d in dishes if d["id"] not in have_d]
    session.add_all(new_d)
    session.commit()
    return {"restaurants": len(new_r), "dishes": len(new_d)}


def counts(session: Session) -> dict[str, int]:
    return {
        "restaurants": session.scalar(select(func.count()).select_from(Restaurant)),
        "dishes": session.scalar(select(func.count()).select_from(Dish)),
    }


def init_db() -> dict[str, int]:
    Base.metadata.create_all(engine)
    if engine.dialect.name == "postgresql":  # create_all never alters a table that already exists
        with engine.begin() as c:
            c.execute(text("ALTER TABLE confirmations ADD COLUMN IF NOT EXISTS "
                           "high_value_asked_at TIMESTAMPTZ"))
    with SessionLocal() as session:
        return seed(session)


if __name__ == "__main__":
    added = init_db()
    with SessionLocal() as s:
        print(f"added {added}; now {counts(s)}")
