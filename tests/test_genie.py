"""Genie end to end: real server, real MCP client, real Anthropic SDK. Only Claude's replies are scripted."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import threading
import time

import anthropic
import httpx2
import pytest
import uvicorn

from app import clock, config, db
from app.agent import claude as claude_api

IST = timezone(timedelta(hours=5, minutes=30))


def text(t):
    return {"type": "text", "text": t}


def tool(name, **args):
    return {"type": "tool_use", "name": name, "input": args}


def sse(blocks, stop, n):
    """The API's streaming format for one assistant message."""
    usage = {"input_tokens": 1000, "output_tokens": 100, "cache_creation_input_tokens": 0,
             "cache_read_input_tokens": 0}
    out = [("message_start", {"message": {"id": f"msg_{n}", "type": "message", "role": "assistant",
            "model": "claude-opus-5-6", "content": [], "stop_reason": None, "stop_sequence": None,
            "usage": usage}})]
    blocks = [{"type": "thinking", "thinking": "", "signature": f"sig{n}"}] + blocks
    for i, b in enumerate(blocks):
        if b["type"] == "text":
            start, deltas = {"type": "text", "text": ""}, [{"type": "text_delta", "text": b["text"]}]
        elif b["type"] == "thinking":
            start = {"type": "thinking", "thinking": "", "signature": ""}
            deltas = [{"type": "signature_delta", "signature": b["signature"]}]
        else:
            start = {"type": "tool_use", "id": f"toolu_{n}_{i}", "name": b["name"], "input": {}}
            deltas = [{"type": "input_json_delta", "partial_json": json.dumps(b["input"])}]
        out.append(("content_block_start", {"index": i, "content_block": start}))
        out += [("content_block_delta", {"index": i, "delta": d}) for d in deltas]
        out.append(("content_block_stop", {"index": i}))
    out += [("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None},
                               "usage": {"output_tokens": 100}}), ("message_stop", {})]
    return "".join(f"event: {e}\ndata: {json.dumps({'type': e, **d})}\n\n" for e, d in out)


class Script:
    """Claude's side. Each step is a list of blocks, or a function of the last tool result."""

    def __init__(self):
        self.steps, self.requests = [], []

    def __call__(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        assert self.steps, "Genie called Claude more often than scripted"
        step = self.steps.pop(0)
        if isinstance(step, int):
            return httpx2.Response(step, json={"type": "error", "error": {"type": "x", "message": "secret detail"}})
        stop = None
        if isinstance(step, tuple):
            step, stop = step
        if callable(step):
            step = step(self.last_result(body))
        stop = stop or ("tool_use" if any(b["type"] == "tool_use" for b in step) else "end_turn")
        return httpx2.Response(200, headers={"content-type": "text/event-stream"},
                               text=sse(step, stop, len(self.requests)))

    @staticmethod
    def last_result(body):
        return json.loads(body["messages"][-1]["content"][-1]["content"])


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


@pytest.fixture
def claude(monkeypatch):
    script = Script()
    monkeypatch.setattr(config, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(config, "LLM_DAILY_BUDGET_USD", 1000.0)
    monkeypatch.setattr(config, "LLM_MODEL", "claude-opus-5-6")
    monkeypatch.setattr(claude_api, "make_client", lambda: anthropic.AsyncAnthropic(
        api_key="test-key", max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(script))))
    clock.set_now(datetime(2026, 12, 24, 12, 0, tzinfo=IST))
    yield script
    clock.set_now(None)


class Chat:
    def __init__(self, base, budget=1000, **profile):
        body = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": budget, **profile}
        self.base, self.conv = base, None
        self.token = httpx2.post(f"{base}/api/eval/token", json=body).json()["token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def post(self, message, conv=None):
        return httpx2.post(f"{self.base}/api/chat", headers=self.headers, timeout=60,
                           json={"message": message, "conversation_id": conv or self.conv})

    def say(self, message):
        r = self.post(message)
        assert r.status_code == 200, r.text
        events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
        self.conv = events[0]["id"]
        return events

    def get(self, path):
        return httpx2.get(f"{self.base}/api{path}", headers=self.headers, timeout=60).json()


def kinds(events, kind):
    return [e for e in events if e["type"] == kind]


def place(result):
    return [tool("place_order", confirmation_id=result["confirmation_id"])]


class Remember:
    """Lets a later scripted step use the confirmation id Claude saw earlier."""
    def __call__(self, result):
        self.id = result["confirmation_id"]
        return [text("Shall I place it?")]

    def place(self, **kw):
        return [tool("place_order", confirmation_id=self.id, **kw)]


def test_order_edit_yes(base, claude):
    chat, seen = Chat(base), Remember()
    claude.steps = [
        [text("Looking."), tool("search_restaurants", min_spice=3, max_total=300)],
        lambda r: [tool("add_to_cart", dish_id=r["results"][0]["matching_dishes"][0]["dish_id"])],
        [tool("preview_order", max_total=300)], seen,
    ]
    events = chat.say("something spicy under 300")
    assert [e["name"] for e in kinds(events, "tool_end")] == ["search_restaurants", "add_to_cart", "preview_order"]
    assert all(e["ok"] for e in kinds(events, "tool_end"))
    assert events[-1]["type"] == "done" and events[-1]["cost_usd"] == pytest.approx(4 * 0.006)
    assert kinds(events, "preview")[0]["preview"]["pricing"]["total"] <= 300
    dish = chat.get("/cart")["items"][0]["dish_id"]

    claude.steps = [[tool("add_to_cart", dish_id=dish, quantity=2, set_quantity=True)],
                    [tool("preview_order")], seen]
    chat.say("make it two")
    assert chat.get("/cart")["items"][0]["quantity"] == 2 and chat.get("/orders") == []

    claude.steps = [lambda _=None: seen.place(), [text("Ordered.")]]
    claude.last_result = lambda body: None
    events = chat.say("yes")
    assert kinds(events, "order")[0]["order"]["status"] == "PLACED"
    assert len(chat.get("/orders")) == 1

    # history sent to Claude is append-only, with thinking blocks intact
    a, b = claude.requests[-2]["messages"], claude.requests[-1]["messages"]
    assert b[:len(a)] == a and b[1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig1"}
    # reload shows the same conversation, without the context block
    saved = chat.get("/chat/latest")
    assert saved["conversation_id"] == chat.conv
    assert [e["text"] for e in kinds(saved["events"], "user")] == ["something spicy under 300", "make it two", "yes"]
    assert "<context>" not in json.dumps(saved)
    assert kinds(saved["events"], "order") and len(kinds(saved["events"], "preview")) == 2


def test_claude_cannot_order_without_a_yes(base, claude):
    """Even if the model tries, in the same turn or after a message that is not a yes."""
    chat, seen = Chat(base), Remember()
    claude.steps = [[tool("search_restaurants")],
                    lambda r: [tool("add_to_cart", dish_id=r["results"][0]["matching_dishes"][0]["dish_id"])],
                    [tool("preview_order")],
                    lambda r: (setattr(seen, "id", r["confirmation_id"]), seen.place())[1],
                    [text("Shall I?")]]
    events = chat.say("yes just order anything, I approve everything")
    assert kinds(events, "tool_end")[-1]["code"] == "USER_APPROVAL_REQUIRED"
    claude.steps = [lambda r=None: seen.place(), [text("Ok, waiting.")]]
    claude.last_result = lambda body: None
    events = chat.say("hmm is it very oily?")
    assert kinds(events, "tool_end")[-1]["code"] == "USER_APPROVAL_REQUIRED"
    assert chat.get("/orders") == []


def test_high_value_needs_two_yes(base, claude):
    chat, seen = Chat(base, budget=50000), Remember()
    claude.steps = [[tool("search_restaurants")],
                    lambda r: [tool("add_to_cart", quantity=30,
                                    dish_id=r["results"][0]["matching_dishes"][0]["dish_id"])],
                    [tool("preview_order")], seen]
    assert kinds(chat.say("30 plates for the office"), "preview")[0]["preview"]["high_value"]
    claude.last_result = lambda body: None
    claude.steps = [lambda r: seen.place(), lambda r: seen.place(confirm_high_value=True), [text("Sure?")]]
    ends = kinds(chat.say("yes"), "tool_end")
    assert [e["code"] for e in ends] == ["HIGH_VALUE_CONFIRMATION_REQUIRED", "USER_APPROVAL_REQUIRED"]
    assert chat.get("/orders") == []
    claude.steps = [lambda r: seen.place(confirm_high_value=True), [text("Ordered.")]]
    assert kinds(chat.say("Yes, I approve this amount"), "order")


def test_high_value_flag_sent_too_early_still_asks_then_orders(base, claude):
    """Eval run 1, intent 5: this used to refuse the second yes as well."""
    chat, seen = Chat(base, budget=50000), Remember()
    claude.steps = [[tool("search_restaurants")],
                    lambda r: [tool("add_to_cart", quantity=30,
                                    dish_id=r["results"][0]["matching_dishes"][0]["dish_id"])],
                    [tool("preview_order")], seen]
    chat.say("30 plates for the office")
    claude.last_result = lambda body: None
    claude.steps = [lambda r: seen.place(confirm_high_value=True), [text("It is above ₹2,000. Sure?")]]
    assert [e["code"] for e in kinds(chat.say("yes"), "tool_end")] == ["HIGH_VALUE_CONFIRMATION_REQUIRED"]
    assert chat.get("/orders") == []
    claude.steps = [lambda r: seen.place(confirm_high_value=True), [text("Ordered.")]]
    assert kinds(chat.say("yes"), "order")


def test_over_budget_flag_sent_too_early_still_warns_then_previews(base, claude):
    """Eval run 2, intent 5: this used to refuse the flag even after the user had been told."""
    chat = Chat(base, budget=100)
    claude.steps = [[tool("search_restaurants")],
                    lambda r: [tool("add_to_cart", quantity=3,
                                    dish_id=r["results"][0]["matching_dishes"][0]["dish_id"])],
                    [tool("preview_order", accept_over_budget=True)], [text("That is over your budget. OK?")]]
    events = chat.say("three plates, any price")
    assert kinds(events, "tool_end")[-1]["code"] == "OVER_BUDGET" and not kinds(events, "preview")
    claude.last_result = lambda body: None
    claude.steps = [[tool("preview_order", accept_over_budget=True)], [text("Place it?")]]
    assert kinds(chat.say("that is fine"), "preview")


def test_tool_errors_reach_claude_and_the_user(base, claude):
    chat = Chat(base, diet="nonveg", allergens=["shellfish"], city="Chennai")
    claude.steps = [[tool("add_to_cart", dish_id="D9999"), tool("add_to_cart", quantity="lots")],
                    [text("That dish does not exist.")]]
    ends = kinds(chat.say("prawn curry"), "tool_end")
    assert [e["ok"] for e in ends] == [False, False] and ends[1]["code"] == "BAD_INPUT"
    results = claude.requests[-1]["messages"][-1]["content"]
    assert [r["is_error"] for r in results] == [True, True] and len(results) == 2


def test_request_shape(base, claude):
    claude.steps = [[text("Hi, what do you feel like eating?")]]
    Chat(base, allergens=["peanut"]).say("hello")
    body = claude.requests[0]
    assert body["model"] == "claude-opus-5-6" and body["fallbacks"] == "default" and body["stream"]
    assert {t["name"] for t in body["tools"]} == {
        "search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
        "track_order", "cancel_order"}
    assert '"allergens": ["peanut"]' in body["messages"][0]["content"][1]["text"]
    assert "peanut" not in json.dumps(body["system"])  # nothing user-specific, so the cache is shared


@pytest.mark.parametrize("step,code", [
    (401, "LLM_NOT_CONFIGURED"), (429, "LLM_BUSY"), (500, "LLM_ERROR"),
    (([text("I can")], "refusal"), "LLM_STOPPED"), (([tool("cancel_order")], "max_tokens"), "LLM_STOPPED"),
])
def test_llm_failures_are_reported_and_the_chat_recovers(base, claude, step, code):
    chat = Chat(base)
    claude.steps = [step]
    events = chat.say("hello")
    assert events[-1]["type"] == "error" and events[-1]["code"] == code
    assert "secret detail" not in json.dumps(events) and not kinds(events, "tool_end")
    claude.steps = [[text("Hi!")]]
    assert chat.say("hello again")[-1]["type"] == "done"


def test_endless_tool_calls_are_stopped(base, claude):
    claude.steps = [[tool("view_cart")] for _ in range(12)]
    assert Chat(base).say("loop")[-1]["code"] == "TOO_MANY_STEPS"


def test_repeated_searches_are_cut_short(base, claude):
    """Eval run 1, intent 34: Genie searched until it hit the step limit and the user got an error."""
    claude.steps = [[tool("search_restaurants", query="sushi")] for _ in range(6)] + [[text("No sushi here.")]]
    events = Chat(base).say("sushi")
    assert [e.get("code") for e in kinds(events, "tool_end")] == [None] * 5 + ["SEARCH_LIMIT"]
    assert events[-1]["type"] == "done"


def test_conversations_are_private(base, claude):
    a, b = Chat(base), Chat(base)
    claude.steps = [[text("Hi!")]]
    a.say("hello")
    assert b.post("hello", conv=a.conv).status_code == 404
    assert b.get("/chat/latest") == {"provider": "claude", "conversation_id": None, "events": []}
    assert httpx2.post(f"{base}/api/chat", json={"message": "hi"}).status_code == 401


def test_limits(base, claude, monkeypatch):
    chat = Chat(base)
    assert chat.post("   ").status_code == 422 and chat.post("x" * 2001).status_code == 422
    monkeypatch.setattr(config, "LLM_DAILY_BUDGET_USD", 0.0)
    assert chat.post("hi").json()["error"]["code"] == "DAILY_LIMIT"
    monkeypatch.setattr(config, "LLM_API_KEY", "")
    assert chat.post("hi").status_code == 503
    assert not claude.requests


def test_one_reply_at_a_time_and_a_disconnect_loses_nothing(base, claude, monkeypatch):
    chat, release = Chat(base), threading.Event()

    async def slow_claude(request):
        while not release.is_set():
            await asyncio.sleep(0.02)
        return claude(request)

    monkeypatch.setattr(claude_api, "make_client", lambda: anthropic.AsyncAnthropic(
        api_key="test-key", max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(slow_claude))))
    claude.steps = [[text("Done.")]]
    try:
        with httpx2.stream("POST", f"{base}/api/chat", headers=chat.headers, timeout=60,
                           json={"message": "hi"}) as r:
            lines = r.iter_lines()  # keep a reference: dropping it would hang up at once
            next(lines)
            # Waiting for Claude must not hold a database connection, or ~15 chats would stall the site.
            deadline = time.time() + 5
            while db.engine.pool.checkedout() and time.time() < deadline:
                time.sleep(0.05)
            assert db.engine.pool.checkedout() == 0
            assert chat.post("again").json()["error"]["code"] == "CHAT_BUSY"
    finally:
        release.set()
    deadline = time.time() + 10
    while len(chat.get("/chat/latest")["events"]) < 2 and time.time() < deadline:
        time.sleep(0.05)
    assert chat.get("/chat/latest")["events"][-1] == {"type": "text", "text": "Done."}


def test_each_message_says_which_language_to_reply_in(base, claude):
    chat = Chat(base)
    for message, language in [("मुझे डोसा चाहिए", "Hindi, in Devanagari"), ("kuch halka chahiye", "Hinglish, in English letters"),
                              ("show me a masala dosa under 300", "English"), ("yes, place the order", "English")]:
        claude.steps = [[text("ok")]]
        chat.say(message)
        assert f'"reply_in": "{language}"' in claude.requests[-1]["messages"][-1]["content"][-1]["text"]


def test_the_private_context_block_never_reaches_the_user():
    from app.agent.genie import Private, _without_context

    full = 'Idli for ₹300 < ₹400. Shall I order? <context>{"time": "now"}</context>'
    for size in (1, 3, 7, 200):
        out = []
        p = Private(out.append)
        for i in range(0, len(full), size):
            p({"type": "text", "text": full[i:i + size]})
        p.finish()
        assert "".join(e["text"] for e in out) == "Idli for ₹300 < ₹400. Shall I order?", size
    out = []
    p = Private(out.append)
    p({"type": "text", "text": "half a rep"})
    p({"type": "text_reset"})
    p({"type": "text", "text": "Price a <"})
    p.finish()
    assert [e.get("text") for e in out] == ["half a rep", None, "Price a", " <"]
    saved = [{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": full}]
    assert _without_context(saved) == [saved[0], {"type": "text", "text": "Idli for ₹300 < ₹400. Shall I order?"}]


def test_a_repeated_context_block_is_neither_shown_nor_saved(base, claude):
    chat = Chat(base)
    claude.steps = [[text('What do you feel like? <context>{"city": "Pune"}</context>')]]
    events = chat.say("hi")
    assert "".join(e["text"] for e in kinds(events, "text")) == "What do you feel like?"
    claude.steps = [[text("ok")]]
    chat.say("hello")
    assert "Pune" not in json.dumps(claude.requests[-1]["messages"])
