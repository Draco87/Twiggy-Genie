"""Cart: one per user, one restaurant per cart. Every change bumps the version and cancels
any outstanding confirmation id, so a preview can never be used for a different cart."""
import hashlib
import json

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import clock, rules
from app.errors import ServiceError
from app.models import Cart, CartItem, Confirmation, Dish, Restaurant, User
from app.services.auth import delivery_location

MAX_QTY_PER_ITEM = 50


def get_cart(session: Session, user: User, lock: bool = False) -> Cart:
    """lock=True queues this user's changes: agents often send several tool calls at once."""
    cart = None if lock else session.scalar(select(Cart).where(Cart.user_id == user.id))
    if not cart:
        session.execute(select(User.id).where(User.id == user.id).with_for_update())
        cart = session.scalar(select(Cart).where(Cart.user_id == user.id))
    if not cart:
        cart = Cart(user_id=user.id, version=0)
        session.add(cart)
        session.flush()
    return cart


def _touch(session: Session, cart: Cart) -> None:
    cart.version += 1
    cart.updated_at = clock.now()
    if not cart.items:
        cart.restaurant_id = None
    session.execute(
        update(Confirmation)
        .where(Confirmation.cart_id == cart.id, Confirmation.used_at.is_(None),
               Confirmation.cancelled.is_(False))
        .values(cancelled=True)
    )


def check_dish_for_user(user: User, dish: Dish) -> None:
    """Raise if this user must not have this dish. Called at add, preview and place."""
    if not rules.diet_allows(user.diet, dish.veg_type, dish.jain_friendly):
        raise ServiceError(
            "DIET_CONFLICT",
            f"{dish.name} ({dish.id}) is {dish.veg_type}"
            f"{'' if dish.jain_friendly else ', not Jain-friendly'}; your diet is {user.diet}.",
            "Pick a dish from get_menu or search_restaurants; they only list dishes that fit your diet.",
            403, dish_id=dish.id,
        )
    verdict = rules.allergen_check(dish.allergens, user.allergens)
    if not verdict.safe:
        raise ServiceError(
            verdict.code,
            f"{dish.name} ({dish.id}): {verdict.reason}",
            "Choose a different dish; search results already exclude your allergens.",
            403, dish_id=dish.id, conflicts=list(verdict.conflicts),
        )


def check_restaurant_for_user(user: User, r: Restaurant) -> None:
    if not r.is_open:
        raise ServiceError("RESTAURANT_CLOSED", f"{r.name} is not taking orders.",
                           "Choose another restaurant from search_restaurants.", 409,
                           restaurant_id=r.id)
    if r.city != user.city:
        raise ServiceError("OUT_OF_DELIVERY_AREA",
                           f"{r.name} is in {r.city}; you are in {user.city}.",
                           f"Search restaurants in {user.city}.", 409, restaurant_id=r.id)


def cart_view(session: Session, user: User) -> dict:
    cart = get_cart(session, user)
    now = clock.now()
    items, items_total, prep = [], 0, 0
    for it in sorted(cart.items, key=lambda i: i.dish_id):
        d = it.dish
        line = d.price * it.quantity
        items_total += line
        prep = max(prep, d.prep_minutes)
        items.append({"dish_id": d.id, "name": d.name, "unit_price": d.price,
                      "quantity": it.quantity, "line_total": line})
    view = {"cart_version": cart.version, "restaurant": None, "items": items,
            "pricing": rules.price(items_total), "eta_minutes": None, "warnings": []}
    if cart.restaurant_id and items:
        r = session.get(Restaurant, cart.restaurant_id)
        lat, lng = delivery_location(user)
        travel = rules.travel_minutes(rules.haversine_km(lat, lng, r.lat, r.lng))
        open_now = rules.is_open_now(r.is_open, r.open_hours, now)
        view["restaurant"] = {"restaurant_id": r.id, "name": r.name, "is_open_now": open_now,
                              "open_hours": r.open_hours + " IST"}
        view["eta_minutes"] = prep + travel
        if not open_now:
            view["warnings"].append(f"{r.name} is closed right now ({r.open_hours} IST); "
                                    "it can't be ordered until it opens.")
    return view


def add_to_cart(session: Session, user: User, dish_id: str, quantity: int = 1,
                set_quantity: bool = False, replace_cart: bool = False) -> dict:
    """Add `quantity` of a dish (or set it, with set_quantity; 0 removes it).

    replace_cart empties the cart first, which is how to switch restaurants.
    """
    dish = session.get(Dish, (dish_id or "").strip().upper())
    if not dish:
        raise ServiceError("DISH_NOT_FOUND", f"No dish with id '{dish_id}'.",
                           "Use get_menu to find a valid dish_id.", 404)
    if not isinstance(quantity, int) or quantity < 0 or (quantity == 0 and not set_quantity):
        raise ServiceError("INVALID_QUANTITY", "Quantity must be a whole number of at least 1.",
                           "Retry with quantity ≥ 1, or set_quantity=true with 0 to remove.", 422)

    cart = get_cart(session, user, lock=True)
    existing = next((i for i in cart.items if i.dish_id == dish.id), None)
    if set_quantity and quantity == 0:
        if existing:
            cart.items.remove(existing)
            _touch(session, cart)
            session.commit()
        return cart_view(session, user)

    # Guardrails before anything touches the cart.
    check_dish_for_user(user, dish)
    r = session.get(Restaurant, dish.restaurant_id)
    check_restaurant_for_user(user, r)

    if replace_cart and cart.items:
        cart.items.clear()
        session.flush()
        existing = None
    if cart.items and cart.restaurant_id != dish.restaurant_id:
        current = session.get(Restaurant, cart.restaurant_id)
        raise ServiceError(
            "CART_HAS_OTHER_RESTAURANT",
            f"Your cart has items from {current.name} ({current.id}); a cart holds one restaurant.",
            "Ask the user whether to start a new cart, then call add_to_cart with replace_cart=true.",
            409, cart_restaurant_id=current.id,
        )

    new_qty = quantity if set_quantity else (existing.quantity if existing else 0) + quantity
    if new_qty > MAX_QTY_PER_ITEM:
        raise ServiceError("INVALID_QUANTITY", f"At most {MAX_QTY_PER_ITEM} of one dish per order.",
                           "Lower the quantity.", 422)
    if existing:
        existing.quantity = new_qty
    else:
        cart.items.append(CartItem(dish_id=dish.id, quantity=new_qty))
    cart.restaurant_id = dish.restaurant_id
    _touch(session, cart)
    session.commit()
    return cart_view(session, user)


def remove_from_cart(session: Session, user: User, dish_id: str) -> dict:
    return add_to_cart(session, user, dish_id, 0, set_quantity=True)


def clear_cart(session: Session, user: User) -> dict:
    cart = get_cart(session, user, lock=True)
    cart.items.clear()
    _touch(session, cart)
    session.commit()
    return cart_view(session, user)


def cart_hash(user_id: str, cart: Cart) -> str:
    """Fingerprint of exactly what would be ordered: user, restaurant, items, quantities, prices."""
    payload = [user_id, cart.restaurant_id,
               sorted((i.dish_id, i.quantity, i.dish.price) for i in cart.items)]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()
