"""What Genie's loop needs from an AI provider. The model's name decides which one is used.

A provider module has `make_client()` (an async context manager) and `ask(client, messages, tools, emit)`.
Conversations are saved as lists of blocks: text, tool_use, tool_result, plus the provider's own
reasoning blocks, which must go back unchanged.
"""
from collections.abc import Callable
from dataclasses import dataclass

from app import config

Emit = Callable[[dict], None]


@dataclass
class Reply:
    content: list[dict]
    stop: str  # "end", "tools", or "cut_off": incomplete, so nothing in it may run
    cost_usd: float
    model: str = ""


class TurnFailed(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.event = {"type": "error", "code": code, "message": message}

    @classmethod
    def key_rejected(cls) -> "TurnFailed":
        return cls("LLM_NOT_CONFIGURED", "Genie's AI key was rejected. The rest of Twiggy still works.")

    @classmethod
    def busy(cls) -> "TurnFailed":
        return cls("LLM_BUSY", "Genie is getting too many requests. Try again in a minute.")


def provider_name() -> str:
    return "gemini" if config.LLM_MODEL.startswith("gemini") else "claude"


def configured() -> bool:
    return bool(config.GEMINI_API_KEY if provider_name() == "gemini" else config.LLM_API_KEY)


def provider():
    from app.agent import claude, gemini  # they import this module

    return gemini if provider_name() == "gemini" else claude
