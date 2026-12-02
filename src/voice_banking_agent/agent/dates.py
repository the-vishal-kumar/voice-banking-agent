"""Parse a spoken or typed date of birth out of a speech-to-text transcript (stdlib only).

parse() returns (ISO "YYYY-MM-DD" or None, parts found among {"day", "month", "year"}). A complete date is returned
even when the calendar date is impossible; the caller validates. Handles ISO, numeric day-first (India) dates,
month names with spoken years, and eight digits read out one by one or in groups.
"""

import re

_ALL = frozenset({"day", "month", "year"})
_ISO = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
_NUMERIC = re.compile(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})(?!\d)")
_DIGIT_YEAR = re.compile(r"(?:1[89]|20)\d\d")
_SKIP = {"the", "of", "and", "st", "nd", "rd", "th"}

_MONTHS = {}
for _i, _names in enumerate(
    "jan january|feb february|mar march|apr april|may|jun june|jul july|aug august|sep sept september"
    "|oct october|nov november|dec december".split("|"),
    start=1,
):
    _MONTHS.update({n: _i for n in _names.split()})

_NUMS = {}  # 1..19 as cardinals and ordinals
for _i, (_c, _o) in enumerate(
    zip(
        "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen"
        " eighteen nineteen".split(),
        "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth"
        " fifteenth sixteenth seventeenth eighteenth nineteenth".split(),
        strict=True,
    ),
    start=1,
):
    _NUMS[_c] = _NUMS[_o] = _i
_TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2)}
_TENS.update(twentieth=20, thirtieth=30)
_DIGITS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine".split())}
_DIGITS.update(o="0", oh="0")
_HEADS = {"eighteen": 18, "nineteen": 19, "twenty": 20}


def _small(tk, i):
    """1..99 spoken at tk[i]: (value, next index) or None."""
    if i >= len(tk):
        return None
    if tk[i] in _NUMS:
        return _NUMS[tk[i]], i + 1
    if tk[i] in _TENS:
        unit = _NUMS.get(tk[i + 1]) if i + 1 < len(tk) else None
        if unit and unit < 10:
            return _TENS[tk[i]] + unit, i + 2
        return _TENS[tk[i]], i + 1
    return None


def _day(tk, i):
    """Day of month 1..31 at tk[i]: (value, next index) or None."""
    if i >= len(tk):
        return None
    if tk[i].isdigit():
        return (int(tk[i]), i + 1) if len(tk[i]) <= 2 and 1 <= int(tk[i]) <= 31 else None
    r = _small(tk, i)
    return r if r and r[0] <= 31 else None


def _year(tk, i):
    """Year at tk[i], as digits or spoken ("nineteen ninety", "two thousand and five"): int or None."""
    if i >= len(tk):
        return None
    if _DIGIT_YEAR.fullmatch(tk[i]):
        return int(tk[i])
    if tk[i] == "two" and tk[i + 1 : i + 2] == ["thousand"]:
        r = _small(tk, i + 2)
        return 2000 + (r[0] if r else 0)
    if tk[i] in _HEADS and i + 1 < len(tk):
        head = _HEADS[tk[i]] * 100
        if tk[i + 1] in ("oh", "o"):
            unit = _NUMS.get(tk[i + 2]) if i + 2 < len(tk) else None
            return head + unit if unit and unit < 10 else None
        if tk[i + 1] == "hundred":
            return head
        r = _small(tk, i + 1)
        if r and r[0] >= 10:
            return head + r[0]
    return None


def _year_near(tk, i):
    """A year at tk[i], or one stray token later: speech to text can leave a fragment or a filler at a breath
    ("the twelfth of April, nine. Nineteen ninety.")."""
    return _year(tk, i) or _year(tk, i + 1)


def _digit_run(tk):
    """Exactly eight digits in a row (digit words, "oh", digit groups) as a date, else None."""
    run = ""
    for t in [*tk, ""]:
        if t.isdigit():
            run += t
        elif t in _DIGITS:
            run += _DIGITS[t]
        else:
            if len(run) == 8:
                if run[:2] in ("19", "20") and 1 <= int(run[4:6]) <= 12 and 1 <= int(run[6:]) <= 31:
                    return f"{run[:4]}-{run[4:6]}-{run[6:]}"
                return f"{run[4:]}-{run[2:4]}-{run[:2]}"
            run = ""
    return None


def _with_month(tk, m):
    """(day, year) found around the month token at tk[m]; either may be None."""
    for i in (m - 2, m - 1):  # "twenty first of March", "twelfth of April"
        if i >= 0 and (d := _day(tk, i)) and d[1] == m:
            return d[0], _year_near(tk, m + 1)
    d = _day(tk, m + 1)  # "April twelfth 1990", "January 1 2000"
    if d and (y := _year_near(tk, d[1])):
        return d[0], y
    if y := _year(tk, m + 1):  # "April nineteen ninety" (not read as day 19)
        return None, y
    return (d[0] if d else None), None


def _iso(y, m, d):
    return f"{int(y):04d}-{int(m):02d}-{int(d):02d}"


def parse(text: str) -> tuple[str | None, frozenset[str]]:
    """(YYYY-MM-DD or None, the parts found among {"day", "month", "year"})."""
    t = text.lower()
    if m := _ISO.search(t):
        return _iso(*m.groups()), _ALL
    if m := _NUMERIC.search(t):
        a, b, y = m.groups()
        d, mo = (b, a) if int(a) <= 12 < int(b) else (a, b)  # month-first only when that is the sole valid reading
        return _iso(y, mo, d), _ALL
    # a year heard as two groups ("19 90") is one year; eight digits in a row still read the same after the join
    t = re.sub(r"(?<!\d)(19|20) (\d\d)(?!\d)", r"\1\2", t)
    tk = [w for w in re.findall(r"[a-z]+|\d+", t) if w not in _SKIP]
    if iso := _digit_run(tk):
        return iso, _ALL
    for m, w in enumerate(tk):
        if w in _MONTHS:
            day, year = _with_month(tk, m)
            if w == "may" and day is None and year is None:
                continue  # the verb
            if day and year:
                return _iso(year, _MONTHS[w], day), _ALL
            return None, frozenset({"month"} | ({"day"} if day else set()) | ({"year"} if year else set()))
    for i in range(len(tk)):
        if _year(tk, i):
            return None, frozenset({"year"})
    return None, frozenset()
