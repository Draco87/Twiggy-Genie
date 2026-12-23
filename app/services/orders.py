"""Preview, place, track, cancel.

preview_order issues a confirmation id bound to (user, cart version, cart hash, total), valid
10 minutes. place_order rechecks everything in one transaction and consumes the id once.
"""
from datetime import timedelta
import os

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import clock, rules
from app.errors import ServiceError
from app.models import Confirmation, Order, OrderItem, Restaurant, User
from app.security import new_confirmation_id
from app.services.auth import delivery_location
from app.services.cart import (
    _touch, cart_hash, cart_view, check_dish_for_user, check_restaurant_for_user, get_cart,
)

CONFIRMATION_TTL = timedelta(minutes=10)
CANCELLABLE = ("PLACED", "ACCEPTED")


def _validate_cart_for_order(session: Session, user: User):
    """Every check that preview and place share. Returns (cart, restaurant, pricing, prep, travel)."""
    cart = get_cart(session, user, lock=True)
    if not cart.items:
        raise ServiceError("CART_EMPTY", "The cart is empty.", "Add dishes with add_to_cart first.", 409)
    r = session.get(Restaurant, cart.restaurant_id)
    check_restaurant_for_user(user, r)
    if not rules.within_hours(r.open_hours, clock.now()):
        raise ServiceError("RESTAURANT_CLOSED", f"{r.name} is closed right now; hours {r.open_hours} IST.",
                           "Order from a restaurant that is open now (search_restaurants lists them).",
                           409, restaurant_id=r.id)
    for item in cart.items:
        check_dish_for_user(user, item.dish)  # profile may have changed since the dish was added
    items_total = sum(i.dish.price * i.quantity for i in cart.items)
    lat, lng = delivery_location(user)
    travel = rules.travel_minutes(rules.haversine_km(lat, lng, r.lat, r.lng))
    prep = max(i.dish.prep_minutes for i in cart.items)
    return cart, r, rules.price(items_total), prep, travel


def preview_order(session: Session, user: User, accept_over_budget: bool = False,
                  max_total: int | None = None) -> dict:
    """max_total is an optional limit for this order ("under 300"); it can only tighten the budget."""
    cart, r, pricing, prep, travel = _validate_cart_for_order(session, user)
    total = pricing["total"]
    limits = [x for x in (user.budget, max_total) if x is not None]
    budget = min(limits) if limits else None
    over_budget = budget is not None and total > budget
    if over_budget and not accept_over_budget:
        raise ServiceError(
            "OVER_BUDGET",
            f"Total ₹{total} is above the user's budget of ₹{budget}.",
            "Tell the user the total and their budget. Remove items, or, only if the user explicitly "
            "accepts the higher total, call preview_order again with accept_over_budget=true.",
            409, total=total, budget=budget, pricing=pricing,
        )

    # One live confirmation per cart: older unused ones are cancelled.
    session.execute(
        update(Confirmation)
        .where(Confirmation.cart_id == cart.id, Confirmation.used_at.is_(None),
               Confirmation.cancelled.is_(False))
        .values(cancelled=True)
    )
    now = clock.now()
    conf = Confirmation(
        id=new_confirmation_id(), user_id=user.id, cart_id=cart.id, cart_version=cart.version,
        cart_hash=cart_hash(user.id, cart), total=total, created_at=now,
        expires_at=now + CONFIRMATION_TTL,
    )
    session.add(conf)
    session.commit()

    high_value = rules.is_high_value(total)
    view = cart_view(session, user)
    return {
        "confirmation_id": conf.id,
        "expires_at": conf.expires_at.isoformat(),
        "restaurant": view["restaurant"],
        "items": view["items"],
        "pricing": pricing,
        "eta_minutes": prep + travel,
        "deliver_to": user.address or f"{user.city} (city default location)",
        "over_budget": over_budget,
        "budget": budget,
        "high_value": high_value,
        "next_step": (
            "Show this preview to the user and wait for an explicit yes. Then call place_order with "
            "this confirmation_id"
            + (f". The total is above ₹{rules.HIGH_VALUE_LIMIT}, so place_order will also need "
               "confirm_high_value=true after the user approves that amount." if high_value else ".")
        ),
    }


def place_order(session: Session, user: User, confirmation_id: str,
                confirm_high_value: bool = False) -> dict:
    now = clock.now()
    get_cart(session, user, lock=True)  # same lock order as preview_order, so they can't deadlock
    conf = session.scalar(
        select(Confirmation).where(Confirmation.id == (confirmation_id or "").strip())
        .with_for_update()
    )
    if not conf or conf.user_id != user.id:  # another user's id looks exactly like a fake one
        raise ServiceError("CONFIRMATION_INVALID", "This confirmation id is not valid.",
                           "Call preview_order, show the preview to the user, then use its id.", 403)
    if conf.used_at is not None:
        raise ServiceError("CONFIRMATION_USED", "This confirmation id has already been used.",
                           "Call preview_order for a new order.", 409)
    if conf.cancelled:
        raise ServiceError("CONFIRMATION_CANCELLED",
                           "The cart changed after this preview (or a newer preview replaced it).",
                           "Call preview_order again and show the user the new preview.", 409)
    if clock.aware(conf.expires_at) <= now:
        raise ServiceError("CONFIRMATION_EXPIRED", "This confirmation id has expired (10 minutes).",
                           "Call preview_order again and show the user the new preview.", 409)

    cart, r, pricing, prep, travel = _validate_cart_for_order(session, user)
    if (cart.id != conf.cart_id or cart.version != conf.cart_version
            or cart_hash(user.id, cart) != conf.cart_hash or pricing["total"] != conf.total):
        raise ServiceError("CART_CHANGED", "The cart or prices changed after the preview.",
                           "Call preview_order again and show the user the new preview.", 409)
    if rules.is_high_value(conf.total) and not (confirm_high_value and conf.high_value_asked_at):
        # The flag only counts after one refusal, so an agent can't skip asking the user again.
        conf.high_value_asked_at = conf.high_value_asked_at or now
        session.commit()
        raise ServiceError(
            "HIGH_VALUE_CONFIRMATION_REQUIRED",
            f"Total ₹{conf.total} is above ₹{rules.HIGH_VALUE_LIMIT}.",
            f"Ask the user to approve ₹{conf.total} explicitly, then call place_order again with the "
            "same confirmation_id and confirm_high_value=true.",
            409, total=conf.total,
        )

    # Consume the id atomically: only one caller can flip used_at from NULL.
    consumed = session.execute(
        update(Confirmation)
        .where(Confirmation.id == conf.id, Confirmation.used_at.is_(None),
               Confirmation.cancelled.is_(False))
        .values(used_at=now)
    ).rowcount
    if consumed != 1:
        session.rollback()
        raise ServiceError("CONFIRMATION_USED", "This confirmation id has already been used.",
                           "Call preview_order for a new order.", 409)

    lat, lng = delivery_location(user)
    order = Order(
        user_id=user.id, restaurant_id=r.id, confirmation_id=conf.id,
        items_total=pricing["items_total"], delivery_fee=pricing["delivery_fee"], tax=pricing["tax"],
        total=pricing["total"], eta_minutes=prep + travel, prep_minutes=prep, travel_minutes=travel,
        delivery_lat=lat, delivery_lng=lng, placed_at=now,
        items=[OrderItem(dish_id=i.dish_id, name=i.dish.name, unit_price=i.dish.price,
                         quantity=i.quantity) for i in cart.items],
    )
    session.add(order)
    cart.items.clear()
    _touch(session, cart)
    session.commit()
    return order_view(order)


# ---------- status simulator ----------

def _sim_speed() -> float:
    try:
        return max(0.01, float(os.getenv("TWIGGY_SIM_SPEED", "1")))
    except ValueError:
        return 1.0


def order_status(order: Order) -> str:
    """Derived from time since placing, so a server restart cannot freeze an order."""
    if order.cancelled_at:
        return "CANCELLED"
    minutes = (clock.now() - clock.aware(order.placed_at)).total_seconds() / 60 * _sim_speed()
    if minutes < 1:
        return "PLACED"
    if minutes < 2:
        return "ACCEPTED"
    if minutes < order.prep_minutes:
        return "PREPARING"
    if minutes < order.eta_minutes:
        return "OUT_FOR_DELIVERY"
    return "DELIVERED"


def order_view(order: Order) -> dict:
    status = order_status(order)
    placed = clock.aware(order.placed_at)
    eta_at = placed + timedelta(minutes=order.eta_minutes / _sim_speed())
    return {
        "order_id": order.id,
        "status": status,
        "restaurant_id": order.restaurant_id,
        "items": [{"dish_id": i.dish_id, "name": i.name, "unit_price": i.unit_price,
                   "quantity": i.quantity} for i in order.items],
        "pricing": {"items_total": order.items_total, "delivery_fee": order.delivery_fee,
                    "tax": order.tax, "total": order.total},
        "placed_at": placed.isoformat(),
        "eta_minutes": order.eta_minutes,
        "estimated_delivery_at": eta_at.isoformat(),
        "can_cancel": status in CANCELLABLE,
        "lifecycle": ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"],
    }


def _get_order(session: Session, user: User, order_id: str | None) -> Order:
    if order_id:
        order = session.get(Order, order_id.strip())
        if not order or order.user_id != user.id:
            raise ServiceError("ORDER_NOT_FOUND", f"No order '{order_id}' for this user.",
                               "Call track_order without an id to see the latest order.", 404)
        return order
    order = session.scalar(select(Order).where(Order.user_id == user.id)
                           .order_by(Order.placed_at.desc()).limit(1))
    if not order:
        raise ServiceError("ORDER_NOT_FOUND", "This user has no orders yet.",
                           "Place an order first.", 404)
    return order


def track_order(session: Session, user: User, order_id: str | None = None) -> dict:
    return order_view(_get_order(session, user, order_id))


def cancel_order(session: Session, user: User, order_id: str | None = None) -> dict:
    order = _get_order(session, user, order_id)
    status = order_status(order)
    if status not in CANCELLABLE:
        raise ServiceError("CANCEL_NOT_ALLOWED", f"The order is {status}; it can only be cancelled "
                           "before the restaurant starts preparing it.",
                           "Tell the user it can no longer be cancelled.", 409, order_status=status)
    order.cancelled_at = clock.now()
    session.commit()
    return order_view(order)


def list_orders(session: Session, user: User, limit: int = 20) -> list[dict]:
    orders = session.scalars(select(Order).where(Order.user_id == user.id)
                             .order_by(Order.placed_at.desc()).limit(limit)).all()
    return [order_view(o) for o in orders]
