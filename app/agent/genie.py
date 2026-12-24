"""Genie's tool-calling loop. It reaches Twiggy only through our own /mcp, as any other client would."""
import json
import re
import time

from fastapi.concurrency import run_in_threadpool
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.agent import llm, store
from app.agent.approval import Gate
from app.agent.llm import Emit, TurnFailed

MAX_STEPS = 12  # model calls per user message
MAX_SEARCHES = 5  # per user message
SEARCH_LIMIT = {"code": "SEARCH_LIMIT", "reason": "That is enough searching for one message.",
                "next_step": "Do not search again. Tell the user what you found, or that nothing fits and why."}


_PRIVATE = re.compile(r"\s*<context>.*?(?:</context>|$)", re.DOTALL)


class Private:
    """Models sometimes repeat the app's <context> block in their answer. Keep it out of the stream."""
    TAG = "<context>"

    def __init__(self, emit: Emit):
        self.emit, self.seen, self.sent = emit, "", 0

    def __call__(self, event: dict) -> None:
        if event["type"] == "text":
            self.seen += event["text"]
            self._send(final=False)
            return
        if event["type"] == "text_reset":
            self.seen, self.sent = "", 0
        self.emit(event)

    def _send(self, final: bool) -> None:
        clean = _PRIVATE.sub("", self.seen)
        if not final:  # the end may be the start of the tag: hold it back until more text arrives
            keep = next((n for n in range(len(self.TAG) - 1, 0, -1) if clean.endswith(self.TAG[:n])), 0)
            clean = clean[:len(clean) - keep].rstrip()
        if len(clean) > self.sent:
            self.emit({"type": "text", "text": clean[self.sent:]})
            self.sent = len(clean)

    def finish(self) -> None:
        self._send(final=True)
        self.seen, self.sent = "", 0


def _without_context(content: list[dict]) -> list[dict]:
    """The same for what is saved: left in the history, it teaches the model to do it again."""
    return [{**b, "text": _PRIVATE.sub("", b["text"])} if b["type"] == "text" and "<context>" in b["text"] else b
            for b in content]


async def _call_tool(mcp: Client, gate: Gate, name: str, args: dict) -> tuple[dict | None, dict | None]:
    """Returns (result, None) or (None, error). The gate runs before anything reaches the server."""
    args = gate.clean(name, args)
    error = gate.check(name, args)
    if error:
        return None, error
    reply = await mcp.call_tool(name, args)
    if not reply.is_error:
        result, error = reply.structured_content, None
    else:
        text = reply.content[0].text if reply.content else "The tool failed."
        try:
            result, error = None, json.loads(text[text.index("{"):])
            error["code"], error["reason"]
        except (ValueError, KeyError, TypeError):
            result, error = None, {"code": "BAD_INPUT", "reason": text[:500],
                                   "next_step": "Check the tool's input schema and try again."}
    gate.record(name, result, error)
    return result, error


async def run_turn(user_id: str, token: str, conversation_id: str | None, text: str, mcp_url: str,
                   emit: Emit) -> None:
    """Answer one user message. Every step is saved before the next, so a crash loses nothing."""
    ai = llm.provider()
    visible = Private(emit)
    started = time.monotonic()
    cost, steps, calls, searches, models = 0.0, 0, 0, 0, []
    conversation_id, gate, messages = await run_in_threadpool(store.start_turn, user_id, conversation_id, text)
    emit({"type": "conversation", "id": conversation_id})

    async def save(new: list[dict], step_cost: float) -> None:
        await run_in_threadpool(store.append, conversation_id, len(messages), new, gate, step_cost)
        messages.extend(new)

    async with (
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60) as http,
        Client(streamable_http_client(mcp_url, http_client=http)) as mcp,
        ai.make_client() as client,
    ):
        tools = [{"name": t.name, "description": t.description, "input_schema": t.input_schema}
                 for t in (await mcp.list_tools()).tools]
        while True:
            steps += 1
            if steps > MAX_STEPS:
                raise TurnFailed("TOO_MANY_STEPS", "That took too many steps. Try a simpler request.")
            reply = await ai.ask(client, messages, tools, visible)
            visible.finish()
            cost += reply.cost_usd
            models.append(reply.model)
            if reply.stop == "cut_off":  # so run and keep none of it
                await save([{"role": "assistant", "content": [
                    {"type": "text", "text": "Sorry, I could not finish that reply."}]}], reply.cost_usd)
                raise TurnFailed("LLM_STOPPED", "Genie could not finish that reply. Try rephrasing.")
            assistant = {"role": "assistant", "content": _without_context(reply.content)}
            if reply.stop == "end":
                await save([assistant], reply.cost_usd)
                break

            results = []
            for block in [b for b in assistant["content"] if b["type"] == "tool_use"]:
                calls += 1  # in order, not in parallel: cart changes depend on each other
                emit({"type": "tool_start", "id": block["id"], "name": block["name"], "input": block["input"]})
                searches += block["name"] == "search_restaurants"
                if block["name"] == "search_restaurants" and searches > MAX_SEARCHES:
                    result, error = None, SEARCH_LIMIT
                else:
                    result, error = await _call_tool(mcp, gate, block["name"], block["input"])
                results.append({"type": "tool_result", "tool_use_id": block["id"],
                                "content": json.dumps(error or result, ensure_ascii=False),
                                **({"is_error": True} if error else {})})
                for event in store.tool_end_events(block["id"], block["name"], result, error):
                    emit(event)
            await save([assistant, {"role": "user", "content": results}], reply.cost_usd)

    emit({"type": "done", "model_calls": steps, "tool_calls": calls, "cost_usd": round(cost, 5),
          "seconds": round(time.monotonic() - started, 1), "models": models})
