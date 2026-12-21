"""Sign-up, login, eval tokens, profile."""
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import clock, rules
from app.errors import ServiceError
from app.models import AuthToken, User
from app.security import hash_password, hash_token, new_token, verify_password

TOKEN_TTL = timedelta(days=30)


def _profile_fields(diet, allergens, city, budget, address=None, lat=None, lng=None) -> dict:
    try:
        diet = rules.normalise_diet(diet)
        city = rules.normalise_city(city)
    except ValueError as e:
        raise ServiceError("INVALID_PROFILE", str(e), "Fix the profile field and retry.", 422)
    if budget is not None and budget <= 0:
        raise ServiceError("INVALID_PROFILE", "Budget must be a positive number of rupees.",
                           "Send a budget above 0, or leave it out.", 422)
    if (lat is None) != (lng is None):
        raise ServiceError("INVALID_PROFILE", "Send both lat and lng, or neither.",
                           "Leave both out to use the city's default location.", 422)
    return {
        "diet": diet,
        "allergens": rules.normalise_allergens(allergens),
        "city": city,
        "budget": int(budget) if budget is not None else None,
        "address": address,
        "lat": lat,
        "lng": lng,
    }


def issue_token(session: Session, user: User) -> str:
    token = new_token()
    session.add(AuthToken(user_id=user.id, token_hash=hash_token(token),
                          expires_at=clock.now() + TOKEN_TTL))
    session.commit()
    return token


def create_eval_user(session: Session, diet: str, allergens: list[str], city: str,
                     budget: int | None) -> str:
    """POST /api/eval/token: fresh user with this profile, no login. Returns a bearer token."""
    user = User(is_eval=True, **_profile_fields(diet, allergens, city, budget))
    session.add(user)
    session.flush()
    return issue_token(session, user)


def signup(session: Session, email: str, password: str, name: str | None, diet: str,
           allergens: list[str], city: str, budget: int | None, address: str | None = None,
           lat: float | None = None, lng: float | None = None) -> str:
    email = email.strip().lower()
    if len(password) < 8:
        raise ServiceError("WEAK_PASSWORD", "Password must be at least 8 characters.",
                           "Choose a longer password.", 422)
    if session.scalar(select(User).where(User.email == email)):
        raise ServiceError("EMAIL_TAKEN", "An account with this email already exists.",
                           "Log in instead.", 409)
    user = User(email=email, password_hash=hash_password(password), name=name,
                **_profile_fields(diet, allergens, city, budget, address, lat, lng))
    session.add(user)
    session.flush()
    return issue_token(session, user)


def login(session: Session, email: str, password: str) -> str:
    user = session.scalar(select(User).where(User.email == email.strip().lower()))
    if not user or not verify_password(password, user.password_hash):
        raise ServiceError("INVALID_CREDENTIALS", "Email or password is wrong.",
                           "Check them and try again, or sign up.", 401)
    return issue_token(session, user)


def user_for_token(session: Session, token: str | None) -> User | None:
    if not token:
        return None
    row = session.scalar(select(AuthToken).where(AuthToken.token_hash == hash_token(token)))
    if not row or row.revoked:
        return None
    if row.expires_at and clock.aware(row.expires_at) <= clock.now():
        return None
    return session.get(User, row.user_id)


def update_profile(session: Session, user: User, **changes) -> User:
    merged = {
        "diet": user.diet, "allergens": user.allergens, "city": user.city, "budget": user.budget,
        "address": user.address, "lat": user.lat, "lng": user.lng,
    }
    merged.update({k: v for k, v in changes.items() if k in merged and v is not None})
    for k, v in _profile_fields(**merged).items():
        setattr(user, k, v)
    if "name" in changes and changes["name"] is not None:
        user.name = changes["name"]
    session.commit()
    return user


def profile_dict(user: User) -> dict:
    lat, lng = delivery_location(user)
    return {
        "user_id": user.id,
        "email": user.email,
        "name": user.name,
        "diet": user.diet,
        "allergens": user.allergens,
        "city": user.city,
        "address": user.address or f"{user.city} (city default location)",
        "location": {"lat": lat, "lng": lng, "is_city_default": user.lat is None},
        "budget": user.budget,
    }


def delivery_location(user: User) -> tuple[float, float]:
    """Eval profiles have a city but no address: fall back to the city's default location."""
    if user.lat is not None and user.lng is not None:
        return user.lat, user.lng
    return rules.CITY_CENTRES[user.city]
