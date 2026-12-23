"""One call to Gemini's Interactions API, falling back through the models in LLM_MODEL.

Free models are often overloaded or out of quota, so a model that fails is skipped for a while and
the next one answers. If a model fails halfway, `text_reset` tells the app to drop the partial text.
Nothing is stored at Google (`store: false`); the whole conversation is sent each time.
"""
import asyncio
import json
import logging
import time

import httpx2

from app import config
from app.agent.llm import Emit, Reply, TurnFailed
from app.agent.prompt import SYSTEM

log = logging.getLogger("genie")

URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
FIRST_EVENT_TIMEOUT = 10  # seconds; an overloaded model can sit silent for a minute
REPLY_TIMEOUT = 45
MAX_OUTPUT_TOKENS = 8000  # thinking counts towards this
REST_SECONDS = 60  # after a failure, unless Google says how long (for a daily limit: many hours)
RETRY_WAIT = 4
# Free-tier content may be used by Google, so the delivery address stays with us.
PRIVATE_FIELDS = {"deliver_to"}

# USD per million tokens on the paid tier: input, output, cached input. The free tier costs nothing,
# but counting list prices keeps evals comparable and the daily limit working if billing is turned on.
PRICES = {
    "gemini-helium": (1.50, 7.50, 0.075),
    "gemini-4-hydrogen": (1.50, 7.50, 0.075),
    "gemini-3.8-flash": (1.50, 7.50, 0.15),
    "gemini-3.6-flash": (1.50, 7.50, 0.15),
    "gemini-3-flash-preview": (0.50, 3.00, 0.05),
    "gemini-3.5-flash-lite": (0.30, 2.50, 0.03),
    "gemini-3.1-flash-lite": (0.25, 1.50, 0.025),
}
UNKNOWN_PRICE = (4.0, 20.0, 0.20)

_resting: dict[str, float] = {}  # model -> when to try it again


def make_client() -> httpx2.AsyncClient:
    return httpx2.AsyncClient(headers={"x-goog-api-key": config.GEMINI_API_KEY}, timeout=REPLY_TIMEOUT)


def _public(result: str) -> str:
    data = json.loads(result)
    return json.dumps({k: v for k, v in data.items() if k not in PRIVATE_FIELDS}, ensure_ascii=False)


def to_steps(messages: list[dict]) -> list[dict]:
    """Our saved blocks as Gemini steps."""
    steps, names = [], {}
    for m in messages:
        if m["role"] == "user" and m["content"][0]["type"] == "text":
            steps.append({"type": "user_input", "content": m["content"]})
            continue
        for b in m["content"]:
            if b["type"] == "gemini_thought":
                steps.append(b["step"])
            elif b["type"] == "text":
                steps.append({"type": "model_output", "content": [{"type": "text", "text": b["text"]}]})
            elif b["type"] == "tool_use":
                names[b["id"]] = b["name"]
                steps.append({"type": "function_call", "id": b["id"], "name": b["name"],
                              "arguments": b["input"]})
            elif b["type"] == "tool_result":
                steps.append({"type": "function_result", "call_id": b["tool_use_id"],
                              "name": names[b["tool_use_id"]],
                              "result": [{"type": "text", "text": _public(b["content"])}],
                              **({"is_error": True} if b.get("is_error") else {})})
    return steps


def to_blocks(steps: list[dict]) -> list[dict]:
    """Gemini's reply as the blocks we save."""
    blocks = []
    for s in steps:
        if s["type"] == "thought":
            blocks.append({"type": "gemini_thought", "step": s})
        elif s["type"] == "model_output":
            text = "".join(c.get("text", "") for c in s.get("content", []))
            if text:
                blocks.append({"type": "text", "text": text})
        elif s["type"] == "function_call":
            blocks.append({"type": "tool_use", "id": s["id"], "name": s["name"],
                           "input": s.get("arguments") or {}})
    return blocks


def cost_usd(model: str, usage: dict) -> float:
    price_in, price_out, price_cached = PRICES.get(model, UNKNOWN_PRICE)
    cached = usage.get("total_cached_tokens", 0)
    out = usage.get("total_output_tokens", 0) + usage.get("total_thought_tokens", 0)
    return ((usage.get("total_input_tokens", 0) - cached) * price_in + cached * price_cached
            + out * price_out) / 1_000_000


def request(model: str, messages: list[dict], tools: list[dict]) -> dict:
    level = config.LLM_EFFORT if config.LLM_EFFORT in ("low", "medium") else "high"
    return {
        "model": model,
        "store": False,
        "stream": True,
        "system_instruction": SYSTEM,
        "input": to_steps(messages),
        "tools": [{"type": "function", "name": t["name"], "description": t["description"],
                   "parameters": t["input_schema"]} for t in tools],
        "generation_config": {"thinking_level": level, "max_output_tokens": MAX_OUTPUT_TOKENS},
    }


async def _read(response: httpx2.Response, emit: Emit, deadline: asyncio.Timeout) -> tuple[list[dict], dict] | str:
    """Follow one reply. Returns (steps, final interaction), or an error code."""
    steps: dict[int, dict] = {}
    arguments: dict[int, str] = {}
    async for line in response.aiter_lines():
        if not line.startswith("data: {"):
            continue  # ": keep-alive" and "data: [DONE]"
        event = json.loads(line[6:])
        kind = event.get("event_type")
        deadline.reschedule(asyncio.get_running_loop().time() + REPLY_TIMEOUT)
        if kind == "error":
            return event["error"].get("code") or "stream_error"
        if kind == "step.start":
            steps[event["index"]] = dict(event["step"])
        elif kind == "step.delta":
            step, delta = steps[event["index"]], event["delta"]
            if delta["type"] == "text":
                step.setdefault("content", []).append({"type": "text", "text": delta["text"]})
                if step["type"] == "model_output" and delta["text"]:
                    emit({"type": "text", "text": delta["text"]})
            elif delta["type"] == "thought_signature":
                step["signature"] = delta["signature"]
            elif delta["type"] == "arguments_delta":
                arguments[event["index"]] = arguments.get(event["index"], "") + delta["arguments"]
        elif kind == "interaction.completed":
            for i, text in arguments.items():
                steps[i]["arguments"] = json.loads(text or "{}")
            return [steps[i] for i in sorted(steps)], event["interaction"]
    return "stream_ended_early"


async def _try(client: httpx2.AsyncClient, model: str, messages: list[dict], tools: list[dict],
               emit: Emit) -> Reply | str:
    """A reply, or the error code that means "try another model"."""
    try:
        async with asyncio.timeout(FIRST_EVENT_TIMEOUT) as deadline:
            async with client.stream("POST", URL, json=request(model, messages, tools)) as r:
                if r.status_code in (401, 403):
                    log.error("LLM key rejected: %s", r.status_code)
                    raise TurnFailed.key_rejected()
                if r.status_code != 200:
                    wait = r.headers.get("retry-after", "")
                    _resting[model] = time.monotonic() + (int(wait) if wait.isdigit() else REST_SECONDS)
                    try:
                        return json.loads(await r.aread())["error"]["code"]
                    except (ValueError, KeyError, TypeError):
                        return f"http_{r.status_code}"
                done = await _read(r, emit, deadline)
    except (TimeoutError, httpx2.TimeoutException):
        return "timeout"
    except httpx2.TransportError:
        return "unreachable"
    except (ValueError, KeyError, TypeError):
        return "bad_reply"
    if isinstance(done, str):
        return done
    steps, interaction = done
    content = to_blocks(steps)
    calls = any(b["type"] == "tool_use" for b in content)
    status = interaction.get("status")
    if status == "requires_action" and calls:
        stop = "tools"
    elif status == "completed" and not calls:
        if not any(b["type"] == "text" for b in content):
            return "empty_reply"
        stop = "end"
    else:
        log.warning("%s stopped early: %s", model, status)
        stop = "cut_off"
    return Reply(content, stop, cost_usd(model, interaction.get("usage") or {}), model)


async def ask(client: httpx2.AsyncClient, messages: list[dict], tools: list[dict], emit: Emit) -> Reply:
    models = [m.strip() for m in config.LLM_MODEL.split(",") if m.strip()]
    failures: list[str] = []
    for attempt in range(2):
        if attempt:
            await asyncio.sleep(RETRY_WAIT)
        now = time.monotonic()
        awake = [m for m in models if _resting.get(m, 0) <= now]
        # If all are resting, still try those that only failed briefly, not those out of daily quota.
        for model in awake or [m for m in models if _resting[m] <= now + REST_SECONDS]:
            shown: list[dict] = []

            def show(event: dict) -> None:
                shown.append(event)
                emit(event)

            reply = await _try(client, model, messages, tools, show)
            if isinstance(reply, Reply):
                _resting.pop(model, None)
                return reply
            if shown:
                emit({"type": "text_reset"})
            log.warning("%s failed: %s", model, reply)
            failures.append(reply)
            _resting[model] = max(_resting.get(model, 0), time.monotonic() + REST_SECONDS)
    if failures and all(f == "unreachable" for f in failures):
        raise TurnFailed("LLM_UNREACHABLE", "Genie could not reach its AI service. Try again.")
    if not failures or any(f in ("quota_exceeded", "rate_limit_exceeded", "too_many_requests", "service_unavailable", "timeout")
           for f in failures):
        raise TurnFailed.busy()
    raise TurnFailed("LLM_ERROR", "Genie could not reply. Nothing was ordered. Try again.")
