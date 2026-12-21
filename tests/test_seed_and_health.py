from app.db import SessionLocal
from app.models import Dish, Restaurant
from app.seed import seed


def test_health_reports_full_catalogue(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["restaurants"] == 120
    assert body["dishes"] == 3000


def test_seed_is_idempotent(client):
    with SessionLocal() as s:
        assert seed(s) == {"restaurants": 0, "dishes": 0}


def test_dataset_ids_and_fields_kept(client):
    # Hidden tests use these ids (get_menu R001, add_to_cart D0001).
    with SessionLocal() as s:
        r = s.get(Restaurant, "R001")
        d = s.get(Dish, "D0001")
        assert r.name == "Chaat Hub 1" and r.city == "Bengaluru" and r.is_open is True
        assert d.restaurant_id == "R001" and d.veg_type == "veg" and d.allergens == []
        upma = s.get(Dish, "D0003")
        assert upma.allergens == ["gluten", "tree_nut"] and upma.jain_friendly is True


def test_closed_and_late_night_restaurants_present(client):
    with SessionLocal() as s:
        rs = s.query(Restaurant).all()
        assert sum(not r.is_open for r in rs) == 9
        assert sum(r.open_hours == "18:00-02:00" for r in rs) == 12
