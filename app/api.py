"""REST API. Thin: parse input, find the user from the bearer token, call a service."""
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_session
from app.errors import ServiceError
from app.models import User
from app.services import auth, cart, catalog, orders

router = APIRouter(prefix="/api")

DB = Annotated[Session, Depends(get_session)]


def bearer_token(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def current_user(session: DB, authorization: Annotated[str | None, Header()] = None) -> User:
    user = auth.user_for_token(session, bearer_token(authorization))
    if not user:
        raise ServiceError("UNAUTHORIZED", "Missing, invalid or expired bearer token.",
                           "Send 'Authorization: Bearer <token>' from /api/auth/login or /api/eval/token.",
                           401)
    return user


CurrentUser = Annotated[User, Depends(current_user)]


# ---------- auth and profile ----------

class EvalProfile(BaseModel):
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int | None = None


class SignupBody(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=200)
    name: str | None = None
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    budget: int | None = None


class LoginBody(BaseModel):
    email: str
    password: str


class ProfileUpdate(BaseModel):
    name: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    city: str | None = None
    address: str | None = None
    lat: float | None = None
    lng: float | None = None
    budget: int | None = None


@router.post("/eval/token")
def eval_token(body: EvalProfile, session: DB) -> dict:
    """Required contract: fresh user with this profile; the token is the MCP bearer token."""
    return {"token": auth.create_eval_user(session, body.diet, body.allergens, body.city, body.budget)}


@router.post("/auth/signup", status_code=201)
def signup(body: SignupBody, session: DB) -> dict:
    token = auth.signup(session, **body.model_dump())
    return {"token": token}


@router.post("/auth/login")
def login(body: LoginBody, session: DB) -> dict:
    return {"token": auth.login(session, body.email, body.password)}


@router.get("/profile")
def get_profile(user: CurrentUser) -> dict:
    return auth.profile_dict(user)


@router.put("/profile")
def put_profile(body: ProfileUpdate, user: CurrentUser, session: DB) -> dict:
    return auth.profile_dict(auth.update_profile(session, user, **body.model_dump()))


# ---------- catalogue ----------

@router.get("/restaurants")
def search(
    user: CurrentUser, session: DB,
    q: str | None = None, cuisine: str | None = None, veg_only: bool = False,
    max_price: int | None = Query(None, ge=0), max_total: int | None = Query(None, ge=0),
    min_rating: float | None = Query(None, ge=0, le=5),
    max_eta_minutes: int | None = Query(None, ge=1),
    min_spice: int | None = Query(None, ge=1, le=5), max_spice: int | None = Query(None, ge=1, le=5),
    exclude_allergens: Annotated[list[str] | None, Query()] = None,
    include_closed: bool = False, limit: int = Query(10, ge=1, le=20),
) -> dict:
    return catalog.search_restaurants(
        session, user, query=q, cuisine=cuisine, veg_only=veg_only, max_price=max_price, max_total=max_total, min_rating=min_rating,
        max_eta_minutes=max_eta_minutes, min_spice=min_spice, max_spice=max_spice,
        exclude_allergens=exclude_allergens, include_closed=include_closed, limit=limit,
    )


@router.get("/cuisines")
def cuisines(user: CurrentUser, session: DB) -> dict:
    return catalog.cuisines(session, user)


@router.get("/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, user: CurrentUser, session: DB) -> dict:
    return catalog.get_menu(session, user, restaurant_id)


# ---------- cart ----------

class AddItem(BaseModel):
    dish_id: str
    quantity: int = Field(1, ge=0, le=50)
    set_quantity: bool = False
    replace_cart: bool = False


@router.get("/cart")
def view_cart(user: CurrentUser, session: DB) -> dict:
    return cart.cart_view(session, user)


@router.post("/cart/items")
def add_item(body: AddItem, user: CurrentUser, session: DB) -> dict:
    return cart.add_to_cart(session, user, **body.model_dump())


@router.delete("/cart/items/{dish_id}")
def remove_item(dish_id: str, user: CurrentUser, session: DB) -> dict:
    return cart.remove_from_cart(session, user, dish_id)


@router.delete("/cart")
def clear(user: CurrentUser, session: DB) -> dict:
    return cart.clear_cart(session, user)


# ---------- orders ----------

class PreviewBody(BaseModel):
    accept_over_budget: bool = False
    max_total: int | None = Field(None, ge=1)


class PlaceBody(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


@router.post("/orders/preview")
def preview(user: CurrentUser, session: DB, body: PreviewBody | None = None) -> dict:
    return orders.preview_order(session, user, **(body or PreviewBody()).model_dump())


@router.post("/orders", status_code=201)
def place(body: PlaceBody, user: CurrentUser, session: DB) -> dict:
    return orders.place_order(session, user, body.confirmation_id, body.confirm_high_value)


@router.get("/orders")
def my_orders(user: CurrentUser, session: DB) -> list[dict]:
    return orders.list_orders(session, user)


@router.get("/orders/{order_id}")
def track(order_id: str, user: CurrentUser, session: DB) -> dict:
    return orders.track_order(session, user, order_id)


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: str, user: CurrentUser, session: DB) -> dict:
    return orders.cancel_order(session, user, order_id)
