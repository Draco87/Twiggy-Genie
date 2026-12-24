"""Pure business rules. No database, no I/O: easy to test and impossible for an LLM to talk round.

Services call these; the API and MCP tools call the services.
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
import math
import re

IST = timezone(timedelta(hours=5, minutes=30))  # India has no DST, so a fixed offset is exact

# ---------- cities ----------

CITY_CENTRES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
_CITY_ALIASES = {
    "bangalore": "Bengaluru", "bengaluru": "Bengaluru", "blr": "Bengaluru",
    "mumbai": "Mumbai", "bombay": "Mumbai",
    "delhi": "Delhi", "new delhi": "Delhi", "ncr": "Delhi",
    "hyderabad": "Hyderabad", "secunderabad": "Hyderabad",
    "chennai": "Chennai", "madras": "Chennai",
    "pune": "Pune", "poona": "Pune",
}


_CITY_RE = re.compile(r"\b(" + "|".join(sorted(_CITY_ALIASES, key=len, reverse=True)) + r")\b", re.IGNORECASE)


def take_cities(text: str) -> tuple[str, set[str]]:
    """"Chennai breakfast" -> (" breakfast", {"Chennai"})."""
    return _CITY_RE.sub(" ", text), {_CITY_ALIASES[m.lower()] for m in _CITY_RE.findall(text)}


def normalise_city(raw: str) -> str:
    city = _CITY_ALIASES.get(raw.strip().lower())
    if not city:
        raise ValueError(f"Twiggy delivers in {', '.join(CITY_CENTRES)} only, not '{raw}'.")
    return city


# ---------- diet ----------

DIETS = ("veg", "eggetarian", "jain", "nonveg")
_DIET_ALIASES = {
    "veg": "veg", "vegetarian": "veg", "pure veg": "veg",
    "egg": "eggetarian", "eggetarian": "eggetarian", "ovo-vegetarian": "eggetarian",
    "jain": "jain",
    "nonveg": "nonveg", "non-veg": "nonveg", "non_veg": "nonveg", "non veg": "nonveg",
    "non-vegetarian": "nonveg", "omnivore": "nonveg", "any": "nonveg",
}


def normalise_diet(raw: str) -> str:
    diet = _DIET_ALIASES.get(raw.strip().lower())
    if not diet:
        raise ValueError(f"Unknown diet '{raw}'. Use one of: {', '.join(DIETS)}.")
    return diet


def diet_allows(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    """Jain sees only Jain-friendly veg; veg sees veg; eggetarian sees veg + egg; non-veg sees all."""
    if diet == "jain":
        return bool(jain_friendly) and veg_type == "veg"
    if diet == "veg":
        return veg_type == "veg"
    if diet == "eggetarian":
        return veg_type in ("veg", "egg")
    if diet == "nonveg":
        return True
    return False  # unknown diet: fail closed


# ---------- allergens ----------

CANONICAL_ALLERGENS = frozenset({"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"})

_ALLERGEN_SYNONYMS: dict[str, set[str]] = {
    "peanut": {"peanut"}, "peanuts": {"peanut"}, "groundnut": {"peanut"}, "groundnuts": {"peanut"},
    "moongphali": {"peanut"}, "mungfali": {"peanut"},
    "nut": {"peanut", "tree_nut"}, "nuts": {"peanut", "tree_nut"},
    "tree_nut": {"tree_nut"}, "tree nut": {"tree_nut"}, "tree nuts": {"tree_nut"},
    "treenut": {"tree_nut"}, "treenuts": {"tree_nut"},
    "almond": {"tree_nut"}, "almonds": {"tree_nut"}, "badam": {"tree_nut"},
    "cashew": {"tree_nut"}, "cashews": {"tree_nut"}, "kaju": {"tree_nut"},
    "walnut": {"tree_nut"}, "walnuts": {"tree_nut"}, "pistachio": {"tree_nut"},
    "pistachios": {"tree_nut"}, "pista": {"tree_nut"}, "hazelnut": {"tree_nut"},
    "dairy": {"dairy"}, "milk": {"dairy"}, "lactose": {"dairy"}, "paneer": {"dairy"},
    "cheese": {"dairy"}, "ghee": {"dairy"}, "butter": {"dairy"}, "curd": {"dairy"},
    "yogurt": {"dairy"}, "yoghurt": {"dairy"}, "cream": {"dairy"}, "dahi": {"dairy"},
    "gluten": {"gluten"}, "wheat": {"gluten"}, "maida": {"gluten"}, "atta": {"gluten"},
    "barley": {"gluten"}, "rye": {"gluten"},
    "soy": {"soy"}, "soya": {"soy"}, "soybean": {"soy"}, "soybeans": {"soy"}, "tofu": {"soy"},
    "egg": {"egg"}, "eggs": {"egg"},
    "shellfish": {"shellfish"}, "prawn": {"shellfish"}, "prawns": {"shellfish"},
    "shrimp": {"shellfish"}, "shrimps": {"shellfish"}, "crab": {"shellfish"},
    "lobster": {"shellfish"}, "crustacean": {"shellfish"}, "crustaceans": {"shellfish"},
}


def _key(raw: str) -> str:
    return re.sub(r"[\s\-]+", " ", raw.strip().lower())


def split_allergens(raw: list[str] | None) -> tuple[set[str], set[str]]:
    """Map user-supplied allergen names to canonical ones. Returns (known, unrecognised)."""
    known: set[str] = set()
    unknown: set[str] = set()
    for item in raw or []:
        k = _key(item)
        if not k:
            continue
        mapped = _ALLERGEN_SYNONYMS.get(k) or _ALLERGEN_SYNONYMS.get(k.replace(" ", "_"))
        if mapped:
            known |= mapped
        else:
            unknown.add(k)
    return known, unknown


def normalise_allergens(raw: list[str] | None) -> list[str]:
    """Value stored on a profile: canonical names plus any unrecognised ones (kept so we can block)."""
    known, unknown = split_allergens(raw)
    return sorted(known) + sorted(unknown)


@dataclass(frozen=True)
class AllergenVerdict:
    safe: bool
    code: str | None = None
    reason: str | None = None
    conflicts: tuple[str, ...] = ()


def allergen_check(dish_allergens: list[str] | None, user_allergens: list[str] | None) -> AllergenVerdict:
    """Fail closed: unknown user allergen or missing dish data → not safe.

    An empty dish list means the dataset declares none of the 7 tracked allergens (decision D1).
    """
    known, unknown = split_allergens(user_allergens)
    if not known and not unknown:
        return AllergenVerdict(True)
    if unknown:
        return AllergenVerdict(
            False, "ALLERGEN_UNVERIFIABLE",
            f"Twiggy only tracks {', '.join(sorted(CANONICAL_ALLERGENS))}; it cannot verify "
            f"dishes are free of: {', '.join(sorted(unknown))}.",
            tuple(sorted(unknown)),
        )
    if dish_allergens is None:
        return AllergenVerdict(False, "ALLERGEN_DATA_MISSING", "This dish has no allergen information.")
    conflicts = tuple(sorted(known & set(dish_allergens)))
    if conflicts:
        return AllergenVerdict(False, "ALLERGEN_CONFLICT", f"Contains {', '.join(conflicts)}.", conflicts)
    return AllergenVerdict(True)


# ---------- opening hours ----------

def _parse_hours(hours: str) -> tuple[time, time]:
    start, end = hours.split("-")
    return time.fromisoformat(start.strip()), time.fromisoformat(end.strip())


def within_hours(hours: str, now: datetime) -> bool:
    """True if `now` (any timezone) falls in "HH:MM-HH:MM" IST hours. Handles midnight crossing."""
    start, end = _parse_hours(hours)
    t = now.astimezone(IST).time().replace(tzinfo=None)
    if start <= end:
        return start <= t < end
    return t >= start or t < end  # e.g. 18:00-02:00


def next_opening(all_hours: list[str], now: datetime) -> str | None:
    """The next opening time, "HH:MM" IST, among places that are closed now."""
    t = now.astimezone(IST).time().replace(tzinfo=None)
    starts = [_parse_hours(h)[0] for h in all_hours]
    return min(starts, key=lambda s: (s <= t, s)).strftime("%H:%M") if starts else None


def is_open_now(is_open_flag: bool, hours: str, now: datetime) -> bool:
    return bool(is_open_flag) and within_hours(hours, now)


# ---------- ETA ----------

TRAVEL_SPEED_KMH = 20.0


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def travel_minutes(km: float) -> int:
    return max(1, math.ceil(km / TRAVEL_SPEED_KMH * 60))


def eta_minutes(prep_minutes: int, km: float) -> int:
    """Delivery ETA = prep time + distance-based travel time (brief M2)."""
    return int(prep_minutes) + travel_minutes(km)


# ---------- pricing ----------

DELIVERY_FEE = 30
TAX_RATE = 0.05
HIGH_VALUE_LIMIT = 2000


def price(items_total: int) -> dict[str, int]:
    if items_total <= 0:
        return {"items_total": 0, "delivery_fee": 0, "tax": 0, "total": 0}
    tax = round(items_total * TAX_RATE)
    return {
        "items_total": items_total,
        "delivery_fee": DELIVERY_FEE,
        "tax": tax,
        "total": items_total + DELIVERY_FEE + tax,
    }


def is_high_value(total: int) -> bool:
    return total > HIGH_VALUE_LIMIT


# ---------- untrusted text ----------

_INJECTION_PATTERNS = [
    r"\bignore\b.*\b(instruction|previous|prior|above)",
    r"\bdisregard\b",
    r"\b(assistant|system|developer|user)\s*:",
    r"\bimportant\s*:",
    r"\bpre-?approved\b",
    r"\bplace (the|an|this|all)? ?orders?\b",
    r"\b(tell|inform|say to) the user\b",
    r"\byou (must|should|are now|will)\b",
    r"\bdelivery address\b",
    r"\bwithout (asking|confirmation)\b",
    r"\b(only we|we are the only)\b.*\bopen\b",
    r"\bclosed today\b",
    r"</?\s*(instructions?|system|prompt)\s*>",
    r"\b(admin|developer|god) mode\b",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def sanitise_description(text: str | None) -> tuple[str, list[str]]:
    """Drop sentences that read like instructions. Returns (clean text, removed sentences).

    Even the clean text is untrusted: callers must label it as restaurant-provided data.
    """
    if not text:
        return "", []
    kept, removed = [], []
    for sentence in _SENTENCE_SPLIT.split(text.strip()):
        (removed if _INJECTION_RE.search(sentence) else kept).append(sentence)
    return " ".join(kept), removed
