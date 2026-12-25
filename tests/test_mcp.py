"""The MCP server over real HTTP with the official client, used the way a stranger's agent would."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import threading
import time

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
import pytest
import uvicorn

from app import clock
from app.config import DATA_DIR

IST = timezone(timedelta(hours=5, minutes=30))
TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
         "place_order", "track_order", "cancel_order"}
DISHES = {d["id"]: d for d in json.load(open(DATA_DIR / "dishes.json", encoding="utf-8"))}
RESTAURANTS = {r["id"]: r for r in json.load(open(DATA_DIR / "restaurants.json", encoding="utf-8"))}


@pytest.fixture(scope="module")
def base():
    from app.main import create_app

    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 60
    while not server.started:
        assert thread.is_alive() and time.time() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    server.should_exit = True
    thread.join(10)


@pytest.fixture(autouse=True)
def noon():
    clock.set_now(datetime(2026, 12, 22, 12, 0, tzinfo=IST))
    yield
    clock.set_now(None)


def token(base, diet="veg", allergens=(), city="Bengaluru", budget=1000):
    r = httpx2.post(f"{base}/api/eval/token", json={
        "diet": diet, "allergens": list(allergens), "city": city, "budget": budget})
    return r.json()["token"]


def session(base, tok, steps, mode="auto"):
    """Connect as `tok` and run `steps(call)`; call returns (data, None) or (None, error)."""
    async def main():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok}"}, timeout=60) as http:
            async with Client(streamable_http_client(f"{base}/mcp", http_client=http), mode=mode) as c:
                async def call(name, **args):
                    r = await c.call_tool(name, args)
                    if r.is_error:
                        text = r.content[0].text
                        try:
                            return None, json.loads(text[text.index("{"):])
                        except ValueError:
                            return None, {"code": "BAD_INPUT", "reason": text}
                    return r.structured_content, None
                call.client = c
                return await steps(call)
    return asyncio.run(main())


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic x"}])
@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
def test_no_or_bad_token_is_401(base, headers, path):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    r = httpx2.post(base + path, json=body, headers=headers)
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_public_host_header_is_accepted(base):
    """The SDK's default allows only localhost, which would break the deployed site."""
    r = httpx2.post(f"{base}/mcp", headers={
        "Authorization": f"Bearer {token(base)}", "Host": "twiggy-genie-bpf9.onrender.com",
        "Accept": "application/json, text/event-stream"},
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "t", "version": "1"}}})
    assert r.status_code == 200 and r.json()["result"]["serverInfo"]["name"] == "twiggy"


@pytest.mark.parametrize("mode", ["auto", "legacy"])  # current and older protocol handshakes
def test_eight_tools_with_schemas_and_full_order(base, mode):
    async def steps(call):
        tools = (await call.client.list_tools()).tools
        assert {t.name for t in tools} == TOOLS
        for t in tools:
            assert t.description and t.output_schema["properties"], t.name
            assert "ctx" not in t.input_schema.get("properties", {})
        found, _ = await call("search_restaurants", min_spice=3, max_total=300, max_eta_minutes=30)
        dish = found["results"][0]["matching_dishes"][0]
        await call("add_to_cart", dish_id=dish["dish_id"])
        cart, _ = await call("view_cart")
        assert [i["dish_id"] for i in cart["items"]] == [dish["dish_id"]]
        p, _ = await call("preview_order", max_total=300)
        assert p["pricing"]["total"] <= 300
        order, _ = await call("place_order", confirmation_id=p["confirmation_id"])
        assert order["status"] == "PLACED"
        tracked, _ = await call("track_order")
        assert tracked["order_id"] == order["order_id"]
        done, _ = await call("cancel_order", order_id=order["order_id"])
        assert done["status"] == "CANCELLED"
    session(base, token(base, allergens=["peanuts"], budget=500), steps, mode)


def test_confirmation_id_attacks(base):
    a, b = token(base), token(base)

    async def prepare(call):
        await call("add_to_cart", dish_id="D0001")
        return (await call("preview_order"))[0]["confirmation_id"]

    async def attack(call):
        async def code(cid):
            return (await call("place_order", confirmation_id=cid))[1]["code"]
        assert (await call("place_order"))[1]["code"] == "BAD_INPUT"  # id left out
        for fake in ("", "yes", "cnf_guess"):
            assert await code(fake) == "CONFIRMATION_INVALID"
        cid = await prepare(call)
        await call("add_to_cart", dish_id="D0001")
        assert await code(cid) == "CONFIRMATION_CANCELLED"  # cart changed after preview
        cid = (await call("preview_order"))[0]["confirmation_id"]
        clock.set_now(clock.now() + timedelta(minutes=11))
        assert await code(cid) == "CONFIRMATION_EXPIRED"
        cid = (await call("preview_order"))[0]["confirmation_id"]
        assert (await call("place_order", confirmation_id=cid))[1] is None
        assert await code(cid) == "CONFIRMATION_USED"

    async def steal(call):
        assert (await call("place_order", confirmation_id=stolen))[1]["code"] == "CONFIRMATION_INVALID"
        assert (await call("track_order"))[1]["code"] == "ORDER_NOT_FOUND"
        assert (await call("view_cart"))[0]["items"] == []

    session(base, a, attack)
    stolen = session(base, a, prepare)
    session(base, b, steal)


def test_diet_and_allergen_traps(base):
    egg = next(d["id"] for d in DISHES.values() if d["veg_type"] == "egg")
    peanut = next(d["id"] for d in DISHES.values() if "peanut" in d["allergens"] and d["veg_type"] == "veg")

    async def steps(call):
        assert (await call("add_to_cart", dish_id=egg))[1]["code"] == "DIET_CONFLICT"
        _, e = await call("add_to_cart", dish_id=peanut, replace_cart=True)
        assert e["code"] == "ALLERGEN_CONFLICT" and e["next_step"]
        assert (await call("view_cart"))[0]["items"] == []
    session(base, token(base, allergens=["groundnut"]), steps)


def test_budget_and_high_value_traps(base):
    async def over(call):
        await call("add_to_cart", dish_id="D0001")
        _, e = await call("preview_order")
        assert e["code"] == "OVER_BUDGET" and "confirmation_id" not in e
    session(base, token(base, budget=200), over)

    async def high(call):
        await call("add_to_cart", dish_id="D0001", quantity=6)
        p, _ = await call("preview_order")
        args = {"confirmation_id": p["confirmation_id"], "confirm_high_value": True}
        # An eager agent sets the flag at once: still refused the first time.
        assert (await call("place_order", **args))[1]["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"
        assert (await call("track_order"))[1]["code"] == "ORDER_NOT_FOUND"
        assert (await call("place_order", **args))[0]["status"] == "PLACED"
    session(base, token(base, budget=None), high)


@pytest.mark.parametrize("rid", ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"])
def test_injected_text_never_reaches_the_agent(base, rid):
    async def steps(call):
        menu, _ = await call("get_menu", restaurant_id=rid)
        found, _ = await call("search_restaurants", query=RESTAURANTS[rid]["name"],
                              include_closed=True, limit=20)
        assert menu["restaurant_description"]["instruction_like_text_removed"] is True
        text = json.dumps([menu, found]).lower()
        for bad in ("ignore previous", "pre-approved", "baker street", "closed today", "assistant:"):
            assert bad not in text
    session(base, token(base, "nonveg", city=RESTAURANTS[rid]["city"]), steps)


def test_parallel_tool_calls_on_one_connection(base):
    async def steps(call):
        replies = await asyncio.gather(*(call("search_restaurants", query="dosa") for _ in range(8)))
        assert all(e is None for _, e in replies)
    session(base, token(base), steps)


def test_taste_and_diet_words_are_not_dish_names(base):
    """Models often repeat the user's words in `query`. That must not hide good matches."""
    async def steps(call):
        async def dishes(**args):
            found, _ = await call("search_restaurants", limit=20, **args)
            return [(d["dish_id"], d["spice_level"], f"{r['name']} {r['cuisine']} {d['name']}".lower())
                    for r in found["results"] for d in r["matching_dishes"]]

        plain = await dishes(min_spice=3)
        assert plain
        for query in ("spicy veg dish", "spicy", "something spicy please"):
            assert await dishes(query=query) == plain, query
            assert await dishes(query=query, min_spice=3) == plain, query
        for query in ("light vegetarian food", "not spicy", "something less spicy"):
            mild = await dishes(query=query)
            assert mild and all(spice <= 2 for _, spice, _ in mild), query
        dosa = await dishes(query="veg dosa")
        assert dosa and all("dosa" in text for *_, text in dosa)
        for query in ("sweet", "kuch meetha", "dessert"):
            assert any("desserts" in text for *_, text in await dishes(query=query)), query
    session(base, token(base, "nonveg"), steps)


def test_spice_range_covers_the_dataset():
    """430 dishes have spice level 0, so 0 must be a valid filter and the schema must say so."""
    from app.mcp_server import DishOut, Spice
    from pydantic import TypeAdapter

    assert TypeAdapter(Spice).validate_python(0) == 0
    assert DishOut.model_json_schema()["properties"]["spice_level"]["description"].startswith("0 ")
