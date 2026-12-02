"""Date-of-birth parsing from speech-to-text transcripts."""

import pytest

from voice_banking_agent.agent.dates import parse

ALL = frozenset({"day", "month", "year"})
NONE = (None, frozenset())


def full(iso):
    return (iso, ALL)


def partial(*parts):
    return (None, frozenset(parts))


CASES = [
    # ISO and numeric, day first
    ("1990-04-12", full("1990-04-12")),
    ("my date of birth is 1990-04-12.", full("1990-04-12")),
    ("12/04/1990", full("1990-04-12")),
    ("01/01/2000", full("2000-01-01")),
    ("1.1.2000", full("2000-01-01")),
    ("12-04-1990", full("1990-04-12")),
    ("25/12/1985", full("1985-12-25")),
    ("04/25/1990", full("1990-04-25")),
    ("31/02/1990", full("1990-02-31")),
    # one stray token where speech to text cut the sentence at a breath (seen live: the year then went unread)
    ("My date of birth is the twelfth of April, nine. Nineteen ninety.", full("1990-04-12")),
    ("the twelfth of April, um, nineteen ninety", full("1990-04-12")),
    ("April twelfth, uh, 1990", full("1990-04-12")),
    ("the twelfth of April, my son was born in 2015", partial("day", "month")),
    # month names
    ("first of January two thousand", full("2000-01-01")),
    ("the first of January, two thousand", full("2000-01-01")),
    ("1st Jan 2000", full("2000-01-01")),
    ("1 January 2000", full("2000-01-01")),
    ("January 1 2000", full("2000-01-01")),
    ("January 1st, 2000", full("2000-01-01")),
    ("january the first two thousand", full("2000-01-01")),
    ("the twelfth of April, nineteen ninety", full("1990-04-12")),
    ("is the twelfth of April 19 90", full("1990-04-12")),
    ("19 90 04 12", full("1990-04-12")),
    ("twelve April nineteen ninety", full("1990-04-12")),
    ("April twelfth 1990", full("1990-04-12")),
    ("twenty first of March nineteen eighty seven", full("1987-03-21")),
    ("the thirty-first of December nineteen ninety nine", full("1999-12-31")),
    ("twenty-first of March, nineteen eighty-seven", full("1987-03-21")),
    ("Born on 5 Sept 1975", full("1975-09-05")),
    ("15 Aug 1947", full("1947-08-15")),
    ("the thirty first of february nineteen ninety", full("1990-02-31")),
    # spoken years
    ("first of May nineteen oh five", full("1905-05-01")),
    ("first of May two thousand and five", full("2005-05-01")),
    ("first of May two thousand five", full("2005-05-01")),
    ("first of May twenty ten", full("2010-05-01")),
    ("first of May twenty twenty one", full("2021-05-01")),
    ("first of May two thousand twelve", full("2012-05-01")),
    ("first of May nineteen hundred", full("1900-05-01")),
    ("May 3rd 1988", full("1988-05-03")),
    ("January twenty twenty one", partial("month", "year")),
    # month abbreviations
    *[(f"5 {m} 1990", full(f"1990-{i:02d}-05")) for i, m in enumerate("jan feb mar apr may jun jul".split(), 1)],
    *[(f"5 {m} 1990", full(f"1990-{i:02d}-05")) for i, m in enumerate("aug sep oct nov dec".split(), 8)],
    # digits in a row
    ("one nine nine zero zero four one two", full("1990-04-12")),
    ("zero one zero one two zero zero zero", full("2000-01-01")),
    ("oh one oh one two zero zero zero", full("2000-01-01")),
    ("01 01 2000", full("2000-01-01")),
    ("12 04 1990", full("1990-04-12")),
    ("19900412", full("1990-04-12")),
    ("1 2 0 4 1 9 9 0", full("1990-04-12")),
    # partials
    ("the twelfth of April", partial("day", "month")),
    ("nineteen ninety", partial("year")),
    ("two thousand and five", partial("year")),
    ("1990", partial("year")),
    ("April", partial("month")),
    ("April nineteen ninety", partial("month", "year")),
    ("may 1990", partial("month", "year")),
    ("the third of May", partial("day", "month")),
    # nothing date-like
    ("I want to talk to someone", NONE),
    ("can I check my balance", NONE),
    ("may I check my balance", NONE),
    ("one moment please", NONE),
    ("two", NONE),
    ("yes", NONE),
    ("no thanks", NONE),
    ("connect me to a human", NONE),
    ("my date of birth is", NONE),
    ("", NONE),
    ("nine eight seven six five four three two one zero", NONE),
    ("9876543210", NONE),
    ("98765 43210", NONE),
]


@pytest.mark.parametrize(("text", "expected"), CASES)
def test_parse(text, expected):
    assert parse(text) == expected


def test_split_utterance_joined_by_caller():
    assert parse("first of January" + " " + "two thousand") == full("2000-01-01")
    assert parse("first of January") == partial("day", "month")
