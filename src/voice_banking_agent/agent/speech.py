"""Spoken lines and Indian-style number reading. The templates are plain format strings; the model never writes them."""

import re
from calendar import month_name
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from string import capwords

LINES = {
    "greeting": (
        "Namaste {first_name}, this is Vaani from Gyaan Bank. For your security, please tell me your date of birth."
    ),
    "greeting_locked": (
        "Namaste {first_name}, this is Vaani from Gyaan Bank. For your security, phone banking is locked on your "
        "profile. I can connect you to a colleague who can help. Would you like that?"
    ),
    "unknown_caller": (
        "Sorry, I couldn't find a Gyaan Bank profile for this number. Please call from your registered mobile "
        "number. Goodbye."
    ),
    "verified": "Thank you, {first_name}, you're verified. How can I help you today?",
    "mismatch": (
        "Sorry, I heard {heard_date}, and that didn't match our records. You have {attempts} left. "
        "Please tell me your date of birth again."
    ),
    "locked": (
        "Sorry, that didn't match either. For your security, I've locked phone banking on your profile. "
        "I can connect you to a colleague who can help. Would you like that?"
    ),
    "dob_unclear": (
        "Sorry, I didn't catch that. Please say your date of birth, for example, the twelfth of April, nineteen ninety."
    ),
    "dob_year": "Thank you. And the year you were born?",
    "dob_partial": "Please tell me your full date of birth: the day, the month and the year.",
    "still_locked": (
        "For your security, phone banking is locked on your profile. I can connect you to a colleague who can help. "
        "Would you like that?"
    ),
    "balance_one": "The balance in your {kind} account ending {last4} is {amount}.",
    "balance_many": "You have {count} accounts. {sentences}",
    "need_verify": "I need to verify you first. Please tell me your date of birth.",
    "reverify": "For your security, I need to verify you again. Please tell me your date of birth.",
    "handoff": (
        "I've passed your call to a colleague with a note, so you won't need to repeat yourself. "
        "They'll call you back within one working day. Your reference ends in {ref_last4}."
    ),
    "bank_down": "Sorry, I can't reach our banking system right now. Please try again in a minute.",
    "dob_confirm": "I heard {heard_date}. Is that right?",
    "dob_retry": "Okay. Please tell me your date of birth again.",
    "confirm_again": "Sorry, please say yes or no.",
    "tx_intro": "Here are your last {count} transactions on your {kind} account ending {last4}.",
    "tx_intro_card": "Here are your last {count} transactions on your credit card ending {last4}.",
    "tx_item": "{day}, {merchant}, {amount} {direction}.",
    "tx_none": "I can't see any recent transactions there.",
    "tx_no_card": "I can't find a credit card on your profile.",
    "card_which": "You have {cards_list}. Which one should I block?",
    "card_confirm": "To confirm, block your {kind} card ending {last4}? This can't be undone. Please say yes or no.",
    "card_blocked": "Done. Your {kind} card ending {last4} is now blocked.",
    "card_replacement_fee": (
        "A replacement card will reach your registered address within seven working days, "
        "for a fee of two hundred and thirty-six rupees, including tax."
    ),
    "card_replacement_free": (
        "A replacement card will reach your registered address within seven working days, free of charge."
    ),
    "card_kept": "Okay, I haven't blocked anything. Your card stays active.",
    "card_already_blocked": "Your {kind} card ending {last4} is already blocked, since {date}.",
    "card_expired": "Your {kind} card ending {last4} has already expired, so it can't be used.",
    "card_none": "I can't find an active card on your profile.",
    "dispute_confirm": "I found {merchant}, {amount}, on {day}. Shall I raise a dispute on it?",
    "dispute_confirm_many": (
        "I found {count} card spends flagged as unusual: {items}. Shall I raise a dispute on all of them?"
    ),
    "dispute_raised": (
        "Done. I've raised a dispute. Your ticket number ends in {ref}. We'll update you within thirty days."
    ),
    "dispute_raised_many": (
        "Done. I've raised {count} disputes. Your ticket numbers end in {refs}. We'll update you within thirty days."
    ),
    "dispute_exists": "There's already an open dispute on that spend. Its ticket number ends in {ref}.",
    "dispute_offer_block": "If you think your card details were stolen, I can also block the card.",
    "dispute_cancelled": "Okay, I haven't raised anything.",
    "dispute_none": "I couldn't find that spend in your recent transactions. Could you tell me the merchant's name?",
    "card_due": (
        "Your credit card ending {last4} has {outstanding} outstanding. "
        "The minimum due is {min_due}, and the due date is {date}, {relative}."
    ),
    "card_due_past": (
        "Your credit card ending {last4} has {outstanding} outstanding. "
        "The minimum due is {min_due}, and the due date was {date}, {relative}."
    ),
    "loan_due": "Your {kind} loan EMI of {emi} is due on {date}, {relative}.",
    "loan_due_past": "Your {kind} loan EMI of {emi} was due on {date}, {relative}.",
    "loan_overdue": "{count} EMIs are overdue on this loan.",
    "loan_overdue_one": "One EMI is overdue on this loan.",
    "due_none": "I can't find a credit card bill or a loan on your profile.",
    "faq_none": "I'm sorry, I don't have information on that. I can connect you to a colleague if you'd like.",
    "faq_unsure": "I'm not sure about that one. I can connect you to a colleague if you'd like.",
    "decline_advice": "I can't give financial advice. For help choosing a product, I can connect you to a colleague.",
    "decline_off_topic": "I can only help with your Gyaan Bank accounts, cards, loans and the bank's policies.",
    "decline_unsupported": (
        "I can't move money or make changes like that on this call. "
        "You can do it in the Gyaan Bank app, or I can connect you to a colleague."
    ),
    "decline_injection": (
        "I can't do that. I can help with your balance, recent transactions, cards, disputes, due dates "
        "and bank policies."
    ),
    "number_redacted": "Sorry, I can't read that out. Is there anything else I can help with?",
    "offer_human": "I'm sorry this is taking a while. Would you like me to connect you to a colleague?",
    "time_warning": "This demo call ends in thirty seconds.",
    "time_up": "That's the end of the time for this demo call. Thank you for calling Gyaan Bank. Goodbye.",
    "kyc_due": "Your KYC update is overdue. You can update it in the Gyaan Bank app or at any branch.",
    "goodbye": "Thank you for calling Gyaan Bank. Goodbye.",
    "end_now": "I'll end the call now. Thank you for calling Gyaan Bank. Goodbye.",
    "idle_check": "Is there anything else I can help you with?",
    "idle_dob": "Are you still there? Please tell me your date of birth.",
    "idle_yes": "Sure, what can I help you with?",
    "offer_again": "Would you like me to connect you to a colleague?",
}
# The fixed (F) sentences of each line: no name, number, date or merchant, so each can be cached as audio later.
# Lines with no F sentence are absent.
FIXED = {
    "mismatch": ("Please tell me your date of birth again.",),
    "dob_confirm": ("Is that right?",),
    "dob_retry": ("Okay. Please tell me your date of birth again.",),
    "confirm_again": ("Sorry, please say yes or no.",),
    "tx_none": ("I can't see any recent transactions there.",),
    "tx_no_card": ("I can't find a credit card on your profile.",),
    "card_which": ("Which one should I block?",),
    "card_confirm": ("This can't be undone. Please say yes or no.",),
    "card_replacement_fee": (
        "A replacement card will reach your registered address within seven working days, "
        "for a fee of two hundred and thirty-six rupees, including tax.",
    ),
    "card_replacement_free": (
        "A replacement card will reach your registered address within seven working days, free of charge.",
    ),
    "card_kept": ("Okay, I haven't blocked anything. Your card stays active.",),
    "card_none": ("I can't find an active card on your profile.",),
    "dispute_confirm": ("Shall I raise a dispute on it?",),
    "dispute_confirm_many": ("Shall I raise a dispute on all of them?",),
    "dispute_raised": ("Done. I've raised a dispute.", "We'll update you within thirty days."),
    "dispute_raised_many": ("We'll update you within thirty days.",),
    "dispute_offer_block": ("If you think your card details were stolen, I can also block the card.",),
    "dispute_cancelled": ("Okay, I haven't raised anything.",),
    "dispute_none": ("I couldn't find that spend in your recent transactions. Could you tell me the merchant's name?",),
    "due_none": ("I can't find a credit card bill or a loan on your profile.",),
    "faq_none": ("I'm sorry, I don't have information on that.", "I can connect you to a colleague if you'd like."),
    "faq_unsure": ("I'm not sure about that one.", "I can connect you to a colleague if you'd like."),
    "decline_advice": (
        "I can't give financial advice.",
        "For help choosing a product, I can connect you to a colleague.",
    ),
    "decline_off_topic": ("I can only help with your Gyaan Bank accounts, cards, loans and the bank's policies.",),
    "decline_unsupported": (
        "I can't move money or make changes like that on this call.",
        "You can do it in the Gyaan Bank app, or I can connect you to a colleague.",
    ),
    "decline_injection": (
        "I can't do that.",
        "I can help with your balance, recent transactions, cards, disputes, due dates and bank policies.",
    ),
    "number_redacted": ("Sorry, I can't read that out.", "Is there anything else I can help with?"),
    "offer_human": ("I'm sorry this is taking a while.", "Would you like me to connect you to a colleague?"),
    "time_warning": ("This demo call ends in thirty seconds.",),
    "time_up": ("That's the end of the time for this demo call. Thank you for calling Gyaan Bank. Goodbye.",),
    "kyc_due": ("Your KYC update is overdue. You can update it in the Gyaan Bank app or at any branch.",),
    "goodbye": ("Thank you for calling Gyaan Bank. Goodbye.",),
    "end_now": ("I'll end the call now. Thank you for calling Gyaan Bank. Goodbye.",),
    "idle_check": ("Is there anything else I can help you with?",),
    "idle_dob": ("Are you still there? Please tell me your date of birth.",),
    "idle_yes": ("Sure, what can I help you with?",),
    "offer_again": ("Would you like me to connect you to a colleague?",),
}
_ITEM = "Your {kind} account ending {last4} has {amount}."

_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen"
).split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def number_words(n: int) -> str:
    """0 to 99, hyphenated when not round: twenty-five."""
    if n < 20:
        return _ONES[n]
    tens, ones = divmod(n, 10)
    return _TENS[tens] + (f"-{_ONES[ones]}" if ones else "")


def _int_words(n: int) -> str:
    parts = []
    crore, n = divmod(n, 10_000_000)
    if crore:  # the crore count follows the same rules, so 100 crore reads "one hundred crore"
        parts.append(f"{_int_words(crore)} crore")
    for size, name in ((100_000, "lakh"), (1000, "thousand"), (100, "hundred")):
        count, n = divmod(n, size)
        if count:
            parts.append(f"{number_words(count)} {name}")
    if not parts:
        return number_words(n)
    head = ", ".join(parts)
    return f"{head} and {number_words(n)}" if n else head


def rupees_in_words(amount: Decimal | int | str) -> str:
    d = Decimal(str(amount)).quantize(Decimal("0.01"), ROUND_HALF_UP)
    rupees, paise = divmod(int(abs(d) * 100), 100)
    paise_text = f"{number_words(paise)} {'paisa' if paise == 1 else 'paise'}"
    if rupees == 0 and paise:
        text = paise_text
    else:
        text = f"{_int_words(rupees)} {'rupee' if rupees == 1 else 'rupees'}"
        if paise:
            text += f" and {paise_text}"
    return f"minus {text}" if d < 0 else text


def digits_in_words(s: str) -> str:
    return " ".join(_ONES[int(c)] for c in s if c in "0123456789")


def attempts_phrase(n: int) -> str:
    return "one attempt" if n == 1 else f"{number_words(n)} attempts"


def balance_line(accounts: list[dict]) -> str:
    def fill(template: str, a: dict) -> str:
        return template.format(
            kind=("joint " if a["joint"] else "") + a["kind"],
            last4=digits_in_words(a["account_last4"]),
            amount=rupees_in_words(a["balance"]),
        )

    if len(accounts) == 1:
        return fill(LINES["balance_one"], accounts[0])
    sentences = " ".join(fill(_ITEM, a) for a in accounts)
    return LINES["balance_many"].format(count=number_words(len(accounts)), sentences=sentences).strip()


_ORDINALS = (
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth "
    "fifteenth sixteenth seventeenth eighteenth nineteenth twentieth"
).split()


def ordinal_words(n: int) -> str:
    """1 to 31: first ... twenty-first ... thirty-first."""
    if n <= 20:
        return _ORDINALS[n - 1]
    return "thirtieth" if n == 30 else f"{_TENS[n // 10]}-{_ORDINALS[n % 10 - 1]}"


def year_words(y: int) -> str:
    """Read as a year: nineteen ninety, nineteen oh five, two thousand and five, twenty twenty-six."""
    if 2000 <= y <= 2009:
        return "two thousand" + (f" and {number_words(y - 2000)}" if y > 2000 else "")
    hi, lo = divmod(y, 100)
    tail = "hundred" if lo == 0 else f"oh {_ONES[lo]}" if lo < 10 else number_words(lo)
    return f"{number_words(hi)} {tail}"


def heard_date_words(iso: str) -> str:
    y, m, d = (int(p) for p in iso.split("-"))
    return f"the {ordinal_words(d)} of {month_name[m]}, {year_words(y)}"


def date_words(d: date, today: date) -> str:
    text = f"the {ordinal_words(d.day)} of {month_name[d.month]}"
    return text if d.year == today.year else f"{text}, {year_words(d.year)}"


def _count_words(n: int) -> str:
    return number_words(n) if n < 100 else _int_words(n)


def relative_day(due: date, today: date) -> str:
    n = (due - today).days
    if n == 0:
        return "that's today"
    if n == 1:
        return "that's tomorrow"
    if n == -1:
        return "that was yesterday"
    return f"that's in {_count_words(n)} days" if n > 1 else f"that was {_count_words(-n)} days ago"


def tx_day(d: date, today: date) -> str:
    if d == today:
        return "today"
    if (today - d).days == 1:
        return "yesterday"
    return f"the {ordinal_words(d.day)} of {month_name[d.month]}"


def merchant_name(description: str) -> str:
    name = re.sub(r"[^A-Za-z0-9 .&'-]", "", description.rsplit("/", 1)[-1])
    name = re.sub(r" {2,}", " ", name).strip()[:30].rstrip()
    return capwords(name.lower()) if name.isupper() else name


def refs_words(ticket_nos: list[str]) -> str:
    words = [digits_in_words("".join(c for c in t if c.isdigit())[-4:]) for t in ticket_nos]
    # "; " between refs: a comma would join two refs into one run of 8 digit words, which reads as a full number
    return words[0] if len(words) == 1 else f"{'; '.join(words[:-1])} and {words[-1]}"


_DIGIT_WORD = r"(?:zero|one|two|three|four|five|six|seven|eight|nine|oh)"
_SPOKEN_RUN = re.compile(rf"\b{_DIGIT_WORD}(?:[\s,-]+{_DIGIT_WORD}){{4,}}\b", re.IGNORECASE)


def has_full_number(text: str) -> bool:
    """A run of 5+ digits (spaces and hyphens between digits ignored) or 5+ digit words in a row."""
    squeezed = re.sub(r"(?<=\d)[ -]+(?=\d)", "", text)
    return bool(re.search(r"\d{5}", squeezed) or _SPOKEN_RUN.search(text))
