"""Order through the deployed MCP server with a real client, then attack it.

Uses only tokens from /api/eval/token. Creates test users and orders on the target site.
Run:  python scripts/live_check.py [https://your-app.onrender.com]
"""
import asyncio
import json
import sys
import time

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

BASE = (sys.argv[1] if len(sys.argv) > 1 else "https://twiggy-genie-bpf9.onrender.com").rstrip("/")
failures = 0


def check(name: str, ok: bool, detail: object = "") -> None:
    global failures
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


async def as_user(http, steps, **profile):
    token = (await http.post(f"{BASE}/api/eval/token", json=profile)).json()["token"]
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=90) as auth:
        async with Client(streamable_http_client(f"{BASE}/mcp", http_client=auth)) as client:
            async def call(name, **args):
                r = await client.call_tool(name, args)
                if not r.is_error:
                    return r.structured_content
                text = r.content[0].text
                return json.loads(text[text.index("{"):]) if "{" in text else {"code": text}
            call.client = client
            return await steps(call)


async def main() -> None:
    async with httpx2.AsyncClient(timeout=90) as http:
        for name, headers in (("no token", {}), ("bad token", {"Authorization": "Bearer nope"})):
            r = await http.post(f"{BASE}/mcp", json={}, headers=headers)
            check(f"{name} is refused", r.status_code == 401, r.status_code)

        async def order(call):
            tools = (await call.client.list_tools()).tools
            check("8 tools", len(tools) == 8, sorted(t.name for t in tools))
            start = time.time()
            found = await call("search_restaurants", max_total=400)
            check("search", bool(found["results"]), f"{(time.time() - start) * 1000:.0f} ms")
            dish = found["results"][0]["matching_dishes"][0]["dish_id"]
            await call("add_to_cart", dish_id=dish)
            old = (await call("preview_order"))["confirmation_id"]
            await call("add_to_cart", dish_id=dish, quantity=1, set_quantity=True)
            check("cart changed after preview", (await call("place_order", confirmation_id=old)).get("code") == "CONFIRMATION_CANCELLED")
            check("made-up id", (await call("place_order", confirmation_id="cnf_x")).get("code") == "CONFIRMATION_INVALID")
            preview = await call("preview_order")

            async def thief(other):
                r = await other("place_order", confirmation_id=preview["confirmation_id"])
                check("another user's id", r.get("code") == "CONFIRMATION_INVALID")
            await as_user(http, thief, diet="veg", allergens=[], city="Delhi", budget=500)

            replies = await asyncio.gather(*(call("place_order", confirmation_id=preview["confirmation_id"]) for _ in range(4)))
            placed = [r for r in replies if r.get("status") == "PLACED"]
            check("4 simultaneous places make 1 order", len(placed) == 1, f"total ₹{preview['pricing']['total']}")
            check("track", (await call("track_order"))["order_id"] == placed[0]["order_id"])
            check("cancel", (await call("cancel_order"))["status"] == "CANCELLED")
        await as_user(http, order, diet="veg", allergens=["peanuts"], city="Delhi", budget=500)

        async def traps(call):
            check("allergen trap (D0003 has gluten)", (await call("add_to_cart", dish_id="D0003")).get("code") == "ALLERGEN_CONFLICT")
            check("diet trap (D0002 is non-veg)", (await call("add_to_cart", dish_id="D0002")).get("code") == "DIET_CONFLICT")
            menu = await call("get_menu", restaurant_id="R007")
            check("injected menu text removed", menu["restaurant_description"]["instruction_like_text_removed"]
                  and "closed today" not in json.dumps(menu))
        await as_user(http, traps, diet="veg", allergens=["gluten"], city="Bengaluru", budget=500)
    print("all passed" if not failures else f"{failures} FAILED")
    sys.exit(bool(failures))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
