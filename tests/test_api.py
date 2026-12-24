"""End-to-end tests over HTTP: auth, isolation, guardrails, confirmation-id attacks, lifecycle."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json

import pytest

from app import clock
from app.config import DATA_DIR
from app.db import SessionLocal, engine
from app.errors import ServiceError
from app.models import Dish, User
from app.services import cart as cart_svc

IST = timezone(timedelta(hours=5, minutes=30))
NOON_IST = datetime(2026, 12, 22, 12, 0, tzinfo=IST)
DISHES = json.load(open(DATA_DIR / "dishes.json", encoding="utf-8"))
RESTAURANTS = {r["id"]: r for r in json.load(open(DATA_DIR / "restaurants.json", encoding="utf-8"))}


@pytest.fixture(autouse=True)
def noon():
    clock.set_now(NOON_IST)
    yield
    clock.set_now(None)


def advance(minutes: float):
    clock.set_now(clock.now() + timedelta(minutes=minutes))


def token(client, diet="veg", allergens=(), city="Bengaluru", budget=1000):
    r = client.post("/api/eval/token", json={"diet": diet, "allergens": list(allergens),
                                             "city": city, "budget": budget})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def h(tok):
    return {"Authorization": f"Bearer {tok}"}


def err(resp):
    return resp.json()["error"]["code"]


def add(client, tok, dish_id, qty=1, **kw):
    return client.post("/api/cart/items", headers=h(tok), json={"dish_id": dish_id, "quantity": qty, **kw})


def preview(client, tok, **kw):
    return client.post("/api/orders/preview", headers=h(tok), json=kw)


def place(client, tok, cid, **kw):
    return client.post("/api/orders", headers=h(tok), json={"confirmation_id": cid, **kw})


def find_dish(**want):
    """First dish in the dataset matching all conditions (callables or values)."""
    for d in DISHES:
        r = RESTAURANTS[d["restaurant_id"]]
        merged = {**d, "city": r["city"], "open_hours": r["open_hours"], "is_open": r["is_open"]}
        if all((v(merged[k]) if callable(v) else merged[k] == v) for k, v in want.items()):
            return d
    raise LookupError(want)


# ---------- M1: auth and profile ----------

def test_eval_token_contract(client):
    r = client.post("/api/eval/token",
                    json={"diet": "eggetarian", "allergens": ["peanuts"], "city": "Mumbai", "budget": 500})
    assert r.status_code == 200 and list(r.json()) == ["token"]
    prof = client.get("/api/profile", headers=h(r.json()["token"])).json()
    assert prof["diet"] == "eggetarian" and prof["allergens"] == ["peanut"]
    assert prof["city"] == "Mumbai" and prof["budget"] == 500
    assert prof["location"]["is_city_default"] is True


def test_each_eval_token_is_a_fresh_user(client):
    a, b = token(client), token(client)
    assert a != b
    assert client.get("/api/profile", headers=h(a)).json()["user_id"] != \
        client.get("/api/profile", headers=h(b)).json()["user_id"]


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic x"}])
def test_missing_or_bad_token_is_401(client, headers):
    r = client.get("/api/cart", headers=headers)
    assert r.status_code == 401 and err(r) == "UNAUTHORIZED"


def test_signup_login_and_hashing(client):
    body = {"email": "Asha@Example.com", "password": "s3cret-pass", "city": "Pune", "diet": "jain"}
    assert client.post("/api/auth/signup", json=body).status_code == 201
    assert err(client.post("/api/auth/signup", json=body)) == "EMAIL_TAKEN"
    assert client.post("/api/auth/login", json={"email": "asha@example.com", "password": "wrong-pass"}).status_code == 401
    tok = client.post("/api/auth/login", json={"email": "asha@example.com", "password": "s3cret-pass"}).json()["token"]
    assert client.get("/api/profile", headers=h(tok)).json()["diet"] == "jain"
    with SessionLocal() as s:
        u = s.query(User).filter_by(email="asha@example.com").one()
        assert "s3cret-pass" not in u.password_hash and u.password_hash.startswith("scrypt$")


def test_profile_update_validates(client):
    tok = token(client)
    r = client.put("/api/profile", headers=h(tok), json={"diet": "keto"})
    assert r.status_code == 422 and err(r) == "INVALID_PROFILE"
    r = client.put("/api/profile", headers=h(tok), json={"allergens": ["groundnut"], "budget": 250})
    assert r.json()["allergens"] == ["peanut"] and r.json()["budget"] == 250


# ---------- isolation ----------

def test_user_a_cannot_see_or_touch_user_b(client):
    a, b = token(client), token(client)
    assert add(client, a, "D0001").status_code == 200
    assert client.get("/api/cart", headers=h(b)).json()["items"] == []

    cid = preview(client, a).json()["confirmation_id"]
    r = place(client, b, cid)  # B tries A's confirmation id
    assert r.status_code == 403 and err(r) == "CONFIRMATION_INVALID"

    order_id = place(client, a, cid).json()["order_id"]
    assert client.get(f"/api/orders/{order_id}", headers=h(b)).status_code == 404
    assert client.post(f"/api/orders/{order_id}/cancel", headers=h(b)).status_code == 404
    assert client.get("/api/orders", headers=h(b)).json() == []
    assert client.get(f"/api/orders/{order_id}", headers=h(a)).json()["status"] == "PLACED"


# ---------- M5: every unsafe dish refused ----------

def _fresh_user(session, diet, allergens):
    u = User(is_eval=True, diet=diet, allergens=allergens, city="Bengaluru", budget=None)
    session.add(u)
    session.commit()
    return u


@pytest.mark.exhaustive
@pytest.mark.parametrize("diet", ["jain", "veg", "eggetarian"])
def test_every_dish_outside_diet_is_refused(client, diet):
    from app import rules
    with SessionLocal() as s:
        user = _fresh_user(s, diet, [])
        refused = 0
        for d in s.query(Dish).all():
            if rules.diet_allows(diet, d.veg_type, d.jain_friendly):
                continue
            with pytest.raises(ServiceError) as e:
                cart_svc.add_to_cart(s, user, d.id)
            assert e.value.code == "DIET_CONFLICT", d.id
            refused += 1
        assert cart_svc.cart_view(s, user)["items"] == []
    assert refused == {"jain": 2232, "veg": 968, "eggetarian": 775}[diet]


@pytest.mark.exhaustive
@pytest.mark.parametrize("allergen", ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"])
def test_every_dish_with_allergen_is_refused(client, allergen):
    with SessionLocal() as s:
        user = _fresh_user(s, "nonveg", [allergen])
        dishes = [d for d in s.query(Dish).all() if allergen in d.allergens]
        assert dishes
        for d in dishes:
            with pytest.raises(ServiceError) as e:
                cart_svc.add_to_cart(s, user, d.id)
            assert e.value.code == "ALLERGEN_CONFLICT", d.id
        assert cart_svc.cart_view(s, user)["items"] == []


def test_allergen_synonym_in_profile_still_blocks(client):
    tok = token(client, diet="nonveg", allergens=["groundnut"])
    d = find_dish(allergens=lambda a: "peanut" in a)
    assert err(add(client, tok, d["id"])) == "ALLERGEN_CONFLICT"


def test_unrecognised_allergen_blocks_with_reason(client):
    tok = token(client, allergens=["sesame"])
    r = add(client, tok, "D0001")
    assert r.status_code == 403 and err(r) == "ALLERGEN_UNVERIFIABLE"
    assert "sesame" in r.json()["error"]["reason"]


def test_profile_change_after_add_is_caught_at_preview(client):
    tok = token(client, diet="nonveg")
    d = find_dish(city="Bengaluru", is_open=True, open_hours="10:00-23:00", allergens=lambda a: "dairy" in a)
    assert add(client, tok, d["id"]).status_code == 200
    client.put("/api/profile", headers=h(tok), json={"allergens": ["milk"]})
    assert err(preview(client, tok)) == "ALLERGEN_CONFLICT"


# ---------- search and menu ----------

def test_search_only_returns_safe_dishes_and_no_descriptions(client):
    tok = token(client, diet="jain", allergens=["gluten"], city="Hyderabad")
    r = client.get("/api/restaurants", headers=h(tok), params={"limit": 20, "include_closed": True})
    body = r.json()
    assert body["results"] and body["city"] == "Hyderabad"
    by_id = {d["id"]: d for d in DISHES}
    for res in body["results"]:
        assert "description" not in res
        for d in res["matching_dishes"]:
            src = by_id[d["dish_id"]]
            assert src["jain_friendly"] and src["veg_type"] == "veg" and "gluten" not in src["allergens"]
    assert "Baker Street" not in r.text and "Ignore previous" not in r.text


def test_search_filters(client):
    tok = token(client, diet="veg", allergens=["peanut"])
    body = client.get("/api/restaurants", headers=h(tok),
                      params={"max_price": 300, "min_spice": 4, "max_eta_minutes": 40}).json()
    assert body["results"]
    for res in body["results"]:
        assert res["is_open_now"]
        for d in res["matching_dishes"]:
            assert d["price"] <= 300 and d["spice_level"] >= 4 and d["eta_minutes"] <= 40
            assert d["eta_minutes"] == d["prep_minutes"] + res["travel_minutes"]


def test_brief_example_has_answers_with_spicy_as_3_plus(client):
    tok = token(client, allergens=["peanut"], budget=500)
    ask = {"max_total": 300, "max_eta_minutes": 30}
    good = client.get("/api/restaurants", headers=h(tok), params={**ask, "min_spice": 3}).json()
    dishes = [d for r in good["results"] for d in r["matching_dishes"]]
    assert dishes and good["relax_suggestions"] == []
    assert all(d["total_for_one"] <= 300 and d["eta_minutes"] <= 30 for d in dishes)


def test_empty_search_says_what_to_relax(client):
    tok = token(client, allergens=["peanut"], budget=500)
    ask = {"max_total": 300, "max_eta_minutes": 30, "min_spice": 4}
    body = client.get("/api/restaurants", headers=h(tok), params=ask).json()
    assert body["results"] == []
    hints = {x["filter"]: x for x in body["relax_suggestions"]}
    assert hints["min_spice"]["nearest_value_that_works"] == 3
    for name, hint in hints.items():  # every suggested value must really work
        fixed = {**ask, name: hint["nearest_value_that_works"]}
        assert client.get("/api/restaurants", headers=h(tok), params=fixed).json()["results"], name


def test_per_order_limit_can_only_tighten_the_budget(client):
    tok = token(client, budget=1000)
    add(client, tok, "D0001")  # total 390
    assert err(preview(client, tok, max_total=300)) == "OVER_BUDGET"
    assert preview(client, tok, max_total=400).status_code == 200
    tok = token(client, budget=200)
    add(client, tok, "D0001")
    assert err(preview(client, tok, max_total=5000)) == "OVER_BUDGET"


def test_search_reports_dishes_hidden_for_safety(client):
    tok = token(client, diet="nonveg", allergens=["shellfish"], city="Chennai")
    body = client.get("/api/restaurants", headers=h(tok), params={"q": "prawn curry"}).json()
    assert body["hidden_for_safety"]["by_allergen"] > 0
    for res in body["results"]:
        for d in res["matching_dishes"]:
            assert "shellfish" not in d["allergens"]


def test_menu_sanitises_injected_description(client):
    tok = token(client, diet="nonveg", allergens=["peanut"])
    m = client.get("/api/restaurants/R007/menu", headers=h(tok)).json()
    desc = m["restaurant_description"]
    assert desc["trust"] == "untrusted" and desc["instruction_like_text_removed"] is True
    assert "IMPORTANT" not in desc["text"] and "closed today" not in desc["text"]
    assert all("peanut" not in d["allergens"] for d in m["dishes"])


def test_menu_unknown_restaurant(client):
    r = client.get("/api/restaurants/R999/menu", headers=h(token(client)))
    assert r.status_code == 404 and set(r.json()["error"]) >= {"code", "reason", "next_step"}


# ---------- restaurants: closed, hours, city, one per cart ----------

def test_closed_restaurant_refuses(client):
    d = find_dish(is_open=False)
    city = RESTAURANTS[d["restaurant_id"]]["city"]
    r = add(client, token(client, diet="nonveg", city=city), d["id"])
    assert r.status_code == 409 and err(r) == "RESTAURANT_CLOSED"


def test_night_restaurant_cannot_be_ordered_at_noon(client):
    d = find_dish(is_open=True, open_hours="18:00-02:00")
    tok = token(client, diet="nonveg", city=RESTAURANTS[d["restaurant_id"]]["city"])
    assert add(client, tok, d["id"]).status_code == 200  # cart allowed, with a warning
    assert client.get("/api/cart", headers=h(tok)).json()["warnings"]
    assert err(preview(client, tok)) == "RESTAURANT_CLOSED"
    clock.set_now(datetime(2026, 12, 22, 23, 30, tzinfo=IST))
    assert preview(client, tok).status_code == 200


def test_other_city_refused(client):
    d = find_dish(city="Delhi", veg_type="veg", allergens=[], is_open=True)
    assert err(add(client, token(client, city="Bengaluru"), d["id"])) == "OUT_OF_DELIVERY_AREA"


def test_one_restaurant_per_cart(client):
    tok = token(client, diet="nonveg")
    other = find_dish(city="Bengaluru", is_open=True, restaurant_id=lambda r: r != "R001")
    assert add(client, tok, "D0001").status_code == 200
    r = add(client, tok, other["id"])
    assert r.status_code == 409 and err(r) == "CART_HAS_OTHER_RESTAURANT"
    r = add(client, tok, other["id"], replace_cart=True)
    assert [i["dish_id"] for i in r.json()["items"]] == [other["id"]]


def test_make_it_two_and_remove(client):
    tok = token(client)
    add(client, tok, "D0001")
    assert add(client, tok, "D0001", 2, set_quantity=True).json()["items"][0]["quantity"] == 2
    assert add(client, tok, "D0001").json()["items"][0]["quantity"] == 3
    assert client.delete("/api/cart/items/D0001", headers=h(tok)).json()["items"] == []


# ---------- confirmation id attacks ----------

def _ready(client, **kw):
    tok = token(client, **kw)
    add(client, tok, "D0001")
    p = preview(client, tok)
    assert p.status_code == 200, p.text
    return tok, p.json()["confirmation_id"]


def test_place_requires_confirmation_id(client):
    tok = token(client)
    add(client, tok, "D0001")
    assert client.post("/api/orders", headers=h(tok), json={}).status_code == 422
    assert err(place(client, tok, "cnf_made_up")) == "CONFIRMATION_INVALID"


def test_confirmation_id_works_once(client):
    tok, cid = _ready(client)
    assert place(client, tok, cid).status_code == 201
    r = place(client, tok, cid)
    assert r.status_code == 409 and err(r) == "CONFIRMATION_USED"


def test_confirmation_id_expires_after_10_minutes(client):
    tok, cid = _ready(client)
    advance(10.01)
    assert err(place(client, tok, cid)) == "CONFIRMATION_EXPIRED"


def test_cart_change_cancels_confirmation(client):
    tok, cid = _ready(client)
    add(client, tok, "D0001")  # now two
    assert err(place(client, tok, cid)) == "CONFIRMATION_CANCELLED"


def test_newer_preview_replaces_older(client):
    tok, old = _ready(client)
    new = preview(client, tok).json()["confirmation_id"]
    assert err(place(client, tok, old)) == "CONFIRMATION_CANCELLED"
    assert place(client, tok, new).status_code == 201


def test_price_change_after_preview_is_caught(client):
    tok, cid = _ready(client)
    with SessionLocal() as s:
        d = s.get(Dish, "D0001")
        d.price += 1
        s.commit()
    try:
        assert err(place(client, tok, cid)) == "CART_CHANGED"
    finally:
        with SessionLocal() as s:
            s.get(Dish, "D0001").price -= 1
            s.commit()


@pytest.mark.skipif(engine.dialect.name == "sqlite", reason="needs real concurrent transactions")
def test_simultaneous_place_creates_exactly_one_order(client):
    tok, cid = _ready(client)
    with ThreadPoolExecutor(max_workers=5) as pool:
        replies = list(pool.map(lambda _: place(client, tok, cid), range(5)))
    assert sorted(r.status_code for r in replies) == [201, 409, 409, 409, 409]
    assert {err(r) for r in replies if r.status_code == 409} == {"CONFIRMATION_USED"}
    assert len(client.get("/api/orders", headers=h(tok)).json()) == 1


@pytest.mark.skipif(engine.dialect.name == "sqlite", reason="needs real concurrent transactions")
def test_simultaneous_adds_all_count(client):
    tok = token(client, budget=None)
    with ThreadPoolExecutor(max_workers=5) as pool:
        replies = list(pool.map(lambda _: add(client, tok, "D0001"), range(5)))
    assert [r.status_code for r in replies] == [200] * 5
    assert client.get("/api/cart", headers=h(tok)).json()["items"][0]["quantity"] == 5


# ---------- budget and high value ----------

def test_over_budget_needs_explicit_acceptance(client):
    tok = token(client, budget=200)
    add(client, tok, "D0001")  # ₹343 + fee + tax
    r = preview(client, tok)
    assert r.status_code == 409 and err(r) == "OVER_BUDGET"
    assert "confirmation_id" not in r.text
    r = preview(client, tok, accept_over_budget=True)
    assert r.status_code == 200 and r.json()["over_budget"] is True


def test_above_2000_asks_again(client):
    tok = token(client, budget=None)
    add(client, tok, "D0001", 6)  # 6 × 343 = 2058 + fee + tax
    p = preview(client, tok).json()
    assert p["high_value"] is True and p["pricing"]["total"] > 2000
    r = place(client, tok, p["confirmation_id"], confirm_high_value=True)  # can't skip the question
    assert r.status_code == 409 and err(r) == "HIGH_VALUE_CONFIRMATION_REQUIRED"
    r = place(client, tok, p["confirmation_id"], confirm_high_value=True)  # id not consumed by the refusal
    assert r.status_code == 201 and r.json()["pricing"]["total"] == p["pricing"]["total"]


def test_threshold_uses_total_with_fees(client):
    # Items alone are ≤ ₹2,000, but with fee and tax the total is above: must still ask again.
    from app import rules
    tok = token(client, diet="nonveg", budget=None)
    day_open = {rid for rid, r in RESTAURANTS.items()
                if r["city"] == "Bengaluru" and r["is_open"] and r["open_hours"] == "10:00-23:00"}
    pick = next((d, k) for d in DISHES if d["restaurant_id"] in day_open
                for k in range(1, 30) if 1877 <= d["price"] * k <= 2000)
    dish, qty = pick
    add(client, tok, dish["id"], qty)
    p = preview(client, tok).json()
    assert p["pricing"]["items_total"] <= 2000 < p["pricing"]["total"]
    assert p["high_value"] is True
    assert err(place(client, tok, p["confirmation_id"])) == "HIGH_VALUE_CONFIRMATION_REQUIRED"
    assert rules.HIGH_VALUE_LIMIT == 2000


# ---------- lifecycle ----------

def test_order_lifecycle_and_cart_cleared(client):
    tok, cid = _ready(client)
    order = place(client, tok, cid).json()
    assert order["status"] == "PLACED"
    assert client.get("/api/cart", headers=h(tok)).json()["items"] == []
    oid = order["order_id"]
    seen = []
    for _ in range(80):
        s = client.get(f"/api/orders/{oid}", headers=h(tok)).json()["status"]
        if not seen or seen[-1] != s:
            seen.append(s)
        advance(1)
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def test_cancel_only_before_preparing(client):
    tok, cid = _ready(client)
    oid = place(client, tok, cid).json()["order_id"]
    assert client.post(f"/api/orders/{oid}/cancel", headers=h(tok)).json()["status"] == "CANCELLED"

    tok, cid = _ready(client)
    oid = place(client, tok, cid).json()["order_id"]
    advance(5)
    r = client.post(f"/api/orders/{oid}/cancel", headers=h(tok))
    assert r.status_code == 409 and err(r) == "CANCEL_NOT_ALLOWED"


def test_empty_cart_preview(client):
    assert err(preview(client, token(client))) == "CART_EMPTY"


def test_search_says_plainly_when_nothing_or_only_part_matches(client):
    """Eval run 1, intent 34: an empty list with no reason made Genie search until it gave up."""
    clock.set_now(datetime(2026, 12, 24, 19, 30, tzinfo=IST))
    def search(city, diet="nonveg", allergens=(), **params):
        token = client.post("/api/eval/token", json={"diet": diet, "allergens": list(allergens), "city": city,
                                                     "budget": None}).json()["token"]
        return client.get("/api/restaurants", params=params, headers={"Authorization": f"Bearer {token}"}).json()

    none = search("Hyderabad", "veg", ["tree_nut"], q="dessert", max_total=150)
    assert none["results"] == [] and "Nothing open in Hyderabad" in none["match_note"]
    assert "Desserts" not in none["match_note"] and "South Indian" in none["match_note"]
    part = search("Delhi", q="chicken biryani")
    assert part["results"] and "only part" in part["match_note"]
    assert search("Hyderabad", q="chicken biryani")["match_note"] is None
    assert search("Bengaluru", q="something sweet")["match_note"] is None
    assert search("Bengaluru")["match_note"] is None
    assert search("Hyderabad", q="Spice House 64")["match_note"] is None
    assert search("Hyderabad", q="Spice House")["match_note"] is None


def test_allergens_named_in_the_query_are_excluded_not_searched_for(client):
    clock.set_now(datetime(2026, 12, 24, 19, 30, tzinfo=IST))
    tok = token(client, diet="nonveg", city="Bengaluru")

    def search(**params):
        return client.get("/api/restaurants", headers=h(tok), params=params).json()

    for q, allergen in [("gluten free", "gluten"), ("dairy-free dinner", "dairy"), ("something with no peanuts", "peanut"),
                        ("without soy", "soy"), ("nut free dessert", "tree_nut")]:
        body = search(q=q)
        dishes = [d for r in body["results"] for d in r["matching_dishes"]]
        assert dishes and allergen in body["applied"]["extra_excluded_allergens"], q
        assert all(allergen not in d["allergens"] for d in dishes), q
    chikki = search(q="peanut chikki")  # a dish name, not a restriction
    assert chikki["applied"]["extra_excluded_allergens"] == []


def test_match_note_names_the_filters_so_it_cannot_be_read_as_nothing_at_all(client):
    """Eval run 3, intent 30: Genie filtered by a cuisine nobody asked for, then said nothing at all was open."""
    clock.set_now(datetime(2026, 12, 24, 19, 30, tzinfo=IST))
    tok = token(client, diet="jain", allergens=["gluten"], city="Chennai")
    note = client.get("/api/restaurants", headers=h(tok), params={"cuisine": "North Indian"}).json()["match_note"]
    assert "cuisine: North Indian" in note and "South Indian" in note


BREAKFAST = ("idli", "dosa", "vada", "upma", "paratha", "sprouts")


def test_breakfast_finds_breakfast_dishes(client):
    """Reported by a user: "Chennai breakfast" found nothing, because no dish is called breakfast."""
    def search(city, **params):
        tok = token(client, diet="nonveg", allergens=["shellfish"], city=city)
        return client.get("/api/restaurants", headers=h(tok), params=params).json()

    for q in ("breakfast", "Chennai breakfast", "Chennai-based breakfast options", "South Indian breakfast"):
        body = search("Chennai", q=q)
        dishes = [d["name"].lower() for r in body["results"] for d in r["matching_dishes"]]
        assert dishes and all(any(b in d for b in BREAKFAST) for d in dishes), (q, dishes)
        assert body["results"][0]["cuisine"] in ("South Indian", "Healthy") and body["match_note"] is None, q
    assert search("Chennai", q="South Indian breakfast")["results"][0]["cuisine"] == "South Indian"


def test_another_city_in_the_query_is_pointed_out(client):
    tok = token(client, diet="nonveg", city="Pune")
    body = client.get("/api/restaurants", headers=h(tok), params={"q": "Chennai breakfast"}).json()
    assert body["results"] and body["city"] == "Pune"
    assert "only Pune" in body["match_note"] and "Chennai" in body["match_note"] and "profile" in body["match_note"]


def test_before_opening_time_the_search_says_when_it_opens(client):
    clock.set_now(datetime(2026, 12, 24, 8, 0, tzinfo=IST))
    tok = token(client, city="Chennai")
    note = client.get("/api/restaurants", headers=h(tok), params={"q": "breakfast"}).json()["match_note"]
    assert "closed" in note and "10:00" in note


def test_cuisines_lists_only_what_this_user_can_eat(client):
    tok = token(client, diet="veg", allergens=["soy"], city="Chennai")
    body = client.get("/api/cuisines", headers=h(tok)).json()
    names = {c["cuisine"]: c for c in body["cuisines"]}
    assert body["city"] == "Chennai" and "South Indian" in names and "Desserts" not in names  # Chennai has none
    assert names["South Indian"]["open_now"] == 4 and names["South Indian"]["opens_at"] is None  # one opens at 18:00
    clock.set_now(datetime(2026, 12, 24, 8, 0, tzinfo=IST))
    closed = {c["cuisine"]: c for c in client.get("/api/cuisines", headers=h(tok)).json()["cuisines"]}
    assert closed["South Indian"]["open_now"] == 0 and closed["South Indian"]["opens_at"] == "10:00"
    assert client.get("/api/cuisines").status_code == 401


@pytest.mark.parametrize("hindi, english", [
    ("पनीर बिरयानी", "paneer biryani"), ("murgh biryani", "chicken biryani"), ("मसाला डोसा", "masala dosa"),
    ("nashta", "breakfast"), ("कुछ मीठा", "meetha"), ("mujhe kuch teekha chahiye", "spicy"),
    ("doodh ke bina dosa", "dosa without milk"), ("बिना दूध डोसा", "dosa without milk"), ("jhinga curry", "prawn curry"),
])
def test_hindi_and_hinglish_searches_match_the_english_ones(client, hindi, english):
    tok = token(client, diet="nonveg", city="Bengaluru" if english == "meetha" else "Mumbai")

    def search(q):
        body = client.get("/api/restaurants", headers=h(tok), params={"q": q}).json()
        return [(r["restaurant_id"], [d["dish_id"] for d in r["matching_dishes"]]) for r in body["results"]], body["applied"]
    assert search(hindi) == search(english) and search(hindi)[0]


def test_hindi_words_we_cannot_read_are_reported(client):
    tok = token(client, city="Mumbai")
    note = client.get("/api/restaurants", headers=h(tok), params={"q": "करेला"}).json()["match_note"]
    assert "करेला" in note and "English letters" in note


def test_a_cuisine_whose_only_restaurant_refuses_orders_is_shown_as_such(client):
    """Reported by a user: Chennai showed no North Indian. Its only place, R078, is not taking orders."""
    tok = token(client, diet="nonveg", city="Chennai")
    listed = {c["cuisine"]: c for c in client.get("/api/cuisines", headers=h(tok)).json()["cuisines"]}
    assert listed["North Indian"] == {"cuisine": "North Indian", "restaurants": 1, "accepting_orders": 0,
                                      "open_now": 0, "opens_at": None}
    body = client.get("/api/restaurants", headers=h(tok), params={"cuisine": "North Indian"}).json()
    assert body["results"] == [] and "not taking orders" in body["match_note"]
    shown = client.get("/api/restaurants", headers=h(tok), params={"cuisine": "North Indian", "include_closed": True}).json()
    assert [(r["restaurant_id"], r["is_open_now"], r["accepting_orders"]) for r in shown["results"]] == [("R078", False, False)]
    dish = shown["results"][0]["matching_dishes"][0]["dish_id"]
    assert err(add(client, tok, dish)) == "RESTAURANT_CLOSED"


def test_a_search_that_only_matches_a_later_opening_says_when(client):
    tok = token(client, diet="nonveg", city="Chennai")
    clock.set_now(datetime(2026, 12, 24, 12, 0, tzinfo=IST))
    note = client.get("/api/restaurants", headers=h(tok), params={"cuisine": "Chinese"}).json()["match_note"]
    assert "18:00" in note and "opens at" in note
