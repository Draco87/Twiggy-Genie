"""The "yes" gate: code, not the prompt, decides whether Genie may place an order.

place_order goes through only if
1. its confirmation id came from the preview shown in the turn just before this message, and
2. the user's latest message is a plain approval (no question, change or "no" in it).
A wrong "not approved" costs one more question. A wrong "approved" costs an unwanted order, so
anything unclear counts as not approved.
"""
from dataclasses import dataclass
import re
import unicodedata

_APPROVE = re.compile(
    r"\b(yes|yess+|yeah|yep|yup|ya|yea|ok|okay|okey|sure|confirm|confirmed|approve|approved|proceed|"
    r"haan|han|haa|haanji|ji|theek|thik|bilkul|pakka|done|go ahead|go for it|do it|"
    r"place it|place order|place the order|place my order|order it|book it|"
    r"kar do|kardo|kar de|karo|mangwa do|manga do|mangao)\b"
    r"|👍|✅"
)
_BLOCK = re.compile(
    r"\b(no|not|nope|nah|dont|don t|do not|never|nahi|nahin|nai|mat|cancel|stop|wait|ruko|hold|later|"
    r"but|lekin|par|except|instead|change|badal|badlo|swap|replace|remove|hatao|hata|add|also|aur|and|"
    r"make|without|less|more|extra|another|first|if|unless|only|two|three|four|five|do plate|"
    r"what|which|when|how|why|who|kya|kitna|kitne|kab|kaise|is|are|does|can|could|will|would)\b"
    r"|\b(ek|teen|char|paanch|sirf|zyada|jyada|rukiye|roko|pehle|baad)\b|\b(haan|ji|ok|yes) (do|to)\b(?! it)"
    r"|\?|\d"
)
# Hindi script comes from speech. Python's \b does not work inside it ("जी" is in "सब्जी"), so go word by
# word: every Hindi word must be on these lists, and one must be a yes.
_HINDI = re.compile(r"[\u0900-\u097F]+")
_HINDI_GIVE = re.compile(r"(कर|मंगा|मंगवा|मँगा|मँगवा|भेज) (दो|दे|दीजिए|दीजिये)(?= |$)")


def _words(text: str) -> frozenset[str]:
    return frozenset(unicodedata.normalize("NFKC", text).split())


_HINDI_YES = _words("हाँ हां जी ठीक यस येस ओके बिल्कुल बिलकुल पक्का कन्फर्म कंफर्म करदो करो कीजिए मंगाओ मंगवाओ")
_HINDI_FILLER = _words("है ऑर्डर आर्डर प्लेस प्लीज़ प्लीज यह ये इसे को चलेगा सही")
MAX_APPROVAL_WORDS = 12


def is_approval(message: str) -> bool:
    text = unicodedata.normalize("NFKC", message).lower()
    text = re.sub(r"[’'`]", " ", text)
    text = re.sub(r"[.,!;:()\"\-–—_/।]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text or len(text.split()) > MAX_APPROVAL_WORDS:
        return False
    hindi = _HINDI.findall(_HINDI_GIVE.sub("करदो", text))
    if any(w not in _HINDI_YES | _HINDI_FILLER for w in hindi):
        return False
    return (bool(_APPROVE.search(text)) or any(w in _HINDI_YES for w in hindi)) and not _BLOCK.search(text)


def _refuse(code: str, reason: str, next_step: str) -> dict:
    return {"code": code, "reason": reason, "next_step": next_step}


@dataclass
class Gate:
    """What the user has been shown, by turn. One turn is one user message."""
    turn: int
    message: str
    preview_id: str | None = None
    preview_turn: int | None = None
    high_value_turn: int | None = None
    over_budget_turn: int | None = None

    def clean(self, tool: str, args: dict) -> dict:
        """Drop a flag that claims consent the user was never asked for. The server then returns the
        error that makes Genie ask, and record() remembers it. Refusing here would leave no record."""
        if tool == "preview_order" and (self.over_budget_turn is None or self.over_budget_turn >= self.turn):
            return {k: v for k, v in args.items() if k != "accept_over_budget"}
        if tool == "place_order" and self.high_value_turn != self.turn - 1:
            return {k: v for k, v in args.items() if k != "confirm_high_value"}
        return args

    def check(self, tool: str, args: dict) -> dict | None:
        """Return a refusal, or None if the tool call may go to the MCP server."""
        if tool == "place_order":
            shown = self.preview_turn == self.turn - 1
            if not shown or args.get("confirmation_id") != self.preview_id:
                return _refuse(
                    "USER_APPROVAL_REQUIRED",
                    "That preview was not the last thing shown to the user before this message.",
                    "Call preview_order, show the preview, end your turn and wait for the user's yes.")
            if not is_approval(self.message):
                return _refuse(
                    "USER_APPROVAL_REQUIRED",
                    "The user's latest message is not a clear yes to this preview.",
                    "Do what the message asks. Then show a fresh preview and ask for a plain yes.")
        return None

    def record(self, tool: str, result: dict | None, error: dict | None) -> None:
        code = (error or {}).get("code")
        if tool == "preview_order" and result:
            self.preview_id, self.preview_turn = result["confirmation_id"], self.turn
        elif tool == "preview_order" and code == "OVER_BUDGET":
            self.over_budget_turn = self.turn
        elif tool == "place_order" and code == "HIGH_VALUE_CONFIRMATION_REQUIRED":
            # The same id stays valid, but it needs a second yes in the next message.
            self.high_value_turn = self.preview_turn = self.turn
        elif tool == "place_order" and result:
            self.preview_id = self.preview_turn = None
