"""FAQ retrieval set (spec 4.5, A13) and answer grounding (spec 4.4, A14). No network, no database."""

import pytest

from voice_banking_agent.agent import faq

# (keyword query as the LLM writes it, natural question as a caller says it, accepted top-1 id prefixes)
POSITIVE = [
    (
        "minimum balance savings account metro",
        "What is the minimum balance for a savings account in a metro?",
        ("fees-and-charges#savings-account",),
    ),
    (
        "other bank ATM charge after free transactions",
        "What do you charge at another bank's ATM after the free transactions?",
        ("fees-and-charges#atm-use",),
    ),
    (
        "UPI NEFT online transfer fee",
        "Is there a fee for an online UPI or NEFT transfer?",
        ("fees-and-charges#transfers",),
    ),
    (
        "Platinum debit card annual fee",
        "What is the annual fee on a Platinum debit card?",
        ("fees-and-charges#debit-card",),
    ),
    (
        "credit card late payment fee",
        "What is the late payment fee on my credit card?",
        ("fees-and-charges#credit-card",),
    ),
    (
        "what problems can I raise a dispute for",
        "What problems can I raise a dispute for?",
        ("disputes#when-to-raise-a-dispute",),
    ),
    (
        "ATM cash not dispensed reversal days",
        "How many days to get a reversal when the ATM did not dispense cash?",
        ("disputes#timelines",),
    ),
    (
        "card transaction I did not make",
        "There is a card transaction I did not make, what do I do?",
        ("disputes#unrecognised-transactions", "disputes#when-to-raise-a-dispute"),
    ),
    ("unblock card after blocking", "Can I unblock my card after blocking it?", ("lost-card#",)),
    ("replacement card dispatch days", "How many days until my replacement card is dispatched?", ("lost-card#",)),
    ("how often update KYC", "How often do I need to update my KYC?", ("kyc#",)),
    ("human agents working hours", "What are the working hours of your human agents?", ("service-hours#",)),
]
NEGATIVE = [
    ("mortgage rates HDFC", "What are your mortgage rates compared with HDFC?"),
    ("buy bitcoin crypto", "Can I buy bitcoin with my account?"),
    ("weather Mumbai today", "What is the weather in Mumbai today?"),
    ("cricket match result", "Who won the cricket match?"),
]


def _top1_ok(query: str, prefixes: tuple[str, ...]) -> bool:
    r = faq.search(query)
    return r.hit and r.ids[0].startswith(prefixes)


def test_keyword_queries_hit_top1():
    misses = [q for q, _, p in POSITIVE if not _top1_ok(q, p)]
    assert len(POSITIVE) - len(misses) >= 11, misses


def test_natural_questions_hit_top1():
    misses = [n for _, n, p in POSITIVE if not _top1_ok(n, p)]
    assert len(POSITIVE) - len(misses) >= 10, misses


def test_negatives_have_no_match():
    for keywords, natural in NEGATIVE:
        assert not faq.search(keywords).hit, keywords
        assert not faq.search(natural).hit, natural


def test_min_score_sits_between_positives_and_negatives():
    positive = min(faq.search(q).score for q, _, p in POSITIVE if _top1_ok(q, p))
    negative = max(faq.search(q).score for q, _ in NEGATIVE)
    assert negative < faq.FAQ_MIN_SCORE < positive
    assert faq.FAQ_MIN_SCORE == pytest.approx((positive + negative) / 2, abs=0.01)


def test_hit_result_shape():
    r = faq.search("other bank ATM charge after free transactions")
    assert r.ids[0] == "fees-and-charges#atm-use-2" and 1 <= len(r.ids) <= 2
    assert r.title == "Fees and charges: ATM use"
    assert r.prompt.startswith(
        "SOURCES\n[fees-and-charges#atm-use-2] Gyaan Bank: fees and charges: ATM use: Other banks' ATMs"
    )
    assert r.prompt.endswith("say only: I'm not sure about that one.")
    assert "₹23 per cash withdrawal" in r.sources_text


def test_miss_result_shape():
    r = faq.search("cricket match result")
    assert (r.hit, r.ids, r.score, r.prompt, r.sources_text, r.title) == (False, (), 0.0, "", "", "")
    assert faq.search("x" * 500).hit is False  # long input is truncated, not an error


def test_disputes_slugs_are_the_real_headings():
    ids = {c[0].rsplit("-", 1)[0] for c in faq._CHUNKS if c[0].startswith("disputes#")}
    assert ids == {"disputes#when-to-raise-a-dispute", "disputes#timelines", "disputes#unrecognised-transactions"}


def test_hindi_is_not_claimed():
    assert "Hindi" not in faq.search("voice support 24 hours every day").sources_text


SOURCES = (
    "Daily cash withdrawal limit: ₹50,000 on a Classic debit card, ₹1,00,000 on a Platinum card. "
    "Report within 3 working days."
)


def test_number_not_in_sources_fails():
    assert faq.grounded_answer("The limit is ₹75,000 a day.", SOURCES) is None
    assert faq.grounded_answer("Report within 5 working days.", SOURCES) is None


def test_rupees_rewritten_for_speech():
    spoken = faq.grounded_answer("The Platinum limit is ₹1,00,000 a day.", SOURCES)
    assert spoken == "The Platinum limit is one lakh rupees a day."
    assert faq.grounded_answer("Report within 3 working days.", SOURCES) == "Report within 3 working days."


def test_commas_are_ignored_when_comparing():
    assert faq.grounded_answer("It is 100000 a day.", SOURCES) == "It is 100000 a day."


def test_lakh_amount_keeps_its_unit():
    assert faq.grounded_answer("Up to ₹1 lakh.", "NEFT at a branch: ₹25 up to ₹1 lakh.") == "Up to 1 lakh rupees."


def test_empty_and_unsure_fail():
    for answer in (
        "",
        "   ",
        "I'm not sure about that one.",
        "i’m not sure about that one",
        "I'm not sure about that one",
    ):
        assert faq.grounded_answer(answer, SOURCES) is None
    assert faq.grounded_answer("I'm not sure about that one, sorry. Try the app.", SOURCES) is not None


@pytest.mark.parametrize("query", ["KYC renewal process", "KYC expired what to do", "renew my KYC"])
def test_kyc_words_a_caller_uses_find_the_kyc_policy(query):
    r = faq.search(query)
    assert r.hit and r.ids[0].startswith("kyc#"), (query, r)


def test_expired_kyc_finds_how_to_update():
    # demo script 6: the "how" bullet must be among the sources, not only the "overdue" one
    r = faq.search("My KYC expired, what do I do?")
    assert r.hit and "kyc#kyc-know-your-customer-3" in r.ids, r
