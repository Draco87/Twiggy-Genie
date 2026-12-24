"""Saved conversations: load, append, and turn into what the web app shows."""
from datetime import timedelta
import json
import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import clock, db, rules
from app.agent.approval import Gate
from app.errors import ServiceError
from app.models import ChatMessage, Conversation, User
from app.services import cart

GATE_FIELDS = ("preview_id", "preview_turn", "high_value_turn", "over_budget_turn")


def get_conversation(session: Session, user_id: str, conversation_id: str) -> Conversation:
    conv = session.get(Conversation, conversation_id)
    if not conv or conv.user_id != user_id:
        raise ServiceError("CONVERSATION_NOT_FOUND", "No such conversation for this user.",
                           "Leave conversation_id out to start a new one.", 404)
    return conv


def latest_conversation(session: Session, user_id: str) -> Conversation | None:
    return session.scalar(select(Conversation).where(Conversation.user_id == user_id)
                          .order_by(Conversation.updated_at.desc()).limit(1))


def messages(session: Session, conversation_id: str) -> list[ChatMessage]:
    return list(session.scalars(select(ChatMessage).where(ChatMessage.conversation_id == conversation_id)
                                .order_by(ChatMessage.seq)))


def spent_last_day(session: Session) -> float:
    since = clock.now() - timedelta(days=1)
    return session.scalar(select(func.coalesce(func.sum(ChatMessage.cost_usd), 0.0))
                          .where(ChatMessage.created_at >= since)) or 0.0


_HINGLISH = re.compile(
    r"\b(mujhe|kuch|chahiye|hai|hain|ke|ki|ka|ko|se|mein|aur|nahi|nahin|kya|haan|kar|karo|kardo|do plate|dikhao|"
    r"batao|mangwao|mangao|andar|wala|wali|bhi|isko|theek|accha|khana|teekha|meetha|halka|jaldi|mera|meri)\b", re.IGNORECASE)


def _reply_language(text: str) -> str:
    if re.search(r"[\u0900-\u097F]", text):
        return "Hindi, in Devanagari"
    return "Hinglish, in English letters" if _HINGLISH.search(text) else "English"


def _context(session: Session, user: User, text: str) -> str:
    view = cart.cart_view(session, user)
    items = [{"dish_id": i["dish_id"], "name": i["name"], "quantity": i["quantity"]} for i in view["items"]]
    return "<context>" + json.dumps({
        "time": clock.now().astimezone(rules.IST).strftime("%A %d %B %Y, %H:%M IST"),
        "city": user.city, "diet": user.diet, "allergens": user.allergens, "budget": user.budget,
        "cart": {"restaurant": view["restaurant"], "items": items, "total": view["pricing"]["total"]}
        if items else "empty",
        # Earlier messages in another language would otherwise win over the latest one.
        "reply_in": _reply_language(text),
    }, ensure_ascii=False) + "</context>"


def start_turn(user_id: str, conversation_id: str | None, text: str) -> tuple[str, Gate, list[dict]]:
    """Save the user's message. Returns the conversation id, the gate and the full history."""
    with db.SessionLocal() as session:
        user = session.get(User, user_id)
        if conversation_id:
            conv = get_conversation(session, user_id, conversation_id)
        else:
            conv = Conversation(user_id=user_id, turn=0)
            session.add(conv)
            session.flush()
        conv.turn += 1
        conv.updated_at = clock.now()
        history = messages(session, conv.id)
        # The context goes in the message, not the system prompt: history stays append-only.
        content = [{"type": "text", "text": text}, {"type": "text", "text": _context(session, user, text)}]
        session.add(ChatMessage(conversation_id=conv.id, seq=len(history), role="user",
                                content=content, created_at=clock.now()))
        session.commit()
        gate = Gate(turn=conv.turn, message=text, **{f: getattr(conv, f) for f in GATE_FIELDS})
        past = [{"role": m.role, "content": m.content} for m in history]
        return conv.id, gate, past + [{"role": "user", "content": content}]


def append(conversation_id: str, first_seq: int, new: list[dict], gate: Gate, cost_usd: float) -> None:
    """Save an assistant message, with its tool results if any, in one transaction."""
    with db.SessionLocal() as session:
        for i, m in enumerate(new):
            session.add(ChatMessage(conversation_id=conversation_id, seq=first_seq + i, role=m["role"],
                                    content=m["content"], cost_usd=cost_usd if i == 0 else 0.0,
                                    created_at=clock.now()))
        conv = session.get(Conversation, conversation_id)
        for f in GATE_FIELDS:
            setattr(conv, f, getattr(gate, f))
        conv.updated_at = clock.now()
        session.commit()


# ---------- what the web app shows: the same events live and on reload ----------

def _summary(name: str, result: dict) -> str:
    if name == "search_restaurants":
        n = len(result["results"])
        hidden = result["hidden_for_safety"]
        held = hidden["by_diet"] + hidden["by_allergen"]
        text = f"{n} restaurant{'' if n == 1 else 's'} found" if n else "Nothing matched"
        return text + (f", {held} dishes held back for your diet or allergens" if held else "")
    if name == "get_menu":
        return f"{len(result['dishes'])} dishes you can eat at {result['name']}"
    if name in ("add_to_cart", "view_cart"):
        items = ", ".join(f"{i['quantity']} × {i['name']}" for i in result["items"])
        return f"{items}, ₹{result['pricing']['total']} in total" if items else "Cart is empty"
    if name == "preview_order":
        return f"₹{result['pricing']['total']}, about {result['eta_minutes']} min. Nothing ordered yet"
    return f"Order is {result['status'].replace('_', ' ').lower()}"


def tool_end_events(call_id: str, name: str, result: dict | None, error: dict | None) -> list[dict]:
    end = {"type": "tool_end", "id": call_id, "name": name, "ok": error is None,
           "summary": _summary(name, result) if result else error["reason"]}
    if error:
        end["code"] = error["code"]
    events = [end]
    if result and name == "preview_order":
        events.append({"type": "preview", "preview": result})
    if result and name in ("place_order", "track_order", "cancel_order"):
        events.append({"type": "order", "order": result})
    return events


def transcript(rows: list[ChatMessage]) -> list[dict]:
    events, names = [], {}
    for m in rows:
        if m.role == "user" and m.content[0]["type"] == "text":
            events.append({"type": "user", "text": m.content[0]["text"]})  # [1] is the context block
            continue
        for b in m.content:
            if b["type"] == "text":
                events.append({"type": "text", "text": b["text"]})
            elif b["type"] == "tool_use":
                names[b["id"]] = b["name"]
                events.append({"type": "tool_start", "id": b["id"], "name": b["name"], "input": b["input"]})
            elif b["type"] == "tool_result":
                data = json.loads(b["content"])
                bad = b.get("is_error", False)
                events += tool_end_events(b["tool_use_id"], names[b["tool_use_id"]],
                                          None if bad else data, data if bad else None)
    return events
