"""Genie on Gemini: the same server and loop as test_genie.py; only Gemini's HTTP replies are scripted."""
import asyncio
from datetime import datetime
import json

import httpx2
import pytest

from app import clock, config, rules
from app.agent import gemini
from tests.test_genie import Chat, base, kinds  # noqa: F401  (base is a fixture)


@pytest.fixture(autouse=True)
def noon():
    """Restaurants close at night; without this the order tests fail after 11 PM."""
    clock.set_now(datetime(2026, 12, 24, 12, 0, tzinfo=rules.IST))
    yield
    clock.set_now(None)


def say(t):
    return {"type": "model_output", "text": t}


def call(name, **args):
    return {"type": "function_call", "name": name, "arguments": args}


def sse(steps, status, n, broken=False):
    steps = [{"type": "thought", "signature": f"sig{n}"}] + steps
    out = [{"event_type": "interaction.created", "interaction": {}}]
    for i, s in enumerate(steps):
        if s["type"] == "function_call":
            start = {"type": "function_call", "id": f"call_{n}_{i}", "name": s["name"], "arguments": {}}
            deltas = [{"type": "arguments_delta", "arguments": json.dumps(s["arguments"])}]
        elif s["type"] == "thought":
            start, deltas = {"type": "thought"}, [{"type": "thought_signature", "signature": s["signature"]}]
        else:
            cut = len(s["text"]) // 2
            start = {"type": "model_output"}
            deltas = [{"type": "text", "text": t} for t in (s["text"][:cut], s["text"][cut:])]
        out.append({"event_type": "step.start", "index": i, "step": start})
        out += [{"event_type": "step.delta", "index": i, "delta": d} for d in deltas]
        out.append({"event_type": "step.stop", "index": i})
    if broken:
        out.append({"event_type": "error", "error": {"code": "service_unavailable", "message": "secret detail"}})
    else:
        out.append({"event_type": "interaction.completed", "interaction": {"status": status, "usage": {
            "total_input_tokens": 1000, "total_cached_tokens": 0, "total_output_tokens": 60,
            "total_thought_tokens": 40}}})
    return ": keep-alive\n\n" + "".join(f"event: {e['event_type']}\ndata: {json.dumps(e)}\n\n" for e in out) \
        + "event: done\ndata: [DONE]\n\n"


class Script:
    def __init__(self):
        self.steps, self.requests, self.down = [], [], {}

    async def __call__(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        down = self.down.get(body["model"])
        if down == "silent":
            await asyncio.sleep(30)
        if isinstance(down, tuple):
            return httpx2.Response(down[0], headers={"retry-after": str(down[2])} if down[2:] else {}, json={"error": {"code": down[1], "message": "secret detail"}})
        if down == "breaks":
            return self.stream([say("Half an ans")], None, broken=True)
        assert self.steps, "Genie called Gemini more often than scripted"
        step = self.steps.pop(0)
        status = None
        if isinstance(step, tuple):
            step, status = step
        if callable(step):
            step = step(self.result(body))
        return self.stream(step, status or (
            "requires_action" if any(s["type"] == "function_call" for s in step) else "completed"))

    def stream(self, steps, status, **kw):
        return httpx2.Response(200, headers={"content-type": "text/event-stream"},
                               text=sse(steps, status, len(self.requests), **kw))

    @staticmethod
    def result(body):
        """The newest tool result Gemini was sent."""
        found = [s for s in body["input"] if s["type"] == "function_result"]
        return json.loads(found[-1]["result"][0]["text"]) if found else None


@pytest.fixture
def ai(monkeypatch):
    script = Script()
    monkeypatch.setattr(config, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(config, "LLM_DAILY_BUDGET_USD", 1000.0)
    monkeypatch.setattr(config, "LLM_MODEL", "gemini-helium, gemini-3.5-flash-lite")
    monkeypatch.setattr(gemini, "RETRY_WAIT", 0.01)
    monkeypatch.setattr(gemini, "_resting", {})
    monkeypatch.setattr(gemini, "make_client",
                        lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(script), timeout=60))
    return script


def order_steps():
    return [[say("Looking."), call("search_restaurants")],
            lambda r: [call("add_to_cart", dish_id=r["results"][0]["matching_dishes"][0]["dish_id"])],
            [call("preview_order")], [say("Shall I place it?")]]


def place(r):
    return [call("place_order", confirmation_id=r["confirmation_id"])]


def test_order_needs_a_yes_and_history_goes_back_unchanged(base, ai):
    chat = Chat(base)
    ai.steps = order_steps()[:3] + [place, [say("Shall I place it?")]]  # tries to order without asking
    events = chat.say("surprise me, any dish")
    assert "".join(e["text"] for e in kinds(events, "text")) == "Looking.Shall I place it?"
    assert len(kinds(events, "text")) == 4  # streamed in pieces
    assert kinds(events, "tool_end")[-1]["code"] == "USER_APPROVAL_REQUIRED" and chat.get("/orders") == []
    # 4 calls at list price: 1000 in, 60 out + 40 thinking
    assert events[-1]["cost_usd"] == pytest.approx(5 * (1000 * 1.5 + 100 * 7.5) / 1e6)

    preview = kinds(events, "preview")[0]["preview"]["confirmation_id"]
    ai.steps = [[call("place_order", confirmation_id=preview)], [say("Ordered.")]]
    assert kinds(chat.say("yes"), "order")[0]["order"]["status"] == "PLACED"

    a, b = ai.requests[-2]["input"], ai.requests[-1]["input"]
    assert b[:len(a)] == a and {"type": "thought", "signature": "sig1"} in b
    failed = [s for s in b if s["type"] == "function_result" and s.get("is_error")]
    assert len(failed) == 1 and failed[0]["name"] == "place_order"
    saved = chat.get("/chat/latest")
    assert saved["provider"] == "gemini" and kinds(saved["events"], "order")
    assert "sig1" not in json.dumps(saved)


def test_address_name_and_email_are_never_sent(base, ai):
    chat = Chat(base)
    r = httpx2.put(f"{base}/api/profile", headers=chat.headers, json={
        "name": "Zed Private", "address": "42 Secret Lane", "city": "Bengaluru", "diet": "veg",
        "allergens": [], "budget": 1000})
    assert r.status_code == 200, r.text
    ai.steps = order_steps()
    events = chat.say("anything")
    assert kinds(events, "preview")[0]["preview"]["deliver_to"] == "42 Secret Lane"  # the user still sees it
    preview = kinds(events, "preview")[0]["preview"]["confirmation_id"]
    ai.steps = [[call("place_order", confirmation_id=preview)], [call("track_order")], [say("Ordered.")]]
    chat.say("yes")
    sent = json.dumps(ai.requests)
    assert "Secret Lane" not in sent and "Zed" not in sent and "@" not in sent
    assert all(r["store"] is False for r in ai.requests)


@pytest.mark.parametrize("down", [(503, "service_unavailable"), (429, "quota_exceeded"), "silent", "breaks"])
def test_next_model_answers_and_the_failed_one_rests(base, ai, down, monkeypatch):
    monkeypatch.setattr(gemini, "FIRST_EVENT_TIMEOUT", 0.3)
    chat, ai.down = Chat(base), {"gemini-helium": down}
    ai.steps = [[call("view_cart")], [say("Empty.")]]
    events = chat.say("cart?")
    assert events[-1]["type"] == "done"
    assert [r["model"] for r in ai.requests] == ["gemini-helium"] + ["gemini-3.5-flash-lite"] * 2
    assert len(kinds(events, "text_reset")) == (1 if down == "breaks" else 0)
    assert [e["text"] for e in kinds(chat.get("/chat/latest")["events"], "text")] == ["Empty."]


@pytest.mark.parametrize("down,code,tries", [
    ((503, "service_unavailable"), "LLM_BUSY", 4), ((401, "authentication"), "LLM_NOT_CONFIGURED", 1),
    ((400, "invalid_request"), "LLM_ERROR", 4),
])
def test_when_every_model_fails(base, ai, down, code, tries):
    chat = Chat(base)
    ai.down = dict.fromkeys(["gemini-helium", "gemini-3.5-flash-lite"], down)
    events = chat.say("hello")
    assert events[-1]["code"] == code and len(ai.requests) == tries
    assert "secret detail" not in json.dumps(events)
    ai.down, ai.steps = {}, [[say("Hi!")]]
    assert chat.say("hello again")[-1]["type"] == "done"


def test_a_model_out_of_daily_quota_is_left_alone(base, ai):
    chat = Chat(base)
    ai.down = {"gemini-helium": (429, "too_many_requests", 55080),
               "gemini-3.5-flash-lite": (503, "service_unavailable")}
    assert chat.say("hello")[-1]["code"] == "LLM_BUSY"
    assert [r["model"] for r in ai.requests] == ["gemini-helium"] + ["gemini-3.5-flash-lite"] * 2
    ai.down["gemini-3.5-flash-lite"] = (429, "too_many_requests", 55080)
    assert chat.say("hello")[-1]["code"] == "LLM_BUSY"
    sent = len(ai.requests)
    assert chat.say("hello")[-1]["code"] == "LLM_BUSY" and len(ai.requests) == sent  # nothing left to ask


def test_incomplete_reply_runs_no_tools(base, ai):
    ai.steps = [([call("cancel_order")], "incomplete")]
    events = Chat(base).say("hello")
    assert events[-1]["code"] == "LLM_STOPPED" and not kinds(events, "tool_start")


def test_provider_and_key(base, ai, monkeypatch):
    chat = Chat(base)
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "LLM_API_KEY", "claude-key")
    assert chat.post("hi").status_code == 503  # a Claude key does not unlock Gemini
