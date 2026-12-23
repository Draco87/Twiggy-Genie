"""Genie's HTTP API: POST /api/chat streams one reply as server-sent events."""
import asyncio
import json
import logging
from typing import Annotated

from fastapi import APIRouter, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import config
from app.agent import genie, llm, store
from app.api import DB, CurrentUser, bearer_token
from app.errors import ServiceError

router = APIRouter(prefix="/api/chat")
log = logging.getLogger("genie")

TURN_TIMEOUT = 180
PING_SECONDS = 15
_running: dict[str, asyncio.Task] = {}  # one reply at a time per user; also keeps tasks alive


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(None, max_length=32)


@router.get("/latest")
def latest(user: CurrentUser, session: DB) -> dict:
    conv = store.latest_conversation(session, user.id)
    if not conv:
        return {"provider": llm.provider_name(), "conversation_id": None, "events": []}
    return {"provider": llm.provider_name(), "conversation_id": conv.id, "events": store.transcript(store.messages(session, conv.id))}


def _check_can_chat(session, user, conversation_id: str | None) -> None:
    if not llm.configured():
        raise ServiceError("LLM_NOT_CONFIGURED", "Genie's AI key is not set on this server.",
                           "Set GEMINI_API_KEY or LLM_API_KEY. The REST API and /mcp work without it.", 503)
    if conversation_id:
        store.get_conversation(session, user.id, conversation_id)
    if store.spent_last_day(session) >= config.LLM_DAILY_BUDGET_USD:
        raise ServiceError("DAILY_LIMIT", "Genie has reached its AI spending limit for today.",
                           "Try again tomorrow, or connect your own assistant to /mcp.", 429)


@router.post("")
async def chat(body: ChatBody, request: Request, user: CurrentUser, session: DB,
               authorization: Annotated[str | None, Header()] = None) -> StreamingResponse:
    text = body.message.strip()
    if not text:
        raise ServiceError("EMPTY_MESSAGE", "The message is empty.", "Type what you would like to eat.", 422)
    await run_in_threadpool(_check_can_chat, session, user, body.conversation_id)
    user_id = user.id
    session.close()  # FastAPI would keep this connection until the whole reply has streamed
    if user_id in _running:
        raise ServiceError("CHAT_BUSY", "Genie is still answering your last message.",
                           "Wait for the reply to finish.", 409)

    events: asyncio.Queue[dict | None] = asyncio.Queue()
    mcp_url = f"http://127.0.0.1:{request.scope['server'][1]}/mcp"

    async def turn() -> None:
        try:
            async with asyncio.timeout(TURN_TIMEOUT):
                await genie.run_turn(user_id, bearer_token(authorization), body.conversation_id, text,
                                     mcp_url, events.put_nowait)
        except* genie.TurnFailed as group:
            events.put_nowait(_first(group).event)  # task groups inside the MCP client wrap errors
        except* Exception:
            log.exception("chat turn failed")
            events.put_nowait({"type": "error", "code": "GENIE_ERROR",
                               "message": "Something went wrong. Check your cart and orders, then try again."})
        finally:
            _running.pop(user_id, None)
            events.put_nowait(None)

    # A task of its own: if the browser disconnects mid-reply, the turn still finishes and is saved.
    _running[user_id] = asyncio.create_task(turn())

    async def stream():
        while True:
            try:
                event = await asyncio.wait_for(events.get(), PING_SECONDS)
            except TimeoutError:
                yield ": ping\n\n"
                continue
            if event is None:
                return
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _first(group: BaseExceptionGroup) -> BaseException:
    e = group.exceptions[0]
    return _first(e) if isinstance(e, BaseExceptionGroup) else e
