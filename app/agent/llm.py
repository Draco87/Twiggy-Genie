"""One streamed call to Claude: request shape, what to keep for the next request, and cost."""
import anthropic

from app import config
from app.agent.prompt import SYSTEM

MAX_TOKENS = 16000  # thinking counts towards this

# USD per million tokens: input, output, cache read. Cache writes (5 min) cost 1.25 x input.
PRICES = {
    "claude-opus-5-6": (4.0, 20.0, 0.20),
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-opus-5": (5.0, 25.0, 0.50),
    "claude-opus-4-8": (5.0, 25.0, 0.50),
    "claude-sonnet-5-6": (2.0, 10.0, 0.10),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-sonnet-5": (2.0, 10.0, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),  # prompts up to 100,000 tokens
}
UNKNOWN_PRICE = (10.0, 50.0, 1.0)  # overestimate, so the daily limit still holds


def make_client() -> anthropic.AsyncAnthropic:
    return anthropic.AsyncAnthropic(api_key=config.LLM_API_KEY, timeout=120)


def request(messages: list[dict], tools: list[dict]) -> dict:
    betas = ["thinking-binding-controls-2026-08-01"]
    kwargs = {
        "model": config.LLM_MODEL,
        "max_tokens": MAX_TOKENS,
        "system": [{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        "tools": tools,
        "messages": messages,
        "cache_control": {"type": "ephemeral"},
        "output_config": {"effort": config.LLM_EFFORT},
        # A deploy can change the prompt or a tool while a chat is open. Then the API should drop
        # the old reasoning instead of rejecting the whole conversation.
        "thinking": {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}},
    }
    if "haiku" not in config.LLM_MODEL:  # Haiku has no server-side fallback
        betas.append("server-side-fallback-2026-07-01")
        kwargs["fallbacks"] = "default"
    return {**kwargs, "betas": betas}


def keep(message) -> list[dict]:
    """The assistant turn as it must be sent back. Empty thinking blocks stay."""
    blocks = [b.model_dump(mode="json", by_alias=True, exclude_none=True) for b in message.content]
    last_fallback = max((i for i, b in enumerate(blocks) if b["type"] == "fallback"), default=-1)
    return [b for i, b in enumerate(blocks)
            if i >= last_fallback or b["type"] in ("text", "fallback")]


def cost_usd(message) -> float:
    entries = message.usage.iterations or [message.usage]  # one entry per model that ran
    total = 0.0
    for u in entries:
        model = getattr(u, "model", None) or message.model
        price_in, price_out, price_read = PRICES.get(model, UNKNOWN_PRICE)
        total += (u.input_tokens * price_in + (u.cache_creation_input_tokens or 0) * price_in * 1.25
                  + (u.cache_read_input_tokens or 0) * price_read + u.output_tokens * price_out)
    return total / 1_000_000
