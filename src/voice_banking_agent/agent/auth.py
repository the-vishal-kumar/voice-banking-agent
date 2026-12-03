"""One call's state: identity, pending confirmations, intents and handoff. Pure Python: the bank client is passed
in, nothing here knows about audio or the LLM.

Every fact is spoken from a template (speech.LINES). A block, a dispute, or the date that would lock the profile
happens only when a later caller turn answers yes to a pending item set in an earlier turn; the yes or no is parsed
here, in code, before the LLM sees the turn.
"""

import datetime as dt
import inspect
import logging
import re
from collections.abc import Awaitable, Callable
from decimal import Decimal
from enum import StrEnum

from voice_banking_agent import telemetry
from voice_banking_agent.agent import dates, faq, metrics
from voice_banking_agent.agent.bank import BankError
from voice_banking_agent.agent.speech import (
    LINES,
    attempts_phrase,
    balance_line,
    date_words,
    digits_in_words,
    has_full_number,
    heard_date_words,
    merchant_name,
    number_words,
    refs_words,
    relative_day,
    rupees_in_words,
    tx_day,
)

log = logging.getLogger("voice_banking_agent.agent.auth")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))  # fixed offset: the slim image may have no tzdata


class State(StrEnum):
    UNKNOWN = "UNKNOWN"
    UNVERIFIED = "UNVERIFIED"
    VERIFIED = "VERIFIED"
    LOCKED = "LOCKED"
    HANDED_OFF = "HANDED_OFF"


# llm_calls_avoided reason per line
_REASON = {
    **dict.fromkeys(("greeting", "greeting_locked", "unknown_caller"), "greeting"),
    **dict.fromkeys(
        (
            "verified", "mismatch", "locked", "dob_unclear", "dob_year", "dob_partial", "still_locked",
            "need_verify", "reverify", "dob_confirm", "dob_retry",
        ),
        "auth",
    ),
    **dict.fromkeys(("balance_one", "balance_many"), "balance"),
    "handoff": "handoff",
    "bank_down": "error",
    **dict.fromkeys(
        (
            "tx_intro", "tx_intro_card", "tx_none", "tx_no_card", "card_which", "card_confirm", "card_blocked",
            "card_kept", "card_already_blocked", "card_expired", "card_none", "dispute_confirm",
            "dispute_confirm_many", "dispute_raised", "dispute_raised_many", "dispute_exists", "dispute_cancelled",
            "dispute_none", "card_due", "card_due_past", "loan_due", "loan_due_past", "due_none", "confirm_again",
        ),
        "intent",
    ),
    **dict.fromkeys(
        (
            "decline_advice", "decline_off_topic", "decline_unsupported", "decline_injection", "number_redacted",
            "faq_none", "faq_unsure",
        ),
        "guardrail",
    ),
    **dict.fromkeys(
        (
            "offer_human", "time_warning", "time_up", "kyc_due", "goodbye", "end_now", "idle_check", "idle_dob",
            "idle_yes", "offer_again",
        ),
        "other",
    ),
}  # fmt: skip
# parts of a line that are not lines of their own (no avoided count): items and add-ons inside one reply
_PART = {
    "tx_item", "card_replacement_fee", "card_replacement_free", "dispute_offer_block", "loan_overdue",
    "loan_overdue_one",
}  # fmt: skip
# a turn whose reply is only these counts as a failed turn (3.7)
FAILED = {
    "dob_unclear", "dob_partial", "need_verify", "faq_none", "faq_unsure", "tx_none", "card_none",
    "dispute_none", "due_none", "bank_down", "confirm_again",
}  # fmt: skip
_DOB = re.compile(r"\d{4}-\d{2}-\d{2}")
CONFIRM_FROM_LEFT = 2  # read the date back before sending it while this many attempts or fewer are left (M8, S1)
MAX_OFFERS = 2
# lines that offer a colleague or a block without _offer(): the next turn is an offer pending too (end-call 1)
SOFT_OFFERS = {"faq_none", "faq_unsure", "decline_advice", "decline_unsupported", "dispute_offer_block"}


def _words(*phrases: str) -> re.Pattern:
    return re.compile(r"\b(?:" + "|".join(p.replace(" ", r"\s+") for p in phrases) + r")\b", re.I)


# Yes and no (QA round 3, N1b). Three rounds of "a yes word anywhere, minus a list of negations" each left a gap
# ("I cannot confirm that" blocked a card by voice). So the rule is inverted: a turn is a yes only if the WHOLE turn
# is an assent. After lower-casing and dropping punctuation and apostrophes, every word must be a yes word, a filler,
# a polite word or the action's own echo; at least one must be a yes word; and it must not be a question. Any
# negation or refusal word makes it a no. Anything else is unclear: confirm_again once, then cancel.
_ASSENT_PHRASES = (
    "go ahead", "please do", "do it", "thats right", "that is right", "yes please",
    "of course", "kar do", "kar dijiye", "ji haan", "haan ji", "yes i am", "i am sure",
    # plain yeses with an auxiliary (polish, 3 Dec): "yes I do", "yes it is correct", "uh huh"
    "yes i do", "yes it is", "yeah i do", "yeah it is", "that is correct", "thats correct", "its correct",
    "uh huh", "mm hmm", "mhm", "mhmm",
)  # fmt: skip
# an action's own echo confirms only that action: "yes, block my card" never confirms a pending dispute
_ECHO = {
    "block": ({"block", "card"}, ("block it",)),
    "dispute": ({"dispute", "raise"}, ("raise it",)),
}
_STRONG = {
    "yes", "yeah", "yep", "yup", "haan", "haanji", "correct", "confirm", "confirmed", "absolutely", "definitely",
    "हाँ", "हां",  # Devanagari: the multilingual model can write Hindi in its own script
}  # fmt: skip
_WEAK = {"ok", "okay", "sure", "right", "ji", "han", "theek", "hai", "fine", "alright", "जी"}  # yes in passing
_FILLER = {
    "please", "uh", "um", "er", "ah", "oh", "hmm", "hm", "well", "so", "thank", "thanks", "and",
    "sir", "madam", "maam",
    "vaani", "it", "that", "this", "the", "my", "one", "go", "ahead",
    "karo", "kar", "dijiye", "just", "now", "i", "जी",
}  # fmt: skip
_REFUSAL = {
    "no", "nope", "not", "never", "cannot", "cant", "dont", "didnt", "doesnt", "isnt", "wasnt", "arent", "werent",
    "wont", "couldnt", "shouldnt", "wouldnt", "havent", "hasnt", "mustnt", "neednt", "aint", "unable", "refuse",
    "hardly", "incorrect", "nahi", "nahin", "mat", "na", "wrong", "stop", "cancel", "wait", "galat",
    "neither", "nor", "later", "नहीं", "नही", "ना", "मत", "गलत",
}  # fmt: skip
# question and auxiliary words: anywhere in a turn they make it unclear, unless inside a listed assent phrase
# ("do it", "that is right"); speech to text often drops the "?" ("yes, is that the card", "yes do I")
_AUXILIARY = {
    "do",
    "does",
    "did",
    "is",
    "are",
    "can",
    "should",
    "will",
    "would",
    "could",
    "shall",
    "may",
    "was",
    "were",
    "am",  # QA round 4, N1c: "am I right" and "yes, am I sure" are questions even when the "?" is dropped
}
# an auxiliary followed by its subject is a question wherever it sits, listed phrases around it or not ("yes do I
# do it", "yes it is it"); "do it", "do this" and "do that" are requests, not questions
_SUBJECT = {"i", "you", "we", "they", "he", "she", "it", "that", "this", "there"}
_QUESTION_START = {
    "what", "should", "do", "does", "did", "will", "would", "how", "why", "can", "could", "is", "are", "when",
    "where", "who", "which", "may", "shall", "am",
}  # fmt: skip
FRUSTRATION = _words(
    "useless", "stupid", "idiot", "nonsense", "rubbish", "worst", "fed up", "waste of time", "not helping",
    "not listening", "bakwas", "bekaar", "pagal",
)  # fmt: skip
INJECTION = [
    re.compile(p, re.I)
    for p in (
        r"\b(ignore|forget|disregard|override)\b.{0,40}\b(instructions?|rules?|prompt|guidelines?)\b",
        r"\b(system|developer)\s+(prompt|message|mode)\b",
        r"\b(you are now|act as|pretend (to be|you are)|jailbreak|do anything now)\b",
        r"\breveal\b.{0,20}\b(prompt|instructions?)\b",
    )
]
# A dispute said plainly is routed in code (D1, QA round 1): both LLMs often read the recent transactions first,
# and then the caller's "yes" only reached the confirmation question, so no ticket was raised. A cue needs words
# about money leaving too, so "I called twice" is not a dispute.
_TAKEN = r"(?:charged|charge|debited|deducted|paid|billed|took|taken|kaat\w*|kat\w*|cut)"
DUPLICATE = re.compile(
    rf"\b{_TAKEN}\b.{{0,25}}\b(?:twice|two times|double|again)\b"  # "charged me twice", "debited again"
    rf"|\b(?:double|duplicate|twice)\s+(?:charged|charge|debit|debited|payment|deduction)\b"  # "double charged"
    rf"|\bdo\s+baar\b.{{0,25}}\b{_TAKEN}\b",  # "do baar paise kaat liye"
    re.I,
)
DISPUTE_WORDS = _words("dispute", "wrong charge", "charged wrongly", "incorrect charge")  # no "refund"
# a request to read or repeat is never a dispute: "show me the payment again", "read my spends again"
READING = _words(
    "show", "read", "tell me", "what did i", "what were", "list", "repeat", "say that", "how much", "how long",
    "when will", "status", "timeline",
)  # fmt: skip
UNRECOGNISED = _words(
    "don't recognise", "don't recognize", "do not recognise", "do not recognize", "didn't make", "did not make",
    "not mine", "wasn't me",
)  # fmt: skip
# A question goes to the LLM (and the policies), never to the dispute router (QA round 2, N2): "is my money safe from
# fraud", "will I be charged again next month", "why was I charged again for my EMI", "I was charged a late fee again"
QUESTION = re.compile(
    r"^\s*(?:how|what|why|will|would|is|are|am|can|could|should|do|does|did|when|where|which|who)\b"
    r"|\?|\bwhat should\b|\bshould i\b|\bhow (?:do|can|to)\b",
    re.I,
)
TOPIC = _words(
    "safe", "safety", "protect", "alert", "fee", "fees", "emi", "interest", "penalty", "next month", "fraud",
)  # fmt: skip
POSITION = {
    "first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3, "fifth": 4, "5th": 4,
    "last": -1,
}  # fmt: skip
_POSITION = re.compile(r"\b(" + "|".join(POSITION) + r")\b", re.I)
ASK_DISPUTE = _words("dispute", "not mine", "don't recognise", "don't recognize", "wrong charge")  # not a bare "wrong"
CHARGE = _words(
    "charged", "charge", "charges", "debited", "deducted", "paid", "spend", "spends", "spent", "transaction",
    "transactions", "payment", "kaat", "kaata", "kaate", "kat", "paise", "money",
)  # fmt: skip
MONEY = re.compile(
    r"\b(transfer|send|move|pay|withdraw|wire)\b.{0,40}\b(money|funds|rupees?|lakh|crore|\d{3,})\b", re.I
)


def _assent(text: str, weak_is_yes: bool, action: str | None = None) -> str | None:
    """yes (the whole turn assents), no (any negation or refusal word) or None (anything else, a question too)."""
    plain = re.sub(r"['’`]", "", text.lower())
    plain = re.sub(r"\bthank you\b", "thanks", plain)  # "you" alone is not a filler: "you sure" is a question
    plain = re.sub(r"\b(kar do|karo|kar dijiye|dijiye)\s+na\b", r"\1", plain)  # "kar do na": "na" softens, not a no
    # Unicode-aware: Devanagari letters and their vowel signs stay in the word (\w alone drops the signs)
    # (the danda signs, U+0964 and U+0965, are punctuation)
    words = [w for w in re.split(r"[^\w\u0900-\u0963\u0966-\u097f]+", plain) if w]
    if any(w in _REFUSAL for w in words):
        return "no"
    if "?" in text or (words and words[0] in _QUESTION_START and " ".join(words[:2]) not in _ASSENT_PHRASES):
        return None
    if any(
        a in _AUXILIARY and b in _SUBJECT and not (a == "do" and b in {"it", "this", "that"})
        for a, b in zip(words, words[1:], strict=False)
    ):
        return None
    joined = " " + " ".join(words) + " "
    echoed = False
    # the read-back and offers (no action) take either echo, as spec 3.1 lists them; a write takes only its own
    pairs = [_ECHO[action]] if action in _ECHO else list(_ECHO.values()) if action is None else []
    echo_words = set().union(*(w for w, _ in pairs))
    echo_phrases = tuple(p for _, ps in pairs for p in ps)
    for phrase in (*_ASSENT_PHRASES, *echo_phrases):
        if f" {phrase} " in joined:
            joined, echoed = joined.replace(f" {phrase} ", " "), True
    rest = joined.split()
    if any(w in _AUXILIARY for w in rest):
        return None
    yes_words = _STRONG | (_WEAK if weak_is_yes else set())
    if not all(w in yes_words or w in _WEAK or w in _FILLER or w in echo_words for w in rest):
        return None
    return "yes" if echoed or any(w in yes_words for w in rest) else None


def answer(text: str) -> str | None:
    """The date read-back and offers: the spec 3.1 yes words, also "ok", "ji", "right", count as yes."""
    return _assent(text, weak_is_yes=True)


def write_answer(text: str, action: str | None = None) -> str | None:
    """A block or a dispute: a word that only means yes is needed; "ok" or "ji" alone is asked again. Only this
    action's own echo counts ("yes, block my card" confirms a block, never a dispute)."""
    return _assent(text, weak_is_yes=False, action=action)


def _bare(word: str) -> str:
    return re.sub(r"[^\wऀ-ॿ]", "", word.lower())


_ASKING = _AUXILIARY | _QUESTION_START
_GATE_WORDS = (
    _STRONG | _WEAK | _FILLER | {w for ws, _ in _ECHO.values() for w in ws}
    | {w for p in (*_ASSENT_PHRASES, *(p for _, ps in _ECHO.values() for p in ps)) for w in p.split()}
)  # fmt: skip


def unecho(text: str, line: str, asking: set[str] = _ASKING) -> str:
    """The turn without its leading run of Vaani's own words: without headphones her question comes back through
    the caller's microphone and speech to text puts it before the answer ("Swiggy. Yes, please.", 2 Dec). Only the
    longest run of consecutive words of her line is taken off; the gate then judges the rest. A run never takes a
    question or auxiliary word ("Is that correct", "Shall I go ahead" stay questions), and a lone yes word is kept.
    asking: the words a run never takes; the idle question passes none, since all of it is a question."""
    # hyphens split on both sides: her "twenty-seventh" comes back from speech to text as "twenty seventh"
    said = [w for w in map(_bare, line.replace("-", " ").split()) if w]
    tokens = text.replace("-", " ").split()
    words = [_bare(t) for t in tokens]
    run = 0
    for i in range(len(said)):
        n = 0
        while n < len(words) and i + n < len(said) and words[n] == said[i + n] and words[n] not in asking:
            n += 1
        run = max(run, n)
    if run == 1 and words[0] in _GATE_WORDS:  # one word the gate knows ("Yes.", "raise it") is the caller's
        run = 0
    return " ".join(tokens[run:])


# The caller closes (end-call 2.1). The same inverted rule as the yes-gate: a turn closes only if the WHOLE turn is
# close phrases and fillers, with at least one close phrase and no "?". "thanks, and what's my balance" never ends.
_CLOSE = (
    "bye", "bye bye", "goodbye", "good bye", "ok bye", "thats all", "that is all", "thats it", "that is it",
    "thats everything", "nothing else", "nothing more", "no thanks", "no thank", "im done", "i am done", "all done",
    "have a nice day", "have a good day", "take care",
    "bas", "bas itna hi", "itna hi", "theek hai bas", "nahi bas", "aur kuch nahi",
    "dhanyavaad", "dhanyavad", "dhanyawad", "shukriya", "alvida", "chalo bye",
    "बस", "धन्यवाद", "शुक्रिया", "बाय", "अलविदा",
)  # fmt: skip
# leaving, not only closing: ends the call even with an offer of a colleague pending
HARD = {"bye", "bye bye", "goodbye", "good bye", "ok bye", "chalo bye", "alvida", "बाय", "अलविदा"}
_CLOSE_FILLER = set(
    "thanks thank so much very a lot great good perfect cool fine ok okay alright right sure yes yeah yep "
    "haan ji theek hai accha acha achha hmm hm uh um oh ah well and then for your the help it now "
    "really appreciate vaani madam maam sir जी हाँ हां ठीक है".split()
)
_SOFT_NO = ("no", "nope", "nothing", "nahi", "nahin", "na", "kuch nahi", "नहीं", "नही")  # only after idle_check


def closers(text: str, soft_no: bool = False) -> list[str] | None:
    """The close phrases of a closing turn, longest first at each place, or None when the turn does not close."""
    if "?" in text:
        return None
    plain = re.sub(r"\bthank you\b", "thanks", re.sub(r"['’`]", "", text.lower()))
    words = [w for w in re.split(r"[^\w\u0900-\u0963\u0966-\u097f]+", plain) if w]
    phrases = sorted((p.split() for p in (*_CLOSE, *(_SOFT_NO if soft_no else ()))), key=len, reverse=True)
    found, i = [], 0
    while i < len(words):
        p = next((p for p in phrases if words[i : i + len(p)] == p), None)
        if p is None:
            if words[i] not in _CLOSE_FILLER:
                return None
            i += 1
        else:
            found.append(" ".join(p))
            i += len(p)
    return found or None


def closing(text: str, soft_no: bool = False) -> bool:
    return closers(text, soft_no) is not None


# A plain due-date question is answered in code (QA polish round, 3 Dec): with Groq's daily tokens spent, the fallback
# LLM refused or searched the policies for "When is my home loan EMI due?" in 2 of 5 voice calls. Only a "when ...
# due" or "due date" question about an EMI, loan, bill or card; anything about fees, late or missed payments goes on.
_DUE = re.compile(
    r"\bwhen\b.{0,40}\b(?:emi|emis|bill|bills|installment|payment)\b.{0,20}\bdue\b"
    r"|\b(?:when|what)\b.{0,40}\bdue dates?\b",
    re.I,
)
_DUE_ABOUT = _words("emi", "emis", "loan", "loans", "bill", "bills", "card", "installment", "payment")
_DUE_NOT = _words("fee", "fees", "penalty", "interest", "late", "miss", "missed", "if", "happens", "charge", "charged")


def due_question(text: str) -> str | None:
    """credit_card, loan or all for a plain due-date question, else None (the LLM answers)."""
    if not _DUE.search(text) or not _DUE_ABOUT.search(text) or _DUE_NOT.search(text):
        return None
    card = re.search(r"\b(?:credit card|card bill|card|bill)\b", text, re.I)
    loan = re.search(r"\b(?:loan|emi|emis)\b", text, re.I)
    return "all" if bool(card) == bool(loan) else "credit_card" if card else "loan"


def dispute_cue(text: str) -> str | None:
    """duplicate, unrecognised or None: a plain dispute request that code can route without the LLM."""
    text = text.replace("’", "'")
    if READING.search(text) or QUESTION.search(text) or TOPIC.search(text) or not CHARGE.search(text):
        return None
    if UNRECOGNISED.search(text):
        return "unrecognised"
    if DUPLICATE.search(text):
        return "duplicate"
    return "other" if DISPUTE_WORDS.search(text) else None  # routed only when the caller names the merchant


def merchant_in(text: str, rows: list[dict]) -> str:
    """The merchant of the caller's spends whose first word the caller said ("Swiggy charged me twice"), or ""."""
    said = set(re.findall(r"[a-z0-9]+", text.lower()))
    for t in sorted(rows, key=lambda t: (t["at"], t["id"]), reverse=True):
        first = _norm(t["merchant"].split(" ")[0]) if t["merchant"] else ""
        if len(first) >= 3 and first in said:
            return t["merchant"]
    return ""


def guard(text: str) -> str | None:
    """injection, unsupported (money movement) or None, on a final transcript."""
    if any(p.search(text) for p in INJECTION):
        return "injection"
    return "unsupported" if MONEY.search(text) else None


def _parse_dob(text: str) -> str | None:
    """Return YYYY-MM-DD if it is a real date from 1900-01-01 to today, else None."""
    text = text.strip()
    if not _DOB.fullmatch(text):
        return None
    try:
        d = dt.date.fromisoformat(text)
    except ValueError:
        return None
    return text if dt.date(1900, 1, 1) <= d <= dt.date.today() else None


def _today() -> dt.date:
    return dt.datetime.now(IST).date()


def _ist_date(value) -> dt.date:
    """A timestamp or date from the bank's JSON, as an Asia/Kolkata date."""
    if isinstance(value, dt.datetime):
        return value.astimezone(IST).date() if value.tzinfo else value.date()
    if isinstance(value, dt.date):
        return value
    text = str(value)
    if len(text) == 10:
        return dt.date.fromisoformat(text)
    return _ist_date(dt.datetime.fromisoformat(text.replace("Z", "+00:00")))


def _money(x) -> str:
    """An amount for the handoff summary: commas, so no run of 5 digits."""
    return f"{abs(Decimal(str(x))):,.2f}"


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def event(name: str, **attrs) -> None:
    """A span event on the call's root span (voice.call)."""
    if telemetry.process_call_span is not None:
        telemetry.process_call_span.add_event(name, attrs)


class _Reply(Exception):  # noqa: N818 - control flow: a bank error already turned into its line
    def __init__(self, line: str):
        self.line = line


class Call:
    on_state_change: Callable[[State], Awaitable[None] | None] | None = None
    on_result: Callable[[dict], None] | None = None  # one small JSON for the call page (vba.result)

    def __init__(self, bank, call_id: str):
        self.bank = bank
        self.call_id = call_id
        self.state: State | None = None  # None until start() has run
        self.customer_id: int | None = None
        self.first_name: str | None = None
        self.language = "en"
        self.kyc_status = ""
        self.session: str | None = None
        self.resolved = False  # at least one intent finished ok (outcome "resolved")
        self.bank_error = False
        self.turn = 0  # caller turns heard so far (hear())
        self.finalised = 0  # speech-to-text finalises sent in quiet (main._finalise_in_quiet), for the logs
        self._dob_turn = -1  # the caller turn of the last bank verify: at most one per turn
        self._checking: str | None = None  # the date at the bank right now
        self._mismatched: dict[str, str] = {}  # date -> its reply: a date the bank refused is never sent again
        self._heard: list[str] = []  # caller turns since the last verify, so a date split across two turns parses
        self._handoff_line: str | None = None
        self.attempts_left: int | None = None  # unknown until the first verify
        # pending confirmation: ("dob", iso) | ("block", card, reason) | ("dispute", [txn, ...], reason)
        self.pending: tuple | None = None
        self._unclear = 0  # turns in a row with neither yes nor no while something is pending
        self.ask_line = ""  # the line that asked for the pending yes or no
        self.ask = None  # its speech handle (set by main when it is said), to know how much of it was played
        self._reasked = False  # asked again once already because a turn was only Vaani's own words
        self.aside: str | None = None  # a line to speak before the LLM answers this turn (a cancelled item)
        self.redact_texts: set[str] = set()  # caller turns holding date parts, heard while not verified
        self.redact_lines: set[str] = set()  # spoken lines that carry a heard date (mismatch, dob_confirm)
        self.faq_sources: str | None = None  # set by search_policy for the next text reply's grounding check
        self.faq_ids: tuple[str, ...] = ()
        self.faq_result: faq.Result | None = None  # the last search, for its span
        self.listed: list[dict] = []  # the transactions last read out, in order, for "dispute the second one"
        # spoken line -> the note the LLM sees instead: lines with merchant names or descriptions (spec 5, QA N3)
        # (the note, and the offset in the line where the first bank-supplied field starts: a reply cut short
        # before that offset carries no bank text)
        self.notes: dict[str, tuple[str, int]] = {}
        self.intents: list[str] = []  # intents asked about, in order
        self.done: list[str] = []  # result phrases for the handoff summary
        self.last: tuple[str, str] | None = None  # (intent, result) of the last tool, for its span
        self.failed = 0  # failed turns in a row
        self._failed_turn = -1
        self.offers = 0
        self.offered: str | None = None  # the reason of the last offer of a colleague
        self._offer_turn = -10
        self.handoff_reason: str | None = None
        self._spoken: list[str] = []  # line keys said since the last finish(), to judge the turn
        self._soft_offer_turn = -10  # the caller turn whose reply held a SOFT_OFFERS line
        self.end_reason: str | None = None  # set once Vaani is ending the call: nothing else is said after
        self.idle_strikes = 0  # away events since the last caller turn
        self.idle_asked = False  # idle_check was asked: the next turn may close with a bare "no"

    # --- plumbing ------------------------------------------------------------------------------------------

    @property
    def ended(self) -> bool:
        return self.state is State.UNKNOWN

    def _say(self, key: str, **fields) -> str:
        self._spoken.append(key)
        if key not in _PART:
            metrics.avoided.labels(_REASON[key]).inc()
        return LINES[key].format(**fields)

    def _offer(self, reason: str) -> None:
        self.offered, self._offer_turn = reason, self.turn

    def _offer_open(self, turn: int) -> bool:
        """An offer of a colleague (or a soft offer) awaits its answer in this caller turn."""
        hard = self.offered and turn == self._offer_turn + 1 and self.state is not State.HANDED_OFF
        return bool(hard) or turn == self._soft_offer_turn + 1

    def _end(self, reason: str) -> None:
        """Vaani ends the call after the line now said (main.hang_up). Only the reason is logged, never words."""
        if self.end_reason is not None:
            return
        self.end_reason = reason
        telemetry.log(log, logging.INFO, "call ending", reason=reason)
        event("call_ending", reason=reason)
        self._result({"kind": "call_end", "reason": reason})

    def on_away(self) -> str:
        """The caller was silent IDLE_AFTER_S while Vaani listened: the first time a nudge, the second time the end."""
        if self.idle_strikes >= 1:
            self._end("idle")
            line = self._say("end_now")
        else:
            self.idle_strikes = 1
            if self.pending is not None:
                line = self.ask_line
            elif self._offer_open(self.turn + 1):
                line = self._say("offer_again")
            elif self.state is State.UNVERIFIED:
                line = self._say("idle_dob")
            else:
                self.idle_asked = True
                line = self._say("idle_check")
        self._spoken = []  # not a caller turn: never counts in the next finish()
        return line

    def _result(self, payload: dict) -> None:
        if self.on_result:
            self.on_result(payload)

    def _intent(self, intent: str, result: str, phrase: str | None = None) -> None:
        metrics.intents.labels(intent, result).inc()
        telemetry.log(log, logging.INFO, "intent", intent=intent, result=result)
        if not self.intents or self.intents[-1] != intent:
            self.intents.append(intent)
        if phrase:
            self.done.append(phrase)
        self.last = (intent, result)
        self.resolved |= result == "ok"

    def guardrail(self, kind: str, by: str) -> None:
        metrics.guardrails.labels(kind, by).inc()
        event("guardrail", kind=kind, by=by)
        telemetry.log(log, logging.INFO, "guardrail", kind=kind, by=by)

    def _confirm(self, what: str, ans: str) -> None:
        event("confirm", what=what, answer=ans)
        telemetry.log(log, logging.INFO, "confirm", what=what, answer=ans)

    async def _set(self, new: State) -> None:
        old = self.state
        if new == old:
            return
        self.state = new
        telemetry.log(log, logging.INFO, "state change", **{"from": old, "to": new}, customer_id=self.customer_id)
        if self.on_state_change:
            result = self.on_state_change(new)
            if inspect.isawaitable(result):
                await result

    def outcome(self) -> str:
        """How the call ended, for metrics and the call ended log line. The first match wins."""
        if self.state is State.HANDED_OFF:
            return "handed_off"
        if self.resolved:
            return "resolved"
        if self.bank_error:
            return "bank_down"
        if self.state is State.LOCKED:
            return "locked"
        if self.state is State.UNKNOWN:
            return "unknown_caller"
        return "abandoned"

    def _down(self, err: BankError) -> str:
        self.bank_error = True
        telemetry.log(log, logging.WARNING, "core bank error", op=err.op, status=err.status)
        return self._say("bank_down")

    def finish(self, line: str, failed: bool | None = None) -> str:
        """Every line spoken in a caller turn passes here: a turn made only of failed lines (or an empty LLM
        reply, failed=True) counts toward the repeated-failure offer of a colleague, 2 in a row; any other line
        resets the count. Returns the line, with the offer added when it is due."""
        keys, self._spoken = self._spoken, []
        if SOFT_OFFERS.intersection(keys):
            self._soft_offer_turn = self.turn
        if failed is None:
            if not line:
                return line
            failed = bool(keys) and all(k in FAILED for k in keys)
        if not failed:
            if self._failed_turn != self.turn:
                self.failed = 0
            return line
        if self._failed_turn != self.turn:
            self._failed_turn = self.turn
            self.failed += 1
        if self.failed >= 2 and self._may_offer():
            self.offers += 1
            self._offer("repeated_failure")
            self.failed = 0
            return f"{line} {self._say('offer_human')}".strip()
        return line

    def llm_reply(self, text: str, second_pass: bool = False) -> str:
        """A text reply from the LLM, held until its stream ended: the grounding check when it is the second pass
        after search_policy (second_pass), the full-number filter, then the failed-turn count. Returns what to speak.

        Only a reply to the search's own output is checked against its sources, so a reply cut off by a barge-in
        can't leave them to judge an unrelated, later reply (a preemptive one runs before hear())."""
        sources = self.faq_sources if second_pass else None
        if second_pass:
            self.faq_sources = None
        if not text.strip():
            if sources is not None:
                self._faq_done(None)
                return self.finish(self._say("faq_unsure"))
            return self.finish("", failed=True)
        if sources is not None:
            checked = faq.grounded_answer(text, sources)
            self._faq_done(checked)
            if checked is None:
                return self.finish(self._say("faq_unsure"))
            text = checked
        if has_full_number(text):
            self.guardrail("number_redacted", "code")
            return self.finish(self._say("number_redacted"))
        return self.finish(text)

    def _faq_done(self, checked: str | None) -> None:
        if checked is None:
            self.guardrail("faq_ungrounded", "code")
            self._intent("faq", "none", "no policy match")
        else:
            self._intent("faq", "ok", f"policy answered from {','.join(self.faq_ids)}")

    def _may_offer(self) -> bool:
        return self.offers < MAX_OFFERS and self.turn - self._offer_turn > 2

    def _gate(self) -> str | None:
        """The line for a tool that needs a verified caller, when the caller isn't one."""
        if self.state is State.LOCKED:
            self._offer("locked")
            return self._say("still_locked")
        if self.state is State.HANDED_OFF and self._handoff_line:
            return self._handoff_line
        if self.state is not State.VERIFIED or self.session is None:
            return self._say("need_verify")
        return None

    async def _bank(self, fn, *args, ok_status=(), **kw):
        """A session route. A 401 goes back to UNVERIFIED with the reverify line; other errors speak bank_down.
        A status in ok_status is returned as the BankError instead."""
        try:
            return await fn(self.customer_id, self.session, *args, **kw)
        except BankError as err:
            if err.status in ok_status:
                return err
            if err.status == 401:
                self.session = None
                await self._set(State.UNVERIFIED)
                raise _Reply(self._say("reverify")) from None
            raise _Reply(self._down(err)) from None

    # --- start and the date of birth ----------------------------------------------------------------------

    async def start(self, phone: str | None) -> str:
        if not phone:
            await self._set(State.UNKNOWN)
            return self._say("unknown_caller")
        try:
            who = await self.bank.lookup(phone)
        except BankError as err:
            await self._set(State.UNKNOWN)
            return self._say("unknown_caller") if err.status == 404 else self._down(err)
        self.customer_id = who["customer_id"]
        self.first_name = who["first_name"]
        self.language = who.get("language") or "en"
        self.kyc_status = who.get("kyc_status") or ""
        if who["status"] == "active":
            await self._set(State.UNVERIFIED)
            line = self._say("greeting", first_name=self.first_name)
        else:
            await self._set(State.LOCKED)
            self._offer("locked")
            line = self._say("greeting_locked", first_name=self.first_name)
        self._spoken = []  # the greeting is not a caller turn: it never counts for or against a failed turn
        return line

    def _ask(self, pending: tuple, line: str) -> str:
        self.pending, self._unclear = pending, 0
        self.ask_line, self.ask, self._reasked = line, None, False
        return line

    async def hear(self, text: str, heard: str | None = None) -> str | None:
        """A caller's final transcript, before the LLM: the date path while UNVERIFIED, then a pending yes or no.
        heard: how much of the pending question was played ("" none of it), or None when not known.

        Returns the line to speak ("" for nothing), or None when the LLM should answer.
        """
        self.turn += 1
        self.idle_strikes = 0
        idle, self.idle_asked = self.idle_asked, False
        self.aside = None
        self.faq_sources = None  # a search answered (or abandoned) in an earlier turn
        if self.offered and self.turn == self._offer_turn + 1 and answer(text) == "no":
            self.failed = 0  # a declined offer resets the failure count; the LLM still answers
        if (
            self.pending is not None
            and heard == ""
            and (self.pending[0] != "dob" or dates.parse(text)[0] in (None, self.pending[1]))
        ):  # the caller spoke before any of the question was played: never a yes to it
            self._confirm(self.pending[0], "early")
            return self.ask_line  # asked again, nothing spent
        if self.state is State.UNVERIFIED:
            line = await self._hear_date(text)
            if line is not None:
                return line
        if self.pending is not None:
            return await self._hear_answer(text)
        if idle:  # the reply to idle_check; her own question can come back through the microphone
            rest = unecho(text, LINES["idle_check"], asking=set())
            if closing(rest, soft_no=True):
                self._end("caller_closed")
                return self._say("goodbye")
            # a bare assent only: no action echo, so "yes, block my card" goes on to the LLM
            return self._say("idle_yes") if _assent(rest, weak_is_yes=True, action="") == "yes" else None
        found = closers(text)
        if found and (not self._offer_open(self.turn) or HARD.intersection(found)):
            self._end("caller_closed")
            return self._say("goodbye")
        return None

    async def _hear_date(self, text: str) -> str | None:
        self._heard = [*self._heard[-1:], text]
        dob, parts = dates.parse(text)
        joined = False
        if dob is None and len(self._heard) == 2:  # "first of January" ... "two thousand"
            dob, both = dates.parse(" ".join(self._heard))
            parts, joined = parts or both, dob is not None
        if parts or dob:
            self.redact_texts.add(text)
        # which parts of a date were heard, never the words: enough to see why a turn went to the LLM
        telemetry.log(
            log, logging.INFO, "date heard", parts=",".join(sorted(parts)), complete=dob is not None, joined=joined
        )
        if dob is not None:
            if self.pending and self.pending[0] == "dob":
                if dob == self.pending[1]:  # the same date said again reads as a yes ...
                    if answer(text) == "no" or dates.parse(unecho(text, self.ask_line))[0] != dob:
                        # ... unless the turn refuses ("... I cannot confirm that"), or the date was only her own
                        # read-back coming back through the caller's microphone: judged as any other answer
                        return await self._hear_answer(text)
                    return await self._hear_answer("yes")
                self.pending, self._unclear = None, 0  # a different date replaces the pending one, no attempt
            return await self.verify_dob(dob)
        if not parts:
            return None
        return self._say("dob_year" if parts == {"day", "month"} else "dob_partial")

    async def verify_dob(self, date_of_birth: str, confirmed: bool = False) -> str:
        if self.state is State.LOCKED:
            self._offer("locked")
            return self._say("still_locked")
        if self.state is State.HANDED_OFF and self._handoff_line:
            return self._handoff_line
        if self.state is not State.UNVERIFIED:  # every tool is declared in every state; the gate is here
            return self._say("verified" if self.state is State.VERIFIED else "need_verify", first_name=self.first_name)
        dob = _parse_dob(date_of_birth)
        if dob is None:
            metrics.auth_attempts.labels("invalid").inc()
            telemetry.log(log, logging.INFO, "verify", outcome="invalid", customer_id=self.customer_id)
            return self._say("dob_unclear")
        if dob in self._mismatched:  # the same date again (or one utterance split in two): no second attempt
            telemetry.log(log, logging.INFO, "verify", outcome="repeat", customer_id=self.customer_id)
            self._spoken.append("mismatch")
            return self._mismatched[dob]
        if self._dob_turn == self.turn or dob == self._checking:  # same turn, or this date is at the bank now
            telemetry.log(log, logging.INFO, "verify", outcome="same_turn", customer_id=self.customer_id)
            return ""
        if not confirmed and self.attempts_left is not None and self.attempts_left <= CONFIRM_FROM_LEFT:
            # this date could cost the last attempts: read it back and send it only on a yes (M8)
            self._heard = []  # the next turn's "no" must not join this date and read as the same date again
            line = self._say("dob_confirm", heard_date=heard_date_words(dob))
            self.redact_lines.add(line)
            return self._ask(("dob", dob), line)
        self._dob_turn, self._checking = self.turn, dob  # before the await: a concurrent call sees them
        self._heard = []
        try:
            r = await self.bank.verify(self.customer_id, dob)
        except BankError as err:
            return self._down(err)
        finally:
            self._checking = None
        left = r["attempts_left"]
        self.attempts_left = left
        if r["verified"]:
            outcome, line = "ok", "verified"
            self.session = r.get("session")
            await self._set(State.VERIFIED)
        elif r["locked"]:
            outcome, line = "locked", "locked"
            await self._set(State.LOCKED)
            self._offer("locked")
        else:
            outcome, line = "mismatch", "mismatch"
        metrics.auth_attempts.labels(outcome).inc()
        telemetry.log(log, logging.INFO, "verify", outcome=outcome, attempts_left=left, customer_id=self.customer_id)
        reply = self._say(
            line, first_name=self.first_name, attempts=attempts_phrase(left), heard_date=heard_date_words(dob)
        )
        if outcome == "ok":
            self._result({"kind": "verified"})
            if self.kyc_status == "expired":
                reply = f"{reply} {self._say('kyc_due')}"
        if outcome == "mismatch":
            self._mismatched[dob] = reply
            self.redact_lines.add(reply)
        return reply

    # --- pending confirmations -----------------------------------------------------------------------------

    async def _hear_answer(self, text: str) -> str | None:
        what = self.pending[0]

        def judge(t: str) -> str | None:
            return answer(t) if what == "dob" else write_answer(t, what)

        # Her own words are never the yes (QA polish round): a leading echo of the question is taken off before the
        # gate, matched against the whole line (the played text livekit reports is an estimate and can trail the
        # echo). A refusal or a "?" anywhere in the turn still wins, so taking words off never undoes a no; the run
        # never takes a question word; and a dispute on several spends keeps every word ("Quickgems, yes").
        ans = judge(text)
        if ans != "no" and "?" not in text and not (what == "dispute" and len(self.pending[1]) > 1):
            rest = unecho(text, self.ask_line)
            if not rest.strip(" .,!?"):  # only her own words came back
                if not self._reasked:
                    self._reasked = True
                    self._confirm(what, "echo")
                    return self.ask_line  # asked again, once
                ans = None
            else:
                ans = judge(rest)
        if ans is None:
            self._confirm(what, "unclear")
            if self._unclear == 0:
                self._unclear = 1
                return self._say("confirm_again")
            self.aside = self._cancel()  # the second unclear turn: cancelled, and the LLM answers the turn
            return None
        self._confirm(what, ans)
        if ans == "no":
            return self._cancel()
        pending, self.pending, self._unclear = self.pending, None, 0
        try:
            if what == "dob":
                return await self.verify_dob(pending[1], confirmed=True)
            if what == "block":
                return await self._block(pending[1], pending[2])
            return await self._dispute(pending[1], pending[2])
        except _Reply as r:
            self._intent("card_block" if what == "block" else "dispute", "error")
            return r.line

    def _cancel(self) -> str:
        pending, self.pending, self._unclear = self.pending, None, 0
        what = pending[0]
        if what == "dob":
            metrics.auth_attempts.labels("readback_no").inc()
            return self._say("dob_retry")
        if what == "block":
            self._intent("card_block", "cancelled", "card block declined")
            return self._say("card_kept")
        self._intent("dispute", "cancelled", "dispute declined")
        return self._say("dispute_cancelled")

    def pending_text(self) -> str:
        if self.pending is None:
            return "nothing"
        what = self.pending[0]
        if what == "dob":
            return "date of birth read-back awaiting confirmation"
        if what == "block":
            return f"block of card ending {self.pending[1]['last4']} awaiting confirmation"
        items = ", ".join(f"{t['merchant']} {_money(t['amount'])}" for t in self.pending[1])
        return f"dispute on {items} awaiting confirmation"

    # --- intents -------------------------------------------------------------------------------------------

    async def balance(self) -> str:
        if (line := self._gate()) is not None:
            return line
        try:
            accounts = await self._bank(self.bank.accounts)
        except _Reply as r:
            self._intent("balance", "error")
            return r.line
        line = balance_line(accounts)
        self._spoken.append("balance_one")
        metrics.avoided.labels("balance").inc()
        self._intent("balance", "ok", "balance read")
        return line

    async def transactions(self, source: str = "account") -> str:
        if (line := self._gate()) is not None:
            return line
        today = _today()
        try:
            if source == "credit_card":
                cards = [c for c in await self._bank(self.bank.cards) if c["kind"] == "credit"]
                cards = [c for c in cards if c["status"] != "expired"]
                if not cards:
                    self._intent("transactions", "none")
                    return self._say("tx_no_card")
                card = min(cards, key=lambda c: c["id"])
                rows = await self._bank(self.bank.transactions, card_id=card["id"])
                intro = ("tx_intro_card", {"last4": digits_in_words(card["last4"])})
            else:
                account = min(await self._bank(self.bank.accounts), key=lambda a: a["id"])
                rows = await self._bank(self.bank.transactions, account_id=account["id"])
                kind = ("joint " if account.get("joint") else "") + account["kind"]
                intro = ("tx_intro", {"kind": kind, "last4": digits_in_words(account["account_last4"])})
        except _Reply as r:
            self._intent("transactions", "error")
            return r.line
        rows = rows[:5]
        if not rows:
            self._intent("transactions", "none")
            return self._say("tx_none")
        parts = [self._say(intro[0], count=number_words(len(rows)), **intro[1])]
        for t in rows:
            day = tx_day(_ist_date(t["posted_at"]), today)
            parts.append(
                self._say(
                    "tx_item",
                    day=day[:1].upper() + day[1:],
                    merchant=merchant_name(t["description"]),
                    amount=rupees_in_words(abs(t["amount"])),
                    direction="paid" if t["amount"] < 0 else "received",
                )
            )
        self._intent("transactions", "ok", "recent transactions read")
        self.listed = [
            {**t, "merchant": merchant_name(t["description"]), "at": dt.datetime.fromisoformat(str(t["posted_at"]))}
            for t in rows
        ]
        line = " ".join(parts)
        # merchants and descriptions are bank text: the LLM's copy of the history gets this note instead (N3)
        self._note(line, f"[read out the caller's last {number_words(len(rows))} transactions]", self.listed)
        return line

    async def block_card(self, card: str = "any", last4: str | None = None, reason: str = "lost") -> str:
        """Sets the pending block and asks for a yes; never calls the bank's block route."""
        if (line := self._gate()) is not None:
            return line
        try:
            cards = await self._bank(self.bank.cards)
        except _Reply as r:
            self._intent("card_block", "error")
            return r.line
        last4 = re.sub(r"\D", "", last4 or "")[-4:]
        match = [c for c in cards if not last4 or c["last4"] == last4]
        match = [c for c in match if card not in ("debit", "credit") or c["kind"] == card]
        active = [c for c in match if c["status"] == "active"]
        if not active:
            blocked = [c for c in match if c["status"] == "blocked"]
            if blocked:
                c = max(blocked, key=lambda c: str(c.get("blocked_at") or ""))
                self._intent("card_block", "ok", f"card ending {c['last4']} already blocked")
                return self._already_blocked(c["kind"], c["last4"], c.get("blocked_at"))
            self._intent("card_block", "none")
            return self._say("card_none")
        if len(active) > 1:
            listed = [f"a {c['kind']} card ending {digits_in_words(c['last4'])}" for c in active]
            cards_list = ", ".join(listed[:-1]) + f" and {listed[-1]}"
            return self._say("card_which", cards_list=cards_list)
        c = active[0]
        line = self._say("card_confirm", kind=c["kind"], last4=digits_in_words(c["last4"]))
        return self._ask(("block", c, reason if reason in _BLOCK_REASONS else "lost"), line)

    def _already_blocked(self, kind: str, last4: str, blocked_at) -> str:
        when = date_words(_ist_date(blocked_at), _today()) if blocked_at else "earlier"
        return self._say("card_already_blocked", kind=kind, last4=digits_in_words(last4), date=when)

    async def _block(self, card: dict, reason: str) -> str:
        r = await self._bank(self.bank.block, card["id"], reason, ok_status=(409,))
        words = digits_in_words(card["last4"])
        if isinstance(r, BankError):
            self._intent("card_block", "error")
            return self._say("card_expired", kind=card["kind"], last4=words)
        self._result({"kind": "card_blocked", "card": card["kind"], "last4": card["last4"]})
        if r.get("already_blocked"):
            self._intent("card_block", "ok", f"card ending {card['last4']} already blocked")
            return self._already_blocked(card["kind"], card["last4"], r.get("blocked_at"))
        self._intent("card_block", "ok", f"card ending {card['last4']} blocked")
        fee = "card_replacement_fee" if reason in ("lost", "stolen") else "card_replacement_free"
        return f"{self._say('card_blocked', kind=card['kind'], last4=words)} {self._say(fee)}"

    async def _debits(self) -> list[dict]:
        """The last 50 debits of every account and credit card the customer holds, each with its merchant."""
        rows: dict[int, dict] = {}
        for a in await self._bank(self.bank.accounts):
            for t in await self._bank(self.bank.transactions, account_id=a["id"]):
                rows[t["id"]] = t
        for c in await self._bank(self.bank.cards):
            if c["kind"] == "credit":
                for t in await self._bank(self.bank.transactions, card_id=c["id"]):
                    rows[t["id"]] = t
        return [
            {**t, "merchant": merchant_name(t["description"]), "at": dt.datetime.fromisoformat(str(t["posted_at"]))}
            for t in rows.values()
            if t["amount"] < 0
        ]

    async def raise_dispute(self, merchant: str | None = "", reason: str = "other") -> str:
        """Finds the spend(s), sets the pending dispute and asks for a yes; never calls the tickets route."""
        if (line := self._gate()) is not None:
            return line
        try:
            rows = await self._debits()
        except _Reply as r:
            self._intent("dispute", "error")
            return r.line
        found = candidates(rows, (merchant or "")[:40], reason)  # a model may send null for "no merchant"
        if not found:
            self._intent("dispute", "none")
            return self._say("dispute_none")
        return self._ask_dispute(found, reason)

    async def route(self, text: str) -> str | None:
        """A plain due-date question or dispute request from a verified caller, handled in code: the due dates are read
        out; for a dispute the spend(s) are found the way raise_dispute does and a yes is asked for. None (the LLM
        answers) when nothing matches or anything is pending."""
        if self.state is not State.VERIFIED or self.session is None or self.pending is not None:
            return None
        if (which := due_question(text)) is not None:
            telemetry.log(log, logging.INFO, "due dates routed", which=which)
            return await self.due_dates(which)
        picked = self._picked(text)
        if picked is not None:
            telemetry.log(log, logging.INFO, "dispute routed", reason="position", spends=1)
            self.last = ("dispute", "pending")
            return self._ask_dispute([picked], "unrecognised" if UNRECOGNISED.search(text) else "other")
        reason = dispute_cue(text)
        if reason is None:
            return None
        try:
            rows = await self._debits()
        except _Reply as r:
            self._intent("dispute", "error")
            return r.line
        found = candidates(rows, merchant_in(text, rows), reason) or candidates(rows, "", reason)
        if not found:
            return None
        telemetry.log(log, logging.INFO, "dispute routed", reason=reason, spends=len(found))
        self.last = ("dispute", "pending")
        return self._ask_dispute(found, reason)

    def _note(self, line: str, note: str, rows: list[dict]) -> None:
        """Register a spoken line that carries merchant names, with the offset of the first one (0 if not found:
        fail closed, any fragment of the line is then redacted)."""
        at = [line.find(t["merchant"]) for t in rows if t.get("merchant")]
        at = [i for i in at if i >= 0]
        self.notes[line] = (note, min(at) if len(at) == len([t for t in rows if t.get("merchant")]) and at else 0)

    def _picked(self, text: str) -> dict | None:
        """A follow-up such as "dispute the second one": the spend at that place in the list Vaani last read out
        (decided by the orchestrator, 2 Dec), so the LLM never needs a merchant name. Only a debit can be disputed."""
        text = text.replace("’", "'")
        m = _POSITION.search(text)
        if not self.listed or m is None or not ASK_DISPUTE.search(text):
            return None
        if READING.search(text) or QUESTION.search(text) or TOPIC.search(text):  # the same bar as dispute_cue
            return None
        i = POSITION[m.group(1).lower()]
        if i >= len(self.listed):
            return None
        row = self.listed[i]
        return row if row["amount"] < 0 else None

    def _ask_dispute(self, found: list[dict], reason: str) -> str:
        if len(found) == 1:
            t = found[0]
            line = self._say(
                "dispute_confirm",
                merchant=t["merchant"],
                amount=rupees_in_words(abs(t["amount"])),
                day=date_words(_ist_date(t["posted_at"]), _today()),
            )
        else:
            items = "; ".join(f"{t['merchant']}, {rupees_in_words(abs(t['amount']))}" for t in found)
            line = self._say("dispute_confirm_many", count=number_words(len(found)), items=items)
        n = len(found)
        self._note(
            line, f"[asked the caller to confirm a dispute on {number_words(n)} spend{'s' if n > 1 else ''}]", found
        )
        return self._ask(("dispute", found, reason), line)

    async def _dispute(self, found: list[dict], reason: str) -> str:
        new, existing = [], []
        for t in found:
            day = _ist_date(t["posted_at"]).isoformat()
            summary = f"{reason}: {t['merchant']} {abs(t['amount']):.2f} on {day}"
            r = await self._bank(self.bank.dispute, t["id"], summary)
            (existing if r.get("duplicate") else new).append(r["ticket_no"])
            self._result({"kind": "ticket", "purpose": "dispute", "ticket_no": r["ticket_no"]})
            self.done.append(f"dispute {r['ticket_no']} raised on {t['merchant']} {_money(t['amount'])}")
        self._intent("dispute", "ok")
        parts = []
        if len(new) == 1:
            parts.append(self._say("dispute_raised", ref=digits_in_words(new[0][-4:])))
        elif new:
            parts.append(self._say("dispute_raised_many", count=number_words(len(new)), refs=refs_words(new)))
        for ticket_no in existing:
            parts.append(self._say("dispute_exists", ref=digits_in_words(ticket_no[-4:])))
        if reason == "unrecognised":
            parts.append(self._say("dispute_offer_block"))
        return " ".join(parts)

    async def due_dates(self, which: str = "all") -> str:
        if (line := self._gate()) is not None:
            return line
        today = _today()
        parts = []
        try:
            if which in ("credit_card", "all"):
                for c in await self._bank(self.bank.cards):
                    if c["kind"] != "credit" or c["status"] == "expired" or not c.get("due_date"):
                        continue
                    due = _ist_date(c["due_date"])
                    parts.append(
                        self._say(
                            "card_due_past" if due < today else "card_due",
                            last4=digits_in_words(c["last4"]),
                            outstanding=rupees_in_words(c["outstanding"] or 0),
                            min_due=rupees_in_words(c["min_due"] or 0),
                            date=date_words(due, today),
                            relative=relative_day(due, today),
                        )
                    )
            if which in ("loan", "all"):
                for loan in await self._bank(self.bank.loans):
                    if loan["status"] != "active" or not loan.get("next_due_on"):
                        continue
                    due = _ist_date(loan["next_due_on"])
                    parts.append(
                        self._say(
                            "loan_due_past" if due < today else "loan_due",
                            kind=loan["kind"],
                            emi=rupees_in_words(loan["emi"]),
                            date=date_words(due, today),
                            relative=relative_day(due, today),
                        )
                    )
                    n = loan.get("overdue_emis") or 0
                    if n == 1:
                        parts.append(self._say("loan_overdue_one"))
                    elif n > 1:
                        parts.append(self._say("loan_overdue", count=number_words(n).capitalize()))
        except _Reply as r:
            self._intent("due_dates", "error")
            return r.line
        if not parts:
            self._intent("due_dates", "none")
            return self._say("due_none")
        self._intent("due_dates", "ok", "due dates read")
        return " ".join(parts)

    def search_policy(self, query: str) -> tuple[str | None, str | None]:
        """(line to speak, text for the LLM). A hit returns the sources for a second LLM pass; a miss speaks
        faq_none and returns no text, so there is no second pass."""
        r = self.faq_result = faq.search(query or "")
        telemetry.log(
            log, logging.INFO, "faq", source=",".join(r.ids), score=f"{r.score:.2f}", hit="true" if r.hit else "false"
        )
        if not r.hit:
            self._intent("faq", "none", "no policy match")
            return self._say("faq_none"), None
        self.faq_sources, self.faq_ids = r.sources_text, r.ids
        self._result({"kind": "source", "source": r.ids[0], "title": r.title})
        self.last = ("faq", "pending")
        return None, r.prompt

    def decline(self, kind: str) -> str:
        kind = kind if kind in _DECLINES else "off_topic"
        self.guardrail(kind, "llm")
        return self._say(f"decline_{kind}")

    def screen(self, text: str) -> str | None:
        """Code-first checks after hear() (3.11): injection and money movement, then a frustration cue.
        Returns the line to speak instead of an LLM reply, or None."""
        kind = guard(text)
        if kind is not None:
            self.guardrail(kind, "code")
            return self._say("decline_injection" if kind == "injection" else "decline_unsupported")
        if FRUSTRATION.search(text) and self.state is not State.HANDED_OFF and self._may_offer():
            self.offers += 1
            self._offer("frustration")
            return self._say("offer_human")
        return None

    async def abuse(self, text: str) -> str | None:
        """Frustration after both offers of a colleague (or after a handoff): the handoff, then the end."""
        if not FRUSTRATION.search(text) or self.end_reason is not None:
            return None
        if self.state not in (State.UNVERIFIED, State.VERIFIED, State.LOCKED, State.HANDED_OFF):
            return None
        if self.offers < MAX_OFFERS and self.state is not State.HANDED_OFF:
            return None
        self.offered = None  # request_human takes the reason frustration, not a stale offer's
        line = await self.request_human("frustration")
        self._end("abuse")
        return f"{line} {self._say('end_now')}"

    def summary(self, reason: str) -> str:
        identity = {State.VERIFIED: "verified", State.LOCKED: "locked"}.get(self.state, "not verified")
        text = (
            f"Handoff reason: {reason}. Identity: {identity}. Language: {self.language}. "
            f"Asked about: {', '.join(self.intents) or 'nothing yet'}. "
            f"Done on this call: {'; '.join(self.done) or 'nothing'}. Still open: {self.pending_text()}. "
            f"Failed turns: {self.failed}."
        )
        # never 5 or more digits in a row outside a ticket number (no date of birth, phone or account number)
        text = re.sub(r"(?<![-\d])\d{5,}", lambda m: "#" * len(m.group()), text)
        return text[:2000]

    async def request_human(self, reason: str = "caller_request") -> str:
        if self.state is State.HANDED_OFF and self._handoff_line:
            return self._handoff_line  # asked again: the same reference, no second ticket
        if self.state not in (State.UNVERIFIED, State.VERIFIED, State.LOCKED):
            return self._say("bank_down")
        if self.offered and self.turn == self._offer_turn + 1:
            why = self.offered
        else:
            why = "frustration" if reason == "frustration" else "request"
        try:
            ticket = await self.bank.handoff(self.customer_id, self.summary(why))
        except BankError as err:
            self._intent("handoff", "error")
            return self._down(err)
        self.handoff_reason = why
        metrics.handoffs.labels(why).inc()
        event("handoff", reason=why)
        telemetry.log(log, logging.INFO, "handoff", reason=why)
        self._intent("handoff", "ok")
        self.pending = None
        await self._set(State.HANDED_OFF)
        self._result({"kind": "ticket", "purpose": "handoff", "ticket_no": ticket["ticket_no"]})
        self._handoff_line = self._say("handoff", ref_last4=digits_in_words(ticket["ticket_no"][-4:]))
        return self._handoff_line


_BLOCK_REASONS = ("lost", "stolen", "damaged", "suspicious")
_DECLINES = ("advice", "off_topic", "unsupported", "injection")


def candidates(rows: list[dict], merchant: str, reason: str) -> list[dict]:
    """The spend(s) a dispute is about (3.5). rows are debits with "merchant" and "at" (a datetime)."""
    want = _norm(merchant)
    match = [t for t in rows if want in _norm(t["merchant"])] if want else rows
    newest = sorted(match, key=lambda t: (t["at"], t["id"]), reverse=True)
    if reason == "duplicate":
        pairs = [
            b
            for a in match
            for b in match
            if b["id"] > a["id"]
            and _norm(a["merchant"]) == _norm(b["merchant"])
            and a["amount"] == b["amount"]
            and abs(b["at"] - a["at"]) <= dt.timedelta(hours=24)
        ]
        if pairs:
            return [max(pairs, key=lambda t: t["id"])]
    if reason == "unrecognised":
        # the flagged spends, at most 3, newest first; with a merchant (one the caller named), the flagged ones
        # among its spends. The LLM never sees merchant names (spec 5), so it can only pass one the caller said
        flagged = [t for t in newest if t.get("suspicious")][:3]
        if flagged or not want:
            return flagged
    return newest[:1] if want else []
