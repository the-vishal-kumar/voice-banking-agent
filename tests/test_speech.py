from datetime import date

import pytest

from voice_banking_agent.agent.speech import (
    FIXED,
    LINES,
    date_words,
    has_full_number,
    heard_date_words,
    merchant_name,
    ordinal_words,
    refs_words,
    relative_day,
    tx_day,
    year_words,
)

TODAY = date(2026, 12, 2)


@pytest.mark.parametrize(
    ("n", "text"),
    [
        (-3, "that was three days ago"),
        (-1, "that was yesterday"),
        (0, "that's today"),
        (1, "that's tomorrow"),
        (3, "that's in three days"),
        (25, "that's in twenty-five days"),
        (-120, "that was one hundred and twenty days ago"),
    ],
)
def test_relative_day(n, text):  # A7
    assert relative_day(date.fromordinal(TODAY.toordinal() + n), TODAY) == text


@pytest.mark.parametrize(
    ("y", "text"),
    [
        (1990, "nineteen ninety"),
        (1905, "nineteen oh five"),
        (1900, "nineteen hundred"),
        (2000, "two thousand"),
        (2005, "two thousand and five"),
        (2010, "twenty ten"),
        (2011, "twenty eleven"),
        (2026, "twenty twenty-six"),
    ],
)
def test_year_words(y, text):
    assert year_words(y) == text


def test_ordinals_dates_days():
    assert [ordinal_words(n) for n in (1, 2, 12, 20, 21, 22, 30, 31)] == [
        "first", "second", "twelfth", "twentieth", "twenty-first", "twenty-second", "thirtieth", "thirty-first",
    ]  # fmt: skip
    assert heard_date_words("1990-04-12") == "the twelfth of April, nineteen ninety"
    assert date_words(date(2026, 12, 5), TODAY) == "the fifth of December"
    assert date_words(date(2027, 12, 5), TODAY) == "the fifth of December, twenty twenty-seven"
    assert tx_day(TODAY, TODAY) == "today"
    assert tx_day(date(2026, 12, 1), TODAY) == "yesterday"
    assert tx_day(date(2026, 11, 21), TODAY) == "the twenty-first of November"


@pytest.mark.parametrize(
    ("raw", "name"),
    [
        ("UPI/SWIGGY*ORDER/Swiggy", "Swiggy"),
        ("POS/AMAZON PAY INDIA", "Amazon Pay India"),
        ("Zomato", "Zomato"),
        ("UPI/  AB   CD  *", "Ab Cd"),
        ("POS/MCDONALD'S", "Mcdonald's"),
        ("A" * 40, "A" + "a" * 29),
        ("POS/Big Bazaar Mumbai Central Store 12", "Big Bazaar Mumbai Central Stor"),
    ],
)
def test_merchant_name(raw, name):
    assert merchant_name(raw) == name


def test_refs_words():
    assert refs_words(["GBT-20260101-0042"]) == "zero zero four two"
    assert refs_words(["GBT-1-0042", "GBT-1-1234"]) == "zero zero four two and one two three four"
    assert refs_words(["9", "1111", "2222"]) == "nine; one one one one and two two two two"
    assert not has_full_number(refs_words(["GBT-2612-001001", "GBT-2612-001002", "GBT-2612-001003"]))


@pytest.mark.parametrize(
    "text",
    [
        "4111 1111 1111 1111",
        "my account is 1 2 3 4 5 6",
        "five five five five five",
        "4111-1111-1111",
        "Oh, one, TWO, three, four",
        "123456",
    ],
)
def test_full_number_yes(text):
    assert has_full_number(text)


@pytest.mark.parametrize(
    "text",
    [
        "₹1,00,000",
        "3 working days",
        "ending 1234",
        "on 12 April 1990",
        "one two three four",
        "nineteen ninety one",
        "within seven working days",
    ],
)
def test_full_number_no(text):
    assert not has_full_number(text)


SAMPLE = {
    "first_name": "Aarav",
    "heard_date": "the twelfth of April, nineteen ninety",
    "attempts": "two attempts",
    "count": "three",
    "kind": "savings",
    "last4": "one two three four",
    "day": "yesterday",
    "merchant": "Swiggy",
    "amount": "six hundred and forty-two rupees",
    "direction": "paid",
    "cards_list": "a debit card ending one two three four and a credit card ending five six seven eight",
    "date": "the fifth of December",
    "items": "Swiggy, six hundred and forty-two rupees; Zomato, ninety rupees",
    "ref": "zero zero four two",
    "refs": "zero zero four two and one two three four",
    "outstanding": "twelve thousand rupees",
    "min_due": "six hundred rupees",
    "emi": "eight thousand rupees",
    "relative": "that's in three days",
    "sentences": "x",
    "ref_last4": "zero zero four two",
}


def test_fixed_sentences_are_verbatim():
    for key, sentences in FIXED.items():
        for s in sentences:
            assert "{" not in s
            assert s in LINES[key]


def test_every_line_renders_without_a_full_number():  # A6
    for key, template in LINES.items():
        line = template.format(**SAMPLE)
        assert "{" not in line
        assert not has_full_number(line), key
