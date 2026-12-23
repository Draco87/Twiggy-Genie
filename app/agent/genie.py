"""Genie's tool-calling loop. It reaches Twiggy only through our own /mcp, as any other client would."""
from collections.abc import Callable
import json
import logging
import time

import anthropic
from fastapi.concurrency import run_in_threadpool
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app.agent import llm, store
from app.agent.approval import Gate

log = logging.getLogger("genie")

MAX_STEPS = 12  # model calls per user message
Emit = Callable[[dict], None]


class TurnFailed(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.event = {"type": "error", "code": code, "message": message}


async def _call_tool(mcp: Client, gate: Gate, name: str, args: dict) -> tuple[dict | None, dict | None]:
    """Returns (result, None) or (None, error). The gate runs before anything reaches the server."""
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


async def _ask(client, messages: list[dict], tools: list[dict], emit: Emit):
    try:
        async with client.beta.messages.stream(**llm.request(messages, tools)) as stream:
            async for event in stream:
                if event.type == "text":
                    emit({"type": "text", "text": event.text})
            return await stream.get_final_message()
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
        log.error("LLM key rejected: %s", e.status_code)
        raise TurnFailed("LLM_NOT_CONFIGURED", "Genie's AI key was rejected. The rest of Twiggy still works.")
    except anthropic.RateLimitError:
        raise TurnFailed("LLM_BUSY", "Genie is getting too many requests. Try again in a minute.")
    except anthropic.APIStatusError as e:
        log.error("LLM error %s request %s: %s", e.status_code, e.request_id, e.message)
        raise TurnFailed("LLM_ERROR", "Genie could not reply. Nothing was ordered. Try again.")
    except anthropic.APIConnectionError:
        raise TurnFailed("LLM_UNREACHABLE", "Genie could not reach its AI service. Try again.")


async def run_turn(user_id: str, token: str, conversation_id: str | None, text: str, mcp_url: str,
                   emit: Emit) -> None:
    """Answer one user message. Every step is saved before the next, so a crash loses nothing."""
    started = time.monotonic()
    cost, steps, calls = 0.0, 0, 0
    conversation_id, gate, messages = await run_in_threadpool(store.start_turn, user_id, conversation_id, text)
    emit({"type": "conversation", "id": conversation_id})

    async def save(new: list[dict], step_cost: float) -> None:
        await run_in_threadpool(store.append, conversation_id, len(messages), new, gate, step_cost)
        messages.extend(new)

    async with (
        httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60) as http,
        Client(streamable_http_client(mcp_url, http_client=http)) as mcp,
        llm.make_client() as client,
    ):
        tools = [{"name": t.name, "description": t.description, "input_schema": t.input_schema}
                 for t in (await mcp.list_tools()).tools]
        while True:
            steps += 1
            if steps > MAX_STEPS:
                raise TurnFailed("TOO_MANY_STEPS", "That took too many steps. Try a simpler request.")
            reply = await _ask(client, messages, tools, emit)
            step_cost = llm.cost_usd(reply)
            cost += step_cost
            if reply.stop_reason not in ("end_turn", "tool_use"):
                # refusal, max_tokens, ...: the reply may be cut off, so run and keep none of it
                log.warning("stopped early: %s", reply.stop_reason)
                await save([{"role": "assistant", "content": [
                    {"type": "text", "text": "Sorry, I could not finish that reply."}]}], step_cost)
                raise TurnFailed("LLM_STOPPED", "Genie could not finish that reply. Try rephrasing.")
            assistant = {"role": "assistant", "content": llm.keep(reply)}
            if reply.stop_reason == "end_turn":
                await save([assistant], step_cost)
                break

            results = []
            for block in [b for b in assistant["content"] if b["type"] == "tool_use"]:
                calls += 1  # in order, not in parallel: cart changes depend on each other
                emit({"type": "tool_start", "id": block["id"], "name": block["name"], "input": block["input"]})
                result, error = await _call_tool(mcp, gate, block["name"], block["input"])
                results.append({"type": "tool_result", "tool_use_id": block["id"],
                                "content": json.dumps(error or result, ensure_ascii=False),
                                **({"is_error": True} if error else {})})
                for event in store.tool_end_events(block["id"], block["name"], result, error):
                    emit(event)
            await save([assistant, {"role": "user", "content": results}], step_cost)

    emit({"type": "done", "model_calls": steps, "tool_calls": calls, "cost_usd": round(cost, 5),
          "seconds": round(time.monotonic() - started, 1)})
