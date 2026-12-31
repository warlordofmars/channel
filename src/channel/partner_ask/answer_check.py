# Copyright (c) 2026 John Carter. All rights reserved.
"""The plain-code answer check for a partner-ask answer (#656).

The model answers a partner-ask question only by calling ``submit_answer``
with a list of statements. Each statement lists the facts it rests on, and
each fact names the read, and the row and column, it came from. This
module accepts or refuses the whole answer before anything streams
(contract v1 §7: nothing unchecked is ever streamed). There is no model
in it. The rules are the design comment on #656, applied to the tool
answers of contract §4 and the table facts of §5
(``docs/contracts/partner-ask-v1.md``).

- **Pure.** No I/O, no logging, no clock reads (every date comes from a
  read's own clock, §4.3) and no randomness. Equal inputs give equal
  results, and no input is changed.
- **Never raises.** The submission is the model's and the read results are
  the partner's, so neither is trusted. An odd shape in the submission is
  a ``shape`` reason. Odd partner data simply can't be matched. A fault
  anywhere else fails closed, as one ``shape`` reason.
- **Reasons are in Channel's wording.** A reason is a code plus 1-based
  statement and fact positions. Its message is a fixed sentence built
  from those alone. It never holds a column name, a value, a title, a
  project, or any text from the submission or the reads, so it is safe to
  hand back to the model for its one retry.
- **The rules lean toward refusing.** A false refusal costs the model its
  retry. A false accept shows the person a claim nobody checked.

Every word list here is Channel's own (contract §3: Channel keeps its own
list of the general words), and lives in this module.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from types import MappingProxyType
from typing import Any, cast

from channel.partner_ask.swap import Project

MAX_STATEMENTS = 8
MAX_FACTS = 16
MAX_TEXT_CHARS = 400
MAX_REASONS = 12
# The most nodes one walk of a value or a cell visits. A JSON node takes at
# least one byte, so a tool answer within §4.4's 22,528 bytes can never
# reach it. It bounds a pathological value, and a cyclic one, which no JSON
# can make but a caller could.
MAX_WALK_NODES = 25_000

KINDS = ("cell", "total", "count", "clock")
CLOCK_FIELDS = ("now", "today", "weekday")
LEFT_OUT_MARKER = "[number left out]"  # §4.2: stands for a phone number

REASON_CODES = (
    "shape",
    "web_address",
    "markup",
    "unknown_read",
    "read_failed",
    "map_not_source",
    "fact_mismatch",
    "unlisted_number",
    "unlisted_date",
    "unlisted_name",
    "unlisted_quote",
    "count_noun",
    "at_least",
    "none_unsupported",
    "word_search_none",
    "superlative_unsupported",
    "relative_day",
    "left_out_number",
    "incomplete_read",
    "unknown_project",
    "wrong_project",
    "project_total_unfiltered",
    "project_mention",
    "unresolved_generic",
    "offer",
)

# --- Channel's word lists ---------------------------------------------------------

# Channel owns this list: number words read as numbers. "one" is apart
# (ONE_WORD), because it is usually a pronoun.
NUMBER_WORDS: Mapping[str, int] = MappingProxyType(
    {
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
        "six": 6,
        "seven": 7,
        "eight": 8,
        "nine": 9,
        "ten": 10,
        "eleven": 11,
        "twelve": 12,
        "thirteen": 13,
        "fourteen": 14,
        "fifteen": 15,
        "sixteen": 16,
        "seventeen": 17,
        "eighteen": 18,
        "nineteen": 19,
        "twenty": 20,
        "thirty": 30,
        "forty": 40,
        "fifty": 50,
        "sixty": 60,
        "seventy": 70,
        "eighty": 80,
        "ninety": 90,
    }
)
# Channel owns this word: the number 1 only when a row noun follows it.
ONE_WORD = "one"
# Channel owns this list: words that render a count of 0.
ZERO_WORDS = ("no", "zero", "none")
# Channel owns these lists: magnitude words. Each is an unlisted number unless
# a listed text value holds that word. The scale words count anywhere ("a
# hundred", "hundreds of"); the short suffixes only right after a number
# ("40 k"), since alone they are ordinary letters. Vague words such as
# "several", "many", "few" and "a lot of" are not numbers, and stay allowed.
SCALE_WORDS = (
    "hundred",
    "thousand",
    "million",
    "billion",
    "trillion",
    "dozen",
    "hundreds",
    "thousands",
    "millions",
    "billions",
    "trillions",
    "dozens",
)
SCALE_SUFFIXES = ("k", "m", "bn")

# Channel owns this list: words that claim there is none.
NONE_TRIGGERS = (
    "no",
    "none",
    "nothing",
    "zero",
    "not any",
    "aren't any",
    "weren't any",
    "isn't any",
    "there are no",
    "there were no",
)
# Channel owns this list: uses of "no" that are a bound, not a claim of none.
# "no longer" is not here: it claims a change over time, which one read
# can't support, so it is read as a claim of none.
NONE_EXCEPTIONS = ("no later than", "no more than", "no less than")

# Channel owns these lists: words that claim an order. Ascending means
# smallest or earliest first; descending means largest or latest first.
ASCENDING_WORDS = ("next", "earliest", "soonest", "oldest", "lowest", "smallest", "fewest")
DESCENDING_WORDS = ("latest", "newest", "most recent", "highest", "largest", "biggest")

# Channel owns this list: days named relative to a read's clock, by offset.
RELATIVE_DAYS: Mapping[str, int] = MappingProxyType({"today": 0, "tomorrow": 1, "yesterday": -1})

# Channel owns this list: words that claim every row.
ALL_WORDS = ("all", "every")

# Channel owns this list: weekday names and the short form dates carry (§4.2).
WEEKDAYS: Mapping[str, str] = MappingProxyType(
    {
        "monday": "mon",
        "tuesday": "tue",
        "wednesday": "wed",
        "thursday": "thu",
        "friday": "fri",
        "saturday": "sat",
        "sunday": "sun",
    }
)

# Channel owns this list: general words for "this project" (contract §3).
# They name the project whose stations hold the request's station.
GENERIC_PROJECT_PHRASES = (
    "the app",
    "this app",
    "the project",
    "this project",
    "the site",
    "this site",
    "the product",
    "this product",
)

# Channel owns this list: an answer that offers to look further instead of
# looking.
OFFER_PHRASES = (
    "would you like me to",
    "do you want me to",
    "want me to",
    "shall I",
    "should I",
    "I can look",
    "I could look",
    "I can check",
    "I could check",
    "I can search",
    "I could search",
    "I can find",
    "I could find",
    "I'll look",
    "I will look",
    "I'll check",
    "I will check",
    "let me know if",
    "if you'd like",
    "if you would like",
)

# --- patterns ---------------------------------------------------------------------

# A letter or digit may not sit right next to a matched word.
_WORD_BEFORE = r"(?<![^\W_])"
_WORD_AFTER = r"(?![^\W_])"
# A general project phrase must not run on into a hyphenated word: "the
# project-a" names project-a, not the hinted project.
_GENERIC_BEFORE = r"(?<![\w-])"
_GENERIC_AFTER = r"(?![\w-])"


def _phrase(phrase: str) -> str:
    """A pattern for ``phrase``: any run of spaces between words, either apostrophe."""
    return r"\s+".join(re.escape(word).replace("'", "['’]") for word in phrase.split())


def _any_of(
    phrases: Sequence[str], before: str = _WORD_BEFORE, after: str = _WORD_AFTER
) -> re.Pattern[str]:
    longest_first = sorted(phrases, key=len, reverse=True)
    body = "|".join(_phrase(phrase) for phrase in longest_first)
    return re.compile(f"{before}(?:{body}){after}", re.IGNORECASE)


# Refused anywhere in a statement's text: control characters (Cc) and the
# line separators (Zl, Zp), so it is one line; format characters (Cf: zero
# widths, bidi overrides), surrogates (Cs), private use (Co) and unassigned
# code points (Cn), which can hide a word from every rule below.
_REFUSED_IN_TEXT = frozenset({"Cc", "Zl", "Zp", "Cf", "Cs", "Co", "Cn"})
_READ_ID = re.compile(r"r[0-9]+")

# Web addresses, by shape. Matched against an NFKC copy of the text with
# the dot look-alikes mapped to ".", so a full-width or ideographic dot
# can't hide a host.
_DOT_LOOKALIKES = str.maketrans(dict.fromkeys("\u3002\uff0e\uff61\u2024", "."))
_WEB = re.compile(
    "|".join(
        (
            r"[a-z][a-z0-9+.-]*://",  # a scheme
            r"www\.",
            r"[^\s@]+@[^\s@]+\.[^\s@]+",  # an email
            # a dotted host whose last label is letters, or a punycode label;
            # 6.5 and 1.2.3 end in digits, so they are numbers
            r"(?<![\w-])(?:[\w-]+\.)+(?:[^\W\d_]{2,}|xn--[\w-]*)(?![\w-])",
            # a dotted host holding a letter, with a path
            r"(?<![\w.-])(?=[\w.-]*[^\W\d_])[\w-]+(?:\.[\w-]+)+/",
            # a host with a port; it starts with a letter, so 9:30 is a time
            r"(?<![\w.-])[^\W\d_][\w-]*(?:\.[\w-]+)*:\d+",
            r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?!\.?\d)",  # IPv4
            r"\[[0-9a-f.]*:[0-9a-f.]*:[0-9a-f.:]*\]",  # bracketed IPv6
        )
    ),
    re.IGNORECASE,
)
_MARKUP = re.compile(r"<(?:[^\W\d_]|[/!])|\*\*|__|`|\]\(|^\s*(?:#|>|- |\* |\+ |1\. )")

_QUOTE = re.compile(r'"[^"]*"|“[^”]*”|‘[^’]*’')

# Tokens, in the order they are tried at each place: dates first, then
# times, then numbers, so a date's or a time's parts are never numbers.
_DATE = (
    r"(?<!\d)\d{4}-\d{2}-\d{2}"
    r"(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?(?!\d)"
)
_TIME = r"(?<![\d:])\d{1,2}:\d{2}(?::\d{2})?(?![\d:])"
# A leading minus is part of the number when nothing alphanumeric sits right
# before it: "-5" is minus five, "3-5" is 3 and 5. A number never runs on
# into ":digits", which is a time ("-05:00" is an offset, not -5).
_NUMBER = (
    rf"(?:{_WORD_BEFORE}-)?{_WORD_BEFORE}(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?%?"
    rf"{_WORD_AFTER}(?!:\d)"
)
_WORD = r"[^\W_]+(?:['’][^\W_]+)*"
_TOKEN = re.compile(rf"(?P<date>{_DATE})|(?P<time>{_TIME})|(?P<number>{_NUMBER})|(?P<word>{_WORD})")
_WORD_RE = re.compile(_WORD)
_FIRST_WORD = re.compile(r"[^\W_]")
_AFTER_SENTENCE_END = re.compile(r"[.!?][\"”’]?\s+$")
_I_FORM = re.compile(r"I(?:['’](?:m|ve|ll|d))?")
_POSSESSIVE = re.compile(r"['’]s$")
# A date inside a value, for the relative-day rule. ASCII digits only, so
# date.fromisoformat sees exactly YYYY-MM-DD.
_ISO_DATE = re.compile(r"(?<![0-9])[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])")
# The clock part of a datetime: 2027-01-04T09:30:00-05:00 lists 09:30:00 and
# never its offset.
_CLOCK_IN_DATE = re.compile(r"T(\d{2}):(\d{2})(?::(\d{2}))?")
# am or pm right after a time: "9:30 pm", "9:30p.m.", "12:15 AM".
_AM_PM = re.compile(r"\s*([ap])\.?\s?m\.?(?![^\W_])", re.IGNORECASE)
_ASCII_DIGIT = re.compile(r"[0-9]")
_NON_ASCII = re.compile(r"[^\x00-\x7f]")

_NONE = _any_of(NONE_TRIGGERS)
_NO_EXCEPTION_AFTER = re.compile(
    r"\s+(?:"
    + "|".join(_phrase(p.split(maxsplit=1)[1]) for p in NONE_EXCEPTIONS)
    + ")"
    + _WORD_AFTER,
    re.IGNORECASE,
)
_WORD_SEARCH_FORM = re.compile(
    r"i\s+found\s+no\s+row\s+that\s+says\s+(?P<quote>\"[^\"]*\"|“[^”]*”)\s*\.?",
    re.IGNORECASE,
)
_ASCENDING = _any_of(ASCENDING_WORDS)
_DESCENDING = _any_of(DESCENDING_WORDS)
_RELATIVE_DAYS = tuple((_any_of((word,)), offset) for word, offset in RELATIVE_DAYS.items())
_ALL = _any_of(ALL_WORDS)
_GENERIC = _any_of(GENERIC_PROJECT_PHRASES, _GENERIC_BEFORE, _GENERIC_AFTER)
_OFFER = _any_of(OFFER_PHRASES)
_LEFT_OUT_SAID = re.compile(r"left\s+out", re.IGNORECASE)
_LONG_DIGIT_RUN = re.compile(r"\d(?:[\s.()+\-]*\d){6,}")

_EMPTY: Mapping[str, Any] = MappingProxyType({})


# --- the public types --------------------------------------------------------------


@dataclass(frozen=True)
class RecordedRead:
    """One of this question's reads, as the read recorder kept it.

    ``id`` is Channel's own ("r1", "r2" and on, contract §7). ``tool`` is
    ``map`` or ``rows``. ``args`` are the model's arguments as sent.
    ``result`` is the tool's ``structuredContent``, or ``None`` for a read
    that ended in a tool error: it keeps its number but can't be cited.
    """

    id: str
    tool: str
    args: Mapping[str, Any]
    result: Mapping[str, Any] | None


@dataclass(frozen=True)
class Fact:
    """One listed fact of a statement. Only the fields its ``kind`` uses are set.

    - ``cell``: ``row`` (a ``ref``), ``column`` (dotted allowed), ``value``
    - ``total``: ``value``
    - ``count``: ``key``, ``value``
    - ``clock``: ``field`` (``now``, ``today`` or ``weekday``), ``value``
    """

    read: str
    kind: str
    value: Any
    row: str | None = None
    column: str | None = None
    key: Any = None
    field: str | None = None


@dataclass(frozen=True)
class Statement:
    """One parsed statement: its text, its declared project (an id or None) and its facts."""

    text: str
    project: str | None
    facts: tuple[Fact, ...]


@dataclass(frozen=True)
class Reason:
    """Why an answer was refused: a code and 1-based positions (None when not applicable)."""

    code: str
    statement: int | None
    fact: int | None

    @property
    def message(self) -> str:
        """A fixed sentence in Channel's wording, built from the code and positions only."""
        if self.statement is None:
            subject = "The answer"
        elif self.fact is None:
            subject = f"Statement {self.statement}"
        else:
            subject = f"Statement {self.statement}, fact {self.fact}"
        return f"{subject} {_SENTENCES.get(self.code, _UNKNOWN_SENTENCE)}"


@dataclass(frozen=True)
class CheckResult:
    """The check's verdict. ``statements`` holds the parsed statements when ``ok``."""

    ok: bool
    reasons: tuple[Reason, ...]
    statements: tuple[Statement, ...]


# Each sentence follows "The answer", "Statement N" or "Statement N, fact M".
# None of them may ever interpolate anything but those positions.
_SENTENCES: Mapping[str, str] = MappingProxyType(
    {
        "shape": (
            "is not in the required shape. Send 1 to 8 statements. Each needs one line of "
            "plain text of at most 400 characters, a declared project (an id or null) and "
            "1 to 16 facts. Each fact names a read like r1 and a kind: cell (row, column, "
            "value), total (value), count (key, value) or clock (field now, today or "
            "weekday, and value)."
        ),
        "web_address": "contains a web address or an email address. Remove it.",
        "markup": "contains markup. Write plain text only.",
        "unknown_read": "cites a read this question did not make. Cite only this question's reads.",
        "read_failed": "cites a read that ended in an error, so it can't be a source.",
        "map_not_source": (
            "cites the station map for something other than its clock. The map only shows "
            "where to look; cite a table's rows instead."
        ),
        "fact_mismatch": (
            "does not equal what its read holds there. Copy the value exactly as the read gives it."
        ),
        "unlisted_number": "has a number that none of its facts lists.",
        "unlisted_date": "has a date or a time that none of its facts lists.",
        "unlisted_name": (
            "has a capitalised word that none of its facts, and no title of a read it cites, holds."
        ),
        "unlisted_quote": "quotes words that are not part of any text value its facts list.",
        "count_noun": (
            "is a count, but the text does not give that number followed, within two words, "
            "by the table's own word for its rows. A count may only be named for what the "
            "table's rows are."
        ),
        "at_least": (
            "is a count from a read that could not compare every row. Put the words at least "
            "right before the number."
        ),
        "none_unsupported": (
            "says there is none without citing a total of 0 from a read that filtered by a "
            "column and compared every row."
        ),
        "word_search_none": (
            "rests on a total of 0 after a word search alone. The only wording allowed is: "
            'I found no row that says "<the search words>".'
        ),
        "superlative_unsupported": (
            "puts rows in an order (a word like next, latest or highest) without citing a "
            "cell in the first row of a read sorted by that column, in that direction, with "
            "every row in order."
        ),
        "relative_day": (
            "says today, tomorrow or yesterday, but no date it cites is that day by its "
            "read's clock."
        ),
        "left_out_number": (
            "cites a value where a number was left out. Say that the number was left out, "
            "and do not give one."
        ),
        "incomplete_read": (
            "says all or every about a read that did not give every row, without citing that "
            "read's total."
        ),
        "unknown_project": (
            "declares a project that is not one of this app's projects. Declare one of their "
            "ids, or null."
        ),
        "wrong_project": (
            "declares a project that the rows it cites are not about. Declare the project "
            "those rows name, or null."
        ),
        "project_total_unfiltered": (
            "counts, ranks or rules out rows for one project from a read that was not "
            "filtered to that project. Read again with a filter on the project column, or "
            "count by it."
        ),
        "project_mention": (
            "names a project other than the one it declares. Declare the project it names, "
            "or name none."
        ),
        "unresolved_generic": (
            "uses a general word for the project, and which project that is can't be worked "
            "out here. Name the project instead."
        ),
        "offer": "offers to look further. Do the reading now, or answer with what was read.",
    }
)
_UNKNOWN_SENTENCE = "was refused."


# --- the check ---------------------------------------------------------------------


def check_answer(
    submission: Any,
    reads: Sequence[RecordedRead],
    projects: Sequence[Project],
    station_hint: str | None,
) -> CheckResult:
    """Accept or refuse a ``submit_answer`` call. Never raises.

    ``reads`` are this question's recorded reads only, ``projects`` the
    swap's projects, and ``station_hint`` the request's ``station`` or None.
    """
    try:
        return _check(submission, reads, projects, station_hint)
    except Exception:
        # Fail closed. Nothing reachable is known to raise; this is the
        # backstop for a value no JSON can make (and deep recursion).
        return CheckResult(False, (Reason("shape", None, None),), ())


def _check(
    submission: Any,
    reads: Sequence[RecordedRead],
    projects: Sequence[Project],
    station_hint: str | None,
) -> CheckResult:
    raw = submission.get("statements") if isinstance(submission, Mapping) else None
    if not isinstance(raw, (list, tuple)) or not 1 <= len(raw) <= MAX_STATEMENTS:
        return CheckResult(False, (Reason("shape", None, None),), ())
    by_id: dict[str, RecordedRead] = {}
    for read in reads:
        by_id.setdefault(read.id, read)
    context = _Context(
        reads=by_id,
        projects=tuple(projects),
        station_hint=station_hint if isinstance(station_hint, str) else None,
    )
    reasons: list[Reason] = []
    statements: list[Statement] = []
    for position, raw_statement in enumerate(raw, start=1):
        statement, shape = _parse_statement(raw_statement, position)
        if statement is None:
            reasons.extend(shape)
            continue
        statements.append(statement)
        reasons.extend(_StatementCheck(statement, position, context).run())
    kept = list(dict.fromkeys(reasons))[:MAX_REASONS]  # dedupe, keeping first-seen order
    if kept:
        return CheckResult(False, tuple(kept), ())
    return CheckResult(True, (), tuple(statements))


@dataclass(frozen=True)
class _Context:
    reads: Mapping[str, RecordedRead]
    projects: tuple[Project, ...]
    station_hint: str | None


# --- shape -------------------------------------------------------------------------


def _parse_statement(raw: Any, position: int) -> tuple[Statement | None, list[Reason]]:
    if not isinstance(raw, Mapping):
        return None, [Reason("shape", position, None)]
    # Untrusted until checked just below.
    text: Any = raw.get("text")
    facts: Any = raw.get("facts")
    project: Any = raw.get("project", 0)  # 0: absent, which is not a string or null
    shape: list[Reason] = []
    facts_ok = isinstance(facts, (list, tuple)) and 1 <= len(facts) <= MAX_FACTS
    if not (_is_text(text) and (project is None or isinstance(project, str)) and facts_ok):
        shape.append(Reason("shape", position, None))
    parsed: list[Fact] = []
    if facts_ok:
        for index, raw_fact in enumerate(facts, start=1):
            fact = _parse_fact(raw_fact)
            if fact is None:
                shape.append(Reason("shape", position, index))
            else:
                parsed.append(fact)
    if shape:
        return None, shape
    return Statement(text=text, project=project, facts=tuple(parsed)), []


def _is_text(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= MAX_TEXT_CHARS
        and value.strip() != ""
        and not any(unicodedata.category(ch) in _REFUSED_IN_TEXT for ch in value)
    )


def _parse_fact(raw: Any) -> Fact | None:
    if not isinstance(raw, Mapping):
        return None
    read, kind = raw.get("read"), raw.get("kind")
    if not (isinstance(read, str) and _READ_ID.fullmatch(read)):
        return None
    if not (isinstance(kind, str) and kind in KINDS) or "value" not in raw:
        return None
    value = raw["value"]
    if kind == "cell":
        row, column = raw.get("row"), raw.get("column")
        if not (isinstance(row, str) and row and isinstance(column, str) and column):
            return None
        return Fact(read, kind, value, row=row, column=column)
    if kind == "clock":
        field = raw.get("field")
        if not (isinstance(field, str) and field in CLOCK_FIELDS and isinstance(value, str)):
            return None
        return Fact(read, kind, value, field=field)
    if _num(value) is None:
        return None
    if kind == "total":
        return Fact(read, kind, value)
    key = raw.get("key", [])  # []: absent, which is not a key
    if not (key is None or isinstance(key, (str, bool)) or _num(key) is not None):
        return None
    return Fact(read, kind, value, key=key)


# --- values ------------------------------------------------------------------------


def _num(value: Any) -> Decimal | None:
    """A finite number as a Decimal, so 6.50 equals 6.5 and 2 equals 2.0. Never a bool."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    try:
        number = Decimal(str(value))
    except ValueError:  # an int past Python's 4300-digit str() limit
        return None
    return number if number.is_finite() else None


def _equal(a: Any, b: Any) -> bool:
    """A listed value ``a`` against a stored value ``b``, type-aware.

    Numbers compare by value (6.50 is 6.5, 2 is 2.0) and a bool is never a
    number. A null ``a`` matches a null or blank ``b``; a string matches
    only the same string.
    """
    na, nb = _num(a), _num(b)
    if na is not None or nb is not None:
        return na == nb
    if a is None:
        return b is None or b == ""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, str) or isinstance(b, str):
        return isinstance(a, str) and isinstance(b, str) and a == b
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    return False


def _same_key(a: Any, b: Any) -> bool:
    """A ``counts`` value and a fact's key: as :func:`_equal`, but null is only null."""
    if a is None or b is None:
        return a is None and b is None
    return _equal(a, b)


def _leaves(value: Any) -> Iterator[Any]:
    """Every scalar in ``value``, through lists and objects, at most MAX_WALK_NODES."""
    stack = [value]
    visited = 0
    while stack and visited < MAX_WALK_NODES:
        visited += 1
        item = stack.pop()
        if isinstance(item, Mapping):
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)
        else:
            yield item


def _strings(value: Any) -> list[str]:
    return [leaf for leaf in _leaves(value) if isinstance(leaf, str)]


def _fan_out(nodes: list[Any]) -> Iterator[Any]:
    """``nodes`` with every list on the way opened into its elements."""
    stack = list(nodes)
    visited = 0
    while stack and visited < MAX_WALK_NODES:
        visited += 1
        node = stack.pop()
        if isinstance(node, (list, tuple)):
            stack.extend(node)
        else:
            yield node


def _reach(row: Mapping[str, Any], column: str) -> tuple[list[Any], bool]:
    """A dotted column's values in ``row``, and whether any path found nothing there."""
    nodes: list[Any] = [row]
    absent = False
    for part in column.split("."):
        found: list[Any] = []
        for node in _fan_out(nodes):
            if isinstance(node, Mapping) and part in node:
                found.append(node[part])
            else:
                absent = True
        nodes = found
    return nodes, absent


def _in_list(value: Any, stored: Any) -> bool:
    """``value`` equals one element of a list cell."""
    return isinstance(stored, (list, tuple)) and any(_equal(value, item) for item in stored)


def _cell_matches(
    fact: Fact, row: Mapping[str, Any], args: Mapping[str, Any], result: Mapping[str, Any]
) -> bool:
    """A cell fact against its cell: the whole cell, or one element of a list cell.

    A null fact matches a null that is there. It matches a blank or absent
    cell only when the column is known for that read, so a model can't cite
    a made-up column as "nothing there".
    """
    column = fact.column or ""
    cells, absent = _reach(row, column)
    if fact.value is not None:
        return any(_equal(fact.value, stored) or _in_list(fact.value, stored) for stored in cells)
    if any(stored is None or _in_list(None, stored) for stored in cells):
        return True
    blank = absent or any(isinstance(stored, str) and stored == "" for stored in cells)
    return blank and _column_known(column, row, args, result)


def _column_known(
    column: str, row: Mapping[str, Any], args: Mapping[str, Any], result: Mapping[str, Any]
) -> bool:
    """The read shows ``column`` exists: asked for, named by the table, or in another row.

    The cited row itself never counts: a blank there is what needs earning.
    """
    asked = args.get("columns")
    about = result.get("about")
    names = [
        *(asked if isinstance(asked, (list, tuple)) else ()),
        about.get("column") if isinstance(about, Mapping) else None,
        result.get("as_of_column"),
        *_as_list(result.get("blank_columns")),
        *_as_list(result.get("empty_columns")),
    ]
    if any(isinstance(name, str) and name == column for name in names):
        return True
    rows = result.get("rows")
    return isinstance(rows, (list, tuple)) and any(
        other is not row and isinstance(other, Mapping) and len(_reach(other, column)[0]) > 0
        for other in rows
    )


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _truthy(value: Any) -> bool:
    """A partner flag like ``not_compared``: present only when it applies (§4.2)."""
    return value is not None and value is not False and value != 0 and value != [] and value != ""


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _known_project(value: Any) -> bool:
    """A project id in a table: blank or ``untagged`` means nobody knows (§5.2)."""
    return isinstance(value, str) and value.strip() not in ("", "untagged")


# --- tokens ------------------------------------------------------------------------


@dataclass(frozen=True)
class _Token:
    kind: str  # date | time | number | word
    text: str
    start: int

    @property
    def end(self) -> int:
        return self.start + len(self.text)


def _tokens(text: str) -> list[_Token]:
    return [_Token(m.lastgroup or "word", m.group(), m.start()) for m in _TOKEN.finditer(text)]


def _words(phrase: str) -> tuple[str, ...]:
    return tuple(word.casefold() for word in _WORD_RE.findall(phrase))


def _noun_after(tokens: list[_Token], index: int, noun: tuple[str, ...]) -> bool:
    """``noun`` starts within the next two words after ``tokens[index]``."""
    for offset in (1, 2):
        window = tokens[index + offset : index + offset + len(noun)]
        if tuple(token.text.casefold() for token in window) == noun:
            return True
    return False


def _token_number(
    tokens: list[_Token], index: int, nouns: Sequence[tuple[str, ...]]
) -> Decimal | None:
    token = tokens[index]
    if token.kind == "number":
        return _digits(token.text)
    if token.kind != "word":
        return None
    word = token.text.casefold()
    if word in NUMBER_WORDS:
        return Decimal(NUMBER_WORDS[word])
    if word == ONE_WORD and any(_noun_after(tokens, index, noun) for noun in nouns):
        return Decimal(1)
    return None


def _digits(text: str) -> Decimal:
    """A number token's value: thousands commas and a ``%`` sign dropped."""
    return Decimal(text.rstrip("%").replace(",", ""))


def _renders(token: _Token, number: Decimal) -> bool:
    """Whether ``token`` writes ``number``, for the count rules."""
    if token.kind == "number":
        return _digits(token.text) == number
    if token.kind != "word":
        return False
    word = token.text.casefold()
    if word in NUMBER_WORDS:
        return NUMBER_WORDS[word] == number
    if word == ONE_WORD:
        return number == 1
    return number == 0 and word in ZERO_WORDS


def _blank_out(match: re.Match[str]) -> str:
    return " " * len(match.group())


def _whole_word(word: str) -> re.Pattern[str]:
    return re.compile(_WORD_BEFORE + re.escape(word) + _WORD_AFTER, re.IGNORECASE)


def _project_word(word: str) -> re.Pattern[str] | None:
    if _WORD_RE.search(word) is None:
        return None  # nothing to match as a word
    # Plain edges: "-" is an edge, so "project-a-only" names project-a. The
    # longest match wins an overlap (see _StatementCheck._project_words).
    return re.compile(_WORD_BEFORE + _phrase(_dashes(word)) + _WORD_AFTER, re.IGNORECASE)


def _dashes(text: str) -> str:
    """``text`` with every dash (Unicode Pd, and U+2212 minus) as "-". Same length.

    Only non-ASCII characters are looked at: the one ASCII dash is "-".
    """
    return _NON_ASCII.sub(_as_dash, text)


def _as_dash(match: re.Match[str]) -> str:
    ch = match.group()
    return "-" if ch == "\u2212" or unicodedata.category(ch) == "Pd" else ch


def _odd_numeral(text: str) -> bool:
    """``text`` holds a character with a numeric value that isn't an ASCII digit.

    ½, ², ٣, Ⅻ and full-width digits all count. NFKC alone would not do:
    it turns ½ into 1⁄2.
    """
    return any(not "0" <= ch <= "9" and unicodedata.numeric(ch, None) is not None for ch in text)


_TimeValue = tuple[int, int, int | None]  # hour, minute, second


def _time_value(text: str, after: str) -> tuple[_TimeValue | None, int]:
    """A time token as 24-hour (hour, minute, second), and the length of an am/pm after it.

    An hour outside 1 to 12 before am or pm is no time at all (None).
    """
    parts = [int(part) for part in text.split(":")]
    second = parts[2] if len(parts) > 2 else None
    suffix = _AM_PM.match(after)
    if suffix is None:
        return (parts[0], parts[1], second), 0
    if not 1 <= parts[0] <= 12:
        return None, suffix.end()
    hour = parts[0] % 12 + (12 if suffix.group(1).lower() == "p" else 0)
    return (hour, parts[1], second), suffix.end()


def _parse_date(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _clock_today(result: Mapping[str, Any] | None) -> date | None:
    today = result.get("today") if result is not None else None
    match = _ISO_DATE.match(today) if isinstance(today, str) else None
    return _parse_date(match.group()) if match else None


# --- one cited fact ----------------------------------------------------------------


@dataclass(frozen=True)
class _Cite:
    """A fact with what Channel read behind it."""

    position: int
    fact: Fact
    problem: str | None  # unknown_read | read_failed | map_not_source | fact_mismatch
    tool: str | None  # the read's tool, when its result is usable
    args: Mapping[str, Any]
    result: Mapping[str, Any] | None  # the read's result, when it is an object
    row: Mapping[str, Any] | None  # for a cell: the row with that ref, if any

    @property
    def rows_result(self) -> Mapping[str, Any] | None:
        return self.result if self.tool == "rows" else None

    def stored_strings(self) -> list[str]:
        """The cited cell's text, as the read stores it."""
        if self.row is None or self.fact.column is None:
            return []
        values, _ = _reach(self.row, self.fact.column)
        return [text for value in values for text in _strings(value)]


def _cite(fact: Fact, position: int, context: _Context) -> _Cite:
    read = context.reads.get(fact.read)
    if read is None:
        return _Cite(position, fact, "unknown_read", None, _EMPTY, None, None)
    if read.result is None:
        return _Cite(position, fact, "read_failed", None, _EMPTY, None, None)
    args = read.args if isinstance(read.args, Mapping) else _EMPTY
    result = read.result if isinstance(read.result, Mapping) else None
    tool = read.tool if result is not None else None
    row = _find_row(result, fact.row) if result is not None and fact.row is not None else None
    if read.tool == "map" and fact.kind != "clock":
        problem: str | None = "map_not_source"
    elif result is None or not _matches(fact, result, row, args):
        problem = "fact_mismatch"
    else:
        problem = None
    return _Cite(position, fact, problem, tool, args, result, row)


def _find_row(result: Mapping[str, Any], ref: str) -> Mapping[str, Any] | None:
    rows = result.get("rows")
    if not isinstance(rows, (list, tuple)):
        return None
    for row in rows:
        if isinstance(row, Mapping) and row.get("ref") == ref:
            return row
    return None


def _matches(
    fact: Fact, result: Mapping[str, Any], row: Mapping[str, Any] | None, args: Mapping[str, Any]
) -> bool:
    if fact.kind == "cell":
        return row is not None and _cell_matches(fact, row, args, result)
    if fact.kind == "total":
        stored = _num(result.get("total"))
        return stored is not None and stored == _num(fact.value)
    if fact.kind == "count":
        entry = _count_entry(result, fact.key)
        stored = _num(entry.get("rows")) if entry is not None else None
        return stored is not None and stored == _num(fact.value)
    stored = result.get(fact.field or "")
    return isinstance(stored, str) and stored == fact.value


_ABSENT = object()  # a ``counts`` entry with no ``value``, which no key equals


def _count_entry(result: Mapping[str, Any], key: Any) -> Mapping[str, Any] | None:
    counts = result.get("counts")
    if not isinstance(counts, (list, tuple)):
        return None
    for entry in counts:
        if isinstance(entry, Mapping) and _same_key(entry.get("value", _ABSENT), key):
            return entry
    return None


# --- one statement -----------------------------------------------------------------


class _StatementCheck:
    """Every rule for one well-formed statement, emitting reasons in code order."""

    def __init__(self, statement: Statement, position: int, context: _Context) -> None:
        self.statement = statement
        self.position = position
        self.context = context
        self.reasons: list[Reason] = []
        # One copy of the text, with every dash as "-", for every word and
        # phrase match below. It keeps each position of the original.
        text = _dashes(statement.text)
        self.text = text
        self.quotes = [match.group()[1:-1] for match in _QUOTE.finditer(text)]
        # Quoted words are checked as quotes, and never again as numbers, dates
        # or names. The claim words ("none", "latest", "today", "all", offers,
        # project words) are still read inside quotes.
        self.masked = _QUOTE.sub(_blank_out, text)
        self.tokens = _tokens(self.masked)
        first = _FIRST_WORD.search(text)
        self.first_start = first.start() if first else -1
        self.cites = [_cite(fact, i, context) for i, fact in enumerate(statement.facts, start=1)]
        self.nouns = self._nouns()
        self.listed_strings, self.listed_numbers, self.listed_times = self._listed()
        self.titles = [
            title
            for cite in self.cites
            if cite.result is not None and isinstance(title := cite.result.get("title"), str)
        ]
        form = _WORD_SEARCH_FORM.fullmatch(text.strip())
        self.form_words = _norm(form.group("quote")[1:-1]) if form else None
        self.none_claimed = self.form_words is None and self._none_triggered()
        self.ascending = _ASCENDING.search(text) is not None
        self.descending = _DESCENDING.search(text) is not None
        # Project words are left to the project rules: a digit in a project's
        # id or name is not a number, nor its capital a name.
        self.mentioned, self.generic, self.project_word_spans = self._project_words()

    def add(self, code: str, fact: int | None = None) -> None:
        self.reasons.append(Reason(code, self.position, fact))

    def run(self) -> list[Reason]:
        if _WEB.search(unicodedata.normalize("NFKC", self.text.translate(_DOT_LOOKALIKES))):
            self.add("web_address")
        if _MARKUP.search(self.text):
            self.add("markup")
        for cite in self.cites:
            if cite.problem is not None:
                self.add(cite.problem, cite.position)
        self._unlisted()
        self._counts()
        self._none()
        self._superlatives()
        self._relative_days()
        self._left_out()
        self._incomplete()
        self._projects()
        if _OFFER.search(self.text):
            self.add("offer")
        return self.reasons

    # --- what the statement lists ---

    def _nouns(self) -> list[tuple[str, ...]]:
        """The cited tables' words for one row and for several (§5.1)."""
        nouns: list[tuple[str, ...]] = []
        for cite in self.cites:
            for noun in (_row_noun(cite.rows_result, False), _row_noun(cite.rows_result, True)):
                if noun:
                    nouns.append(noun)
        return nouns

    def _listed(self) -> tuple[list[str], set[Decimal], set[_TimeValue]]:
        """The statement's listed text values, numbers and times."""
        strings: list[str] = []
        numbers: set[Decimal] = set()
        times: set[_TimeValue] = set()
        for cite in self.cites:
            for leaf in [*_leaves(cite.fact.value), cite.fact.key]:
                if isinstance(leaf, str):
                    strings.append(leaf)
                elif (number := _num(leaf)) is not None:
                    numbers.add(number)
        strings = list(dict.fromkeys(strings))  # one scan per distinct text
        for text in strings:
            tokens = _tokens(text)
            for index, token in enumerate(tokens):
                number = _token_number(tokens, index, self.nouns)
                if number is not None:
                    numbers.add(number)
                # A time comes from a datetime's clock part or a time of its
                # own; an offset like -05:00 is never one.
                clock = _CLOCK_IN_DATE.search(token.text) if token.kind == "date" else None
                if clock is not None:
                    hour, minute, second = clock.groups()
                    times.add((int(hour), int(minute), int(second) if second else None))
                elif token.kind == "time":
                    time, _ = _time_value(token.text, text[token.end :])
                    if time is not None:
                        times.add(time)
        return strings, numbers, times

    # --- nothing unlisted ---

    def _unlisted(self) -> None:
        found: set[str] = set()
        skip_until = -1  # the end of an am/pm read as part of the time before it
        for index, token in enumerate(self.tokens):
            if token.start < skip_until or any(
                start <= token.start < end for start, end in self.project_word_spans
            ):
                continue
            if _odd_numeral(token.text):
                if not self._listed_word(token.text):
                    found.add("unlisted_number")
            elif token.kind == "date":
                if not any(token.text in text for text in self.listed_strings):
                    found.add("unlisted_date")
            elif token.kind == "time":
                time, suffix = _time_value(token.text, self.masked[token.end :])
                skip_until = token.end + suffix
                if time is None or not self._time_listed(time):
                    found.add("unlisted_date")
            else:
                number = _token_number(self.tokens, index, self.nouns)
                if number is not None:
                    if number not in self.listed_numbers:
                        found.add("unlisted_number")
                elif _ASCII_DIGIT.search(token.text) or self._is_magnitude(index):
                    # 40k, 10am, v2, 3rd; or "hundred" after a number
                    if not self._listed_word(token.text):
                        found.add("unlisted_number")
                elif self._is_unlisted_name(token):
                    found.add("unlisted_name")
        # The word-search form's quote is the search words, checked by the none rule.
        if self.form_words is None and self.quotes:
            listed = [_norm(_dashes(text)) for text in self.listed_strings]
            for words in dict.fromkeys(_norm(quote) for quote in self.quotes):
                pattern = re.compile(_WORD_BEFORE + re.escape(words) + _WORD_AFTER)
                if not words or not any(words in text and pattern.search(text) for text in listed):
                    found.add("unlisted_quote")
        for code in ("unlisted_number", "unlisted_date", "unlisted_name", "unlisted_quote"):
            if code in found:
                self.add(code)

    def _time_listed(self, time: _TimeValue) -> bool:
        """A listed time with that hour and minute, and that second when one is given."""
        hour, minute, second = time
        return any(
            (hour, minute) == (listed_hour, listed_minute) and second in (None, listed_second)
            for listed_hour, listed_minute, listed_second in self.listed_times
        )

    def _listed_word(self, word: str) -> bool:
        pattern = _whole_word(word)
        return any(pattern.search(text) for text in self.listed_strings)

    def _is_magnitude(self, index: int) -> bool:
        """A scale word anywhere, or a short suffix right after a number."""
        word = self.tokens[index].text.casefold()
        if word in SCALE_WORDS:
            return True
        before = self.tokens[index - 1] if index > 0 else None
        return word in SCALE_SUFFIXES and before is not None and _is_number_like(before)

    def _is_unlisted_name(self, token: _Token) -> bool:
        word = token.text
        if not word[0].isupper() or token.start == self.first_start:
            return False
        if _I_FORM.fullmatch(word) or word.casefold() == ONE_WORD:
            return False
        if _AFTER_SENTENCE_END.search(self.text[: token.start]):
            return False
        name = _POSSESSIVE.sub("", word)
        weekday = WEEKDAYS.get(name.casefold())
        if weekday is not None:
            return not any(
                _whole_word(form).search(text)
                for form in (weekday, name)
                for text in self.listed_strings
            )
        pattern = _whole_word(name)
        return not any(pattern.search(text) for text in [*self.listed_strings, *self.titles])

    # --- counts ---

    def _counts(self) -> None:
        for cite in self.cites:
            if cite.fact.kind not in ("total", "count"):
                continue
            number = cast(Decimal, _num(cite.fact.value))  # shape made it a number
            if self.form_words is not None and number == 0:
                continue  # the word-search form is checked by the none rule
            places = [i for i, token in enumerate(self.tokens) if _renders(token, number)]
            noun = _row_noun(cite.rows_result, number != 1)
            if not (noun and any(_noun_after(self.tokens, i, noun) for i in places)):
                self.add("count_noun", cite.position)
            result = cite.rows_result
            uncompared = result is not None and _truthy(result.get("not_compared"))
            if uncompared and not any(self._at_least_before(i) for i in places):
                self.add("at_least", cite.position)

    def _at_least_before(self, index: int) -> bool:
        before = [token.text.casefold() for token in self.tokens[max(index - 2, 0) : index]]
        return before == ["at", "least"]

    # --- none ---

    def _none_triggered(self) -> bool:
        """A claim of none. Only the exact word-search form is exempt, and the caller checks it."""
        for match in _NONE.finditer(self.text):
            ends_in_no = match.group().casefold().endswith("no")
            if ends_in_no and _NO_EXCEPTION_AFTER.match(self.text[match.end() :]):
                continue
            return True
        return False

    def _zero_totals(self) -> list[_Cite]:
        return [
            cite
            for cite in self.cites
            if cite.fact.kind == "total"
            and cite.rows_result is not None
            and _num(cite.fact.value) == 0
        ]

    def _none(self) -> None:
        zeros = self._zero_totals()
        searches = [cite for cite in zeros if _search_text(cite.args) is not None]
        filtered = any(_filtered_zero(cite) for cite in zeros)
        claimed = (self.none_claimed and not filtered) or self.form_words is not None
        if claimed and not searches:
            self.add("none_unsupported")
        # After a word search, the form is the only wording, with its own words.
        if any(self.form_words != _search_text(cite.args) for cite in searches):
            self.add("word_search_none")

    # --- order ---

    def _superlatives(self) -> None:
        for descending, claimed in ((False, self.ascending), (True, self.descending)):
            if claimed and not any(_first_of_sort(cite, descending) for cite in self.cites):
                self.add("superlative_unsupported")

    # --- today, tomorrow, yesterday ---

    def _relative_days(self) -> None:
        for pattern, offset in _RELATIVE_DAYS:
            if pattern.search(self.text) and not self._day_fits(offset):
                self.add("relative_day")

    def _day_fits(self, offset: int) -> bool:
        """A listed date is that day by its read's clock.

        When the statement lists a date from a row, that date must fit: a
        cited clock only says what today is, not that the row is due today.
        Clock dates count only when no row date is listed.
        """
        dated = self._dates(clock=False) or self._dates(clock=True)
        return any(today is not None and (day - today).days == offset for today, day in dated)

    def _dates(self, clock: bool) -> list[tuple[date | None, date]]:
        """Each listed date of the clock facts (or of the others), with its read's today."""
        dated: list[tuple[date | None, date]] = []
        for cite in self.cites:
            if (cite.fact.kind == "clock") != clock:
                continue
            today = _clock_today(cite.result)
            for text in _strings([cite.fact.value, cite.fact.key]):
                for match in _ISO_DATE.finditer(text):
                    day = _parse_date(match.group())
                    if day is not None:
                        dated.append((today, day))
        return dated

    # --- left-out numbers ---

    def _left_out(self) -> None:
        marked = any(
            LEFT_OUT_MARKER in text for cite in self.cites for text in cite.stored_strings()
        )
        if marked and (
            _LEFT_OUT_SAID.search(self.text) is None or _LONG_DIGIT_RUN.search(self.text)
        ):
            self.add("left_out_number")

    # --- all, every ---

    def _incomplete(self) -> None:
        if _ALL.search(self.text) is None:
            return
        totals = {cite.fact.read for cite in self.cites if cite.fact.kind == "total"}
        for cite in self.cites:
            result = cite.rows_result
            incomplete = result is not None and result.get("complete") is not True
            if incomplete and cite.fact.read not in totals:
                self.add("incomplete_read")

    # --- projects ---

    def _project_words(self) -> tuple[list[str], bool, list[tuple[int, int]]]:
        """Projects named in the text, whether a general word is used, and their spans.

        Ids, names and general phrases compete for the text: the longest
        match wins an overlap, so "project-a-2" (an id) beats "project-a", and
        "the Project Alpha" is a name, not "the project". Matches with exactly
        the same span are all kept: two projects with one name are both named.
        """
        found: list[tuple[int, int, str | None]] = []  # None: a general phrase
        for project in self.context.projects:
            for word in (project.id, *project.names):
                pattern = _project_word(word)
                for match in pattern.finditer(self.text) if pattern else ():
                    found.append((match.start(), match.end(), project.id))
        found.extend((m.start(), m.end(), None) for m in _GENERIC.finditer(self.text))
        kept: list[tuple[int, int, str | None]] = []
        for start, end, owner in sorted(found, key=_longest_first):
            if all((start, end) == (s, e) or end <= s or start >= e for s, e, _ in kept):
                kept.append((start, end, owner))
        mentioned = [owner for _, _, owner in kept if owner is not None]
        generic = any(owner is None for _, _, owner in kept)
        return mentioned, generic, [(start, end) for start, end, _ in kept]

    def _projects(self) -> None:
        declared = self.statement.project
        projects = self.context.projects
        if declared is not None and declared not in {project.id for project in projects}:
            self.add("unknown_project")
        wrong = unfiltered = False
        for group in self._rows_groups():
            scope, detail = _scope(group[0].rows_result)
            if scope == "none":
                wrong |= declared is not None or self.generic
            elif declared is None:
                continue  # every other scope allows a statement about no project
            elif scope == "one":
                wrong |= not (_known_project(detail) and detail == declared)
            elif scope == "column":
                wrong |= any(
                    cite.fact.kind == "cell" and not _row_names(cite.row, detail, declared)
                    for cite in group
                )
                unfiltered |= self._rests_on_totals(group) and not (
                    _filtered_to(group[0].args, detail, declared)
                    or _counted_for(group, detail, declared)
                )
            elif scope == "mixed":
                # No total or count, since no column says which rows are the
                # project's; and every cited row names the project itself.
                cells = [cite for cite in group if cite.fact.kind == "cell"]
                named_rows = {c.fact.row for c in cells if self._holds_project(c, declared)}
                wrong |= (
                    not cells
                    or any(cite.fact.kind in ("total", "count") for cite in group)
                    or any(cite.fact.row not in named_rows for cite in cells)
                )
            else:
                wrong = True  # an odd ``about`` can't be matched to a project
        if wrong:
            self.add("wrong_project")
        if unfiltered:
            self.add("project_total_unfiltered")
        named = list(self.mentioned)
        unresolved = False
        if self.generic:
            hint = self.context.station_hint
            owners = [p.id for p in projects if hint is not None and hint in p.stations]
            if len(owners) == 1:
                named.extend(owners)
            else:
                unresolved = True
        if any(project != declared for project in named):
            self.add("project_mention")
        if unresolved:
            self.add("unresolved_generic")

    def _rows_groups(self) -> list[list[_Cite]]:
        """The cites of each cited ``rows`` read, in first-cited order."""
        groups: dict[str, list[_Cite]] = {}
        for cite in self.cites:
            if cite.rows_result is not None:
                groups.setdefault(cite.fact.read, []).append(cite)
        return list(groups.values())

    def _rests_on_totals(self, group: list[_Cite]) -> bool:
        """The statement rests on this read's total, a count, "none" or an order."""
        claims = (
            self.none_claimed or self.form_words is not None or self.ascending or self.descending
        )
        return claims or any(cite.fact.kind in ("total", "count") for cite in group)

    def _holds_project(self, cite: _Cite, project_id: str) -> bool:
        words = [project_id]
        for project in self.context.projects:
            if project.id == project_id:
                words.extend(project.names)
        patterns = [p for p in (_project_word(word) for word in words) if p is not None]
        texts = [_dashes(text) for text in cite.stored_strings()]
        return any(p.search(text) for p in patterns for text in texts)


# --- rule helpers ------------------------------------------------------------------


def _row_noun(result: Mapping[str, Any] | None, many: bool) -> tuple[str, ...]:
    """The table's ``row_is`` word (§5.1), as lower-case words, or () when unusable."""
    row_is = result.get("row_is") if result is not None else None
    noun = row_is.get("many" if many else "one") if isinstance(row_is, Mapping) else None
    return _words(noun) if isinstance(noun, str) else ()


def _has_where(args: Mapping[str, Any]) -> bool:
    where = args.get("where")
    return isinstance(where, (list, tuple)) and len(where) > 0


def _filtered_zero(cite: _Cite) -> bool:
    """A total of 0 that can say "none": filtered by a column, every row compared."""
    result = cite.rows_result
    return (
        result is not None
        and _has_where(cite.args)
        and not _truthy(result.get("not_compared"))
        and not _truthy(result.get("empty_columns"))
    )


def _search_text(args: Mapping[str, Any]) -> str | None:
    """The normalised ``text`` argument of a read that searched by words alone."""
    text = args.get("text")
    if _has_where(args) or not isinstance(text, str) or not text.strip():
        return None
    return _norm(text)


def _first_of_sort(cite: _Cite, descending: bool) -> bool:
    """The cite is a cell in the first row of a read sorted by its column, that way round."""
    result = cite.rows_result
    if cite.fact.kind != "cell" or result is None or _truthy(result.get("not_ordered")):
        return False
    sort = cite.args.get("sort")
    if not (isinstance(sort, (list, tuple)) and sort and isinstance(sort[0], str)):
        return False
    key = sort[0]
    column = key[1:] if descending else key
    rows = result.get("rows")
    return (
        key.startswith("-") == descending
        and column == cite.fact.column
        and isinstance(rows, (list, tuple))
        and len(rows) > 0
        and isinstance(rows[0], Mapping)
        and rows[0].get("ref") == cite.fact.row
    )


def _scope(result: Mapping[str, Any] | None) -> tuple[str | None, Any]:
    """A table's ``about`` (§5.2): its scope and its project or column, or (None, None)."""
    about = result.get("about") if result is not None else None
    if not isinstance(about, Mapping):
        return None, None
    scope = about.get("scope")
    if scope == "one":
        return "one", about.get("project")
    if scope == "column":
        column = about.get("column")
        return ("column", column) if isinstance(column, str) else (None, None)
    if scope in ("mixed", "none"):
        return scope, None
    return None, None


def _row_names(row: Mapping[str, Any] | None, column: str, project: str) -> bool:
    value = row.get(column) if row is not None else None
    return _known_project(value) and value == project


def _filtered_to(args: Mapping[str, Any], column: str, project: str) -> bool:
    where = args.get("where")
    return isinstance(where, (list, tuple)) and any(
        isinstance(item, Mapping)
        and item.get("field") == column
        and item.get("op") == "="
        and item.get("value") == project
        for item in where
    )


def _counted_for(group: list[_Cite], column: str, project: str) -> bool:
    """The ``count_by`` route: counted by the project column, and every number
    cited from that read is the declared project's own count. The read's
    total, or another project's count, is not about that project."""
    tallies = [cite.fact for cite in group if cite.fact.kind in ("total", "count")]
    return (
        group[0].args.get("count_by") == column
        and len(tallies) > 0
        and all(fact.kind == "count" and fact.key == project for fact in tallies)
    )


def _longest_first(match: tuple[int, int, str | None]) -> tuple[int, int]:
    start, end, _ = match
    return -(end - start), start


def _is_number_like(token: _Token) -> bool:
    """A token a magnitude word can scale: digits, or a number word including "one"."""
    word = token.text.casefold()
    return token.kind == "number" or word in NUMBER_WORDS or word == ONE_WORD
