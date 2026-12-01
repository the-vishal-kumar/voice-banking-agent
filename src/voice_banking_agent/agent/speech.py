"""Spoken lines and Indian-style number reading. The templates are plain format strings; the model never writes them."""

from decimal import ROUND_HALF_UP, Decimal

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
        "Sorry, that date of birth didn't match our records. You have {attempts} left. "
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
