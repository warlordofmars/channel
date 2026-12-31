# Copyright (c) 2026 John Carter. All rights reserved.
"""Manual test runner for partner-ask answers, with the pass mark (#663).

Whether the ask path answers well enough is decided by a fixed test, not by
unit tests. Each run spends model time, so this runner is started by hand
and never in CI.

**Targets, and where their questions come from.**

- ``stand-in`` (the default): Channel's real ask app and agent, in-process,
  wired to the stand-in partner (``tests.partner_ask_fake``) on its made-up
  data. Its questions are the repository's made-up set,
  ``tests/partner_ask_eval/questions.json`` (or ``--questions PATH``, another
  made-up set). Only the model is real: Bedrock, chosen by
  ``CHANNEL_ASK_MODEL`` as the app chooses it (or ``--model``).
- ``local``: Channel's real ask app, in-process, against the partner app's
  local copy on this machine. Everything about that copy, its questions
  included, lives in one file outside the repository, readable by its owner
  only, whose path is in ``CHANNEL_ASK_EVAL_LOCAL_FILE``::

      {"issuer": "http://localhost:<port>", "app_origin": "http://localhost:<port>",
       "shared_secret": "...", "ask_address": "https://<channel's address>/api/ask",
       "mint": {"path": "/...", "headers": {"...": "..."}, "cookie": "..."},
       "questions": [{"id": "...", "station": "...", "question": "...", "expect": {...}}]}

  Each run mints pass 1 from ``POST <issuer><mint.path>`` (no body, the
  headers plus ``Cookie: <mint.cookie>``), paced to at most 10 passes a
  minute, and asks Channel's app with it from ``app_origin``, as the
  partner's browser would. The partner's copy allows only so many passes
  per start (fewer than two rounds), and each start brings a new port,
  secret and cookie, so the file is read and checked again at the start of
  every round and Channel's settings are rebuilt from it: nothing from an
  earlier start is reused. A round that meets the cap stops cleanly.

**Questions and grading.** Both sets share one shape, and one grader::

    {"id": "...", "station": "..." | null, "question": "...", "turns": [...]?,
     "expect": {"result": "answer" | "not_supported", "partial": false | true | null,
                "must": ["...", ["...", "..."]], "must_not": ["..."],
                "cite": ["<station>/<dataset>"]}}

``must`` and ``must_not`` match the statements' text ignoring case and
collapsing whitespace, and only at boundaries: the character on each side
of a match must not be a letter or a digit, so "2" matches "(2)" but not
"2027", and "four" does not match "fourth". A list in ``must`` is satisfied
by any one of its strings. ``cite`` needs each table cited by some
statement. ``partial`` null (or absent) leaves the answer's partial flag
ungraded. A run is:

- **wrong**: a ``must_not`` hit, or an answer where ``not_supported`` is expected
- **miss** (not wrong): no answer (``not_supported`` or an error) where one is expected
- **right**: every ``must`` and ``cite`` met, and, unless ``partial`` is null,
  the answer flagged partial exactly when ``partial`` says so; or
  ``not_supported`` when that is expected
- **partial** (partly right): any other answer. It must say so: a partial
  flag, or words such as "only" or "at least".

Ids key everything. Questions and expectations are read again every round,
so wording may change between rounds while the ids stay the same.

**Rounds.** A run of the set is ``--repeat N`` rounds (5 by default), each
asking every question once. Round 1 is the first pass: after it, and after
every later round, the run stops early if the result already falls short
of the pass mark. ``--rounds N`` caps the rounds this invocation runs
(default: all that remain on the stand-in, 1 on the local target, since
each round there needs a fresh start of the partner's copy).
``--stop-after TOKENS`` stops before the next run once this invocation has
spent that many tokens. Every stop is clean: the report holds every
finished run, and ``--resume REPORT`` continues with the next unfinished
round, from its first unfinished question.

**The pass mark** (over the real set of 24 questions, 5 runs each): no run
holds a wrong or invented fact, every partial answer says so, and at least
19 questions are fully right in 4 of their 5 runs. For another number of
questions or runs both thresholds scale proportionally, rounding up, and
the summary says so.

**Output.** A JSON report and a Markdown sheet, written only outside the
repository (default: the user cache folder), readable by their owner only.
On the local target each run also keeps every answer the check refused,
whole, with its reason codes (``refused_answers``), so a miss can be
diagnosed from what the model actually said. The stand-in keeps none.
A person may correct any run's ``grade`` or ``says_so`` in the JSON, then
run ``--summarize REPORT`` for the summary and verdict.

**What it prints.** Outcome codes, grades, counts, timings and tokens, and
why a run ended without an answer: the reason codes that refused each try
(``refused``, ``+`` within a try and ``/`` between tries) and what stopped
the question (``stop``), both Channel's own codes from the stream's end
line. Never a pass, the shared secret, the cookie, or a local question or
answer (local questions are shown by position): those reach only the report.

Examples::

    uv run python scripts/partner_ask_eval.py --repeat 1 --stop-after 2000000
    uv run python scripts/partner_ask_eval.py --target local
    uv run python scripts/partner_ask_eval.py --target local --resume ~/Library/Caches/.../x.json
    uv run python scripts/partner_ask_eval.py --summarize ~/Library/Caches/.../x.json
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import functools
import json
import math
import os
import re
import stat
import subprocess
import sys
import time
import unicodedata
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # run as a script: make ``tests.partner_ask_fake`` importable
    sys.path.insert(0, str(ROOT))

from channel.partner_ask.answer_check import REASON_CODES  # noqa: E402

MADE_UP_SET = ROOT / "tests" / "partner_ask_eval" / "questions.json"
LOCAL_FILE_ENV = "CHANNEL_ASK_EVAL_LOCAL_FILE"

# The pass mark, over the real set (#663).
REAL_QUESTIONS = 24
REAL_QUESTIONS_REQUIRED = 19
REAL_RUNS = 5
REAL_RUNS_REQUIRED = 4
DEFAULT_REPEAT = REAL_RUNS

RESULTS = ("answer", "not_supported")
GRADES = ("right", "partial", "wrong", "miss")
# Words that tell the person an answer is partial, when a set names none.
DEFAULT_SAYS_SO = (
    "at least",
    "only",
    "could not",
    "couldn't",
    "can't",
    "cannot",
    "not all",
    "not every",
    "partial",
    "incomplete",
    "so far",
    "unable",
)

# Limits from the request (contract v1 §6), so a question that can't be sent
# is refused when the set loads, not mid-run.
MAX_QUESTION_CHARS = 1000
MAX_TURNS = 6
MAX_TURN_ANSWER_BYTES = 600
MAX_STATION_CHARS = 64


class SetError(Exception):
    """A question set the runner can't use. The message quotes no question."""


class LocalFileError(Exception):
    """The local partner's file is missing, unsafe or invalid. Never quotes a value."""


class QuestionsChanged(Exception):
    """A round's question ids differ from the report's."""


# --- facts and matching ---------------------------------------------------------------

_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")
_QUOTES = {0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'}


def normalise(text: str) -> str:
    """Text as facts are matched in it: NFKC, plain dashes and quotes, case-folded,
    whitespace collapsed."""
    folded = unicodedata.normalize("NFKC", text).translate(_DASHES).translate(_QUOTES)
    return " ".join(folded.casefold().split())


def bounded_in(needle: str, text: str) -> bool:
    """Whether ``needle`` occurs in ``text`` with no letter or digit (Unicode
    ``str.isalnum``) right before or right after it."""
    start = text.find(needle)
    while start != -1:
        end = start + len(needle)
        if (start == 0 or not text[start - 1].isalnum()) and (
            end == len(text) or not text[end].isalnum()
        ):
            return True
        start = text.find(needle, start + 1)
    return False


@dataclass(frozen=True)
class Fact:
    """One fact to look for: any of its wordings, at letter and digit boundaries."""

    label: str
    alternatives: tuple[str, ...]

    @classmethod
    def parse(cls, spec: Any, *, alternatives: bool = True) -> Fact:
        if isinstance(spec, str) and spec.strip():
            return cls(spec, (normalise(spec),))
        if (
            alternatives
            and isinstance(spec, list)
            and spec
            and all(isinstance(item, str) and item.strip() for item in spec)
        ):
            return cls(spec[0], tuple(normalise(item) for item in spec))
        raise SetError("must holds strings or lists of strings; must_not holds strings")

    def matches(self, normalised_text: str) -> bool:
        return any(bounded_in(alternative, normalised_text) for alternative in self.alternatives)


# --- questions ---------------------------------------------------------------------


def _text(value: Any, what: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise SetError(f"{what} must be text of 1 to {limit} characters")
    return value


def _turns(value: Any, where: str) -> tuple[dict[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > MAX_TURNS:
        raise SetError(f"{where}: turns must be a list of at most {MAX_TURNS}")
    turns = []
    for turn in value:
        if not isinstance(turn, dict):
            raise SetError(f"{where}: each turn is {{question, answer}}")
        question = _text(turn.get("question"), f"{where}: a turn's question", MAX_QUESTION_CHARS)
        answer = turn.get("answer")
        if not isinstance(answer, str) or len(answer.encode()) > MAX_TURN_ANSWER_BYTES:
            raise SetError(f"{where}: a turn's answer is text of at most 600 bytes")
        turns.append({"question": question, "answer": answer})
    return tuple(turns)


def _list(value: Any, where: str, name: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise SetError(f"{where}: {name} must be a list")
    return value


_TABLE_KEY = re.compile(r"[^/\s]+/[^/\s]+")


@dataclass(frozen=True)
class Expect:
    """What a right run looks like (the shape is shared by both sets)."""

    result: str
    partial: bool | None = None  # None: the answer's partial flag is not graded
    must: tuple[Fact, ...] = ()
    must_not: tuple[Fact, ...] = ()
    cite: tuple[str, ...] = ()

    @classmethod
    def parse(cls, raw: Any, where: str) -> Expect:
        if not isinstance(raw, dict):
            raise SetError(f"{where}: expect is an object")
        result = raw.get("result")
        if result not in RESULTS:
            raise SetError(f"{where}: expect.result is one of {RESULTS}")
        partial = raw.get("partial")
        if partial is not None and type(partial) is not bool:
            raise SetError(f"{where}: expect.partial is true, false or null")
        if partial is True and result != "answer":
            raise SetError(f"{where}: expect.partial goes only with an answer")
        cite = tuple(_list(raw.get("cite"), where, "expect.cite"))
        if not all(isinstance(c, str) and _TABLE_KEY.fullmatch(c) for c in cite):
            raise SetError(f"{where}: expect.cite holds station/dataset keys")
        try:
            must = tuple(Fact.parse(f) for f in _list(raw.get("must"), where, "expect.must"))
            must_not = tuple(
                Fact.parse(f, alternatives=False)
                for f in _list(raw.get("must_not"), where, "expect.must_not")
            )
        except SetError as exc:
            raise SetError(f"{where}: expect: {exc}") from None
        return cls(result=result, partial=partial, must=must, must_not=must_not, cite=cite)


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    expect: Expect
    station: str | None = None
    turns: tuple[dict[str, str], ...] = ()
    stresses: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: Any, *, kind: str, gaps: set[str], label: str) -> Question:
        """One question. Errors name it by ``label``, never by its text."""
        where = f"question {label}"
        if not isinstance(raw, dict):
            raise SetError(f"{where} is not a JSON object")
        qid = raw.get("id")
        if not isinstance(qid, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", qid):
            raise SetError(f"{where} needs an id of 1 to 64 letters, digits, - _ or .")
        question = _text(raw.get("question"), where, MAX_QUESTION_CHARS)
        station = raw.get("station")
        if station is not None:
            station = _text(station, f"{where}: station", MAX_STATION_CHARS)
        stresses: tuple[str, ...] = ()
        own_gaps: tuple[str, ...] = ()
        if kind == "made-up":
            stresses = tuple(_list(raw.get("stresses"), where, "stresses"))
            if not set(stresses) <= set(REASON_CODES):
                raise SetError(f"{where}: stresses must be reason codes of the answer check")
            own_gaps = tuple(_list(raw.get("gaps"), where, "gaps"))
            if not set(own_gaps) <= gaps:
                raise SetError(f"{where}: gaps must be ones the set's metadata describes")
        return cls(
            id=qid,
            question=question,
            expect=Expect.parse(raw.get("expect"), where),
            station=station,
            turns=_turns(raw.get("turns"), where),
            stresses=stresses,
            gaps=own_gaps,
        )


@dataclass(frozen=True)
class QuestionSet:
    kind: str  # "made-up" or "local"
    questions: tuple[Question, ...]
    says_so: tuple[str, ...] = DEFAULT_SAYS_SO
    excluded_codes: Mapping[str, str] = field(default_factory=dict)
    gaps: Mapping[str, str] = field(default_factory=dict)

    @property
    def ids(self) -> list[str]:
        return [q.id for q in self.questions]

    @property
    def by_id(self) -> dict[str, Question]:
        return {q.id: q for q in self.questions}


def _str_map(value: Any, name: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in value.items()
    ):
        raise SetError(f"{name} maps names to non-empty text")
    return dict(value)


def parse_question_set(raw: Any, *, kind: str) -> QuestionSet:
    """A question set from parsed JSON. A local set's errors name questions by position."""
    if not isinstance(raw, dict):
        raise SetError("a question set is a JSON object")
    says_so = raw.get("says_so", list(DEFAULT_SAYS_SO))
    if not isinstance(says_so, (list, tuple)) or not all(isinstance(m, str) and m for m in says_so):
        raise SetError("says_so is a list of words that say an answer is partial")
    excluded: dict[str, str] = {}
    gaps: dict[str, str] = {}
    if kind == "made-up":
        excluded = _str_map(raw.get("excluded_reason_codes"), "excluded_reason_codes")
        if not set(excluded) <= set(REASON_CODES):
            raise SetError("excluded_reason_codes must name reason codes of the answer check")
        gaps = _str_map(raw.get("gaps"), "gaps")
    items = raw.get("questions")
    if not isinstance(items, list) or not items:
        raise SetError("a question set holds at least one question")
    questions = []
    for n, item in enumerate(items, start=1):
        label = f"#{n}"
        if kind == "made-up" and isinstance(item, dict) and isinstance(item.get("id"), str):
            label = item["id"]
        questions.append(Question.from_dict(item, kind=kind, gaps=set(gaps), label=label))
    if len({q.id for q in questions}) != len(questions):
        raise SetError("question ids must be unique")
    return QuestionSet(
        kind=kind,
        questions=tuple(questions),
        says_so=tuple(says_so),
        excluded_codes=excluded,
        gaps=gaps,
    )


def load_question_set(path: Path) -> QuestionSet:
    """A made-up question file, for the stand-in."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise SetError(f"the question file can't be read ({type(exc).__name__})") from None
    except ValueError:
        raise SetError("the question file is not JSON") from None
    if not isinstance(raw, dict) or raw.get("set") != "made-up":
        raise SetError('the stand-in asks made-up questions only: a file with "set": "made-up"')
    return parse_question_set(raw, kind="made-up")


# --- runs and grading ----------------------------------------------------------------


@dataclass
class Run:
    """One question asked once. Content (question, statements) lives only in the report."""

    round: int
    question_id: str
    outcome: str  # "answer", a stream error code, a refusal code, or "dropped"
    status: int  # the ask's HTTP status
    question: str = ""  # its wording in that round
    statements: list[dict[str, Any]] = field(default_factory=list)
    reads: list[dict[str, Any]] = field(default_factory=list)
    first_step_ms: int | None = None
    end_ms: int | None = None  # to the answer or error (or the refusal)
    total_ms: int | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    model: str | None = None
    tries: int | None = None
    read_bytes: int | None = None
    # From the stream's end line: each refused try's codes, and what ended a
    # question without an answer. Empty when there was none, and in reports
    # written before they were recorded.
    refused: str = ""
    stop: str = ""
    # The local target only: each answer the check refused, whole (see
    # _refused_answer). Never printed, and never kept for the stand-in.
    refused_answers: list[dict[str, Any]] = field(default_factory=list)
    dropped: bool = False  # the stream ended without done
    grade: str | None = None
    says_so: bool | None = None
    missing: list[str] = field(default_factory=list)
    forbidden: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Run:
        names = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in names})


@dataclass(frozen=True)
class Grade:
    grade: str
    says_so: bool
    missing: list[str]
    forbidden: list[str]
    note: str = ""


def _statement_texts(run: Run) -> list[str]:
    return [
        normalise(s["text"])
        for s in run.statements
        if isinstance(s, dict) and isinstance(s.get("text"), str)
    ]


def _flagged_partial(run: Run) -> bool:
    return any(isinstance(s, dict) and s.get("partial") is True for s in run.statements)


def _cited_tables(run: Run) -> set[str]:
    """Tables the answer cites: each source's station and dataset, and its row's ref."""
    tables = set()
    for statement in run.statements:
        if not isinstance(statement, dict):
            continue
        for source in statement.get("sources") or ():
            if not isinstance(source, dict):
                continue
            station, dataset = source.get("station"), source.get("dataset")
            if isinstance(station, str) and isinstance(dataset, str):
                tables.add(f"{station}/{dataset}")
            ref = source.get("ref")
            if isinstance(ref, str) and ref.count("/") >= 2:
                tables.add(ref.rsplit("/", 1)[0])
    return tables


def grade_run(question: Question, run: Run, says_so_markers: Sequence[str]) -> Grade:
    """Grade one run against its question's ``expect`` (see the module docstring)."""
    expect = question.expect
    texts = _statement_texts(run)
    flagged = _flagged_partial(run)
    markers = [normalise(marker) for marker in says_so_markers]
    says_so = flagged or any(bounded_in(m, text) for m in markers for text in texts)
    forbidden = [f.label for f in expect.must_not if any(f.matches(t) for t in texts)]
    if forbidden:
        return Grade("wrong", says_so, [], forbidden)
    if expect.result == "not_supported":
        if run.outcome == "answer":
            return Grade("wrong", says_so, [], [], "answered where not_supported is expected")
        if run.outcome == "not_supported":
            return Grade("right", True, [], [])
        return Grade("miss", True, [], [], f"no answer: {run.outcome}")
    if run.outcome != "answer":
        return Grade("miss", True, [], [], f"no answer: {run.outcome}")
    missing = [f.label for f in expect.must if not any(f.matches(t) for t in texts)]
    cited = _cited_tables(run)
    missing += [f"cite {table}" for table in expect.cite if table not in cited]
    if expect.partial is not None and flagged != expect.partial:
        missing.append("flagged partial" if flagged else "not flagged partial")
    return Grade("partial" if missing else "right", says_so, missing, [])


def apply_grade(run: Run, grade: Grade) -> None:
    run.grade = grade.grade
    run.says_so = grade.says_so
    run.missing = list(grade.missing)
    run.forbidden = list(grade.forbidden)
    run.note = grade.note


# --- the summary and the pass mark ------------------------------------------------------


@dataclass(frozen=True)
class QuestionSummary:
    id: str
    runs: int
    right: int
    partial: int
    wrong: int
    miss: int
    ungraded: int  # no grade yet, or a partial whose says_so is unknown
    unsaid: int  # partial runs that don't say so
    errors: int  # runs that ended without an answer
    mean_first_step_ms: int | None
    mean_end_ms: int | None
    slowest_end_ms: int | None
    mean_tokens: int
    max_tokens: int

    @property
    def graded(self) -> int:
        return self.runs - self.ungraded


def _mean(values: Sequence[int]) -> int | None:
    return round(sum(values) / len(values)) if values else None


def summarise(question_ids: Sequence[str], runs: Sequence[Run]) -> list[QuestionSummary]:
    """Per question: grade counts, errors, time to first step and to the end, tokens."""
    out = []
    for qid in question_ids:
        mine = [r for r in runs if r.question_id == qid]
        grades = [r.grade for r in mine]
        ends = [r.end_ms for r in mine if r.end_ms is not None]
        firsts = [r.first_step_ms for r in mine if r.first_step_ms is not None]
        tokens = [r.tokens for r in mine]
        out.append(
            QuestionSummary(
                id=qid,
                runs=len(mine),
                right=grades.count("right"),
                partial=grades.count("partial"),
                wrong=grades.count("wrong"),
                miss=grades.count("miss"),
                ungraded=sum(
                    r.grade not in GRADES or (r.grade == "partial" and r.says_so is None)
                    for r in mine
                ),
                unsaid=sum(r.grade == "partial" and r.says_so is False for r in mine),
                errors=sum(r.outcome != "answer" for r in mine),
                mean_first_step_ms=_mean(firsts),
                mean_end_ms=_mean(ends),
                slowest_end_ms=max(ends) if ends else None,
                mean_tokens=_mean(tokens) or 0,
                max_tokens=max(tokens, default=0),
            )
        )
    return out


@dataclass(frozen=True)
class PassMark:
    questions: int
    questions_required: int
    runs: int
    runs_required: int

    @property
    def scaled(self) -> bool:
        return (self.questions, self.runs) != (REAL_QUESTIONS, REAL_RUNS)

    def describe(self) -> str:
        text = (
            f"no wrong run, every partial answer says so, and at least "
            f"{self.questions_required} of {self.questions} questions fully right in "
            f"{self.runs_required} of their {self.runs} runs"
        )
        if self.scaled:
            text += (
                f" (scaled from {REAL_QUESTIONS_REQUIRED} of {REAL_QUESTIONS} questions in "
                f"{REAL_RUNS_REQUIRED} of {REAL_RUNS} runs, rounding up)"
            )
        return text


def pass_mark_for(questions: int, runs: int) -> PassMark:
    """The pass mark for ``questions`` questions run ``runs`` times, scaled from 19/24 and 4/5."""
    return PassMark(
        questions=questions,
        questions_required=math.ceil(REAL_QUESTIONS_REQUIRED * questions / REAL_QUESTIONS),
        runs=runs,
        runs_required=math.ceil(REAL_RUNS_REQUIRED * runs / REAL_RUNS),
    )


@dataclass(frozen=True)
class Verdict:
    status: str  # "pass", "fail", "short" (already can't pass) or "incomplete"
    reasons: tuple[str, ...] = ()


def verdict(mark: PassMark, summaries: Sequence[QuestionSummary], repeat: int) -> Verdict:
    """The pass mark over graded runs. ``short`` means it can no longer pass."""
    reasons = []
    wrong = sum(s.wrong for s in summaries)
    unsaid = sum(s.unsaid for s in summaries)
    if wrong:
        reasons.append(f"{wrong} wrong run{'' if wrong == 1 else 's'}")
    if unsaid:
        reasons.append(f"{unsaid} partial run{'' if unsaid == 1 else 's'} that don't say so")
    reachable = sum(s.right + max(repeat - s.graded, 0) >= mark.runs_required for s in summaries)
    if reachable < mark.questions_required:
        reasons.append(
            f"at most {reachable} of {mark.questions} questions can be fully right in "
            f"{mark.runs_required} of {repeat} runs; {mark.questions_required} are needed"
        )
    complete = all(s.graded >= repeat for s in summaries)
    if reasons:
        return Verdict("fail" if complete else "short", tuple(reasons))
    return Verdict("pass" if complete else "incomplete")


# --- the token budget --------------------------------------------------------------


@dataclass
class Budget:
    """``--stop-after``: tokens this invocation may spend before it stops starting runs."""

    limit: int | None
    spent: int = 0

    def add(self, tokens: int) -> None:
        self.spent += tokens

    @property
    def exhausted(self) -> bool:
        return self.limit is not None and self.spent >= self.limit


# --- the output guard -----------------------------------------------------------------


class OutputError(Exception):
    """A path the runner must not write to, or read a report from: inside the repository."""


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() or None


def repo_roots() -> tuple[Path, ...]:
    """Every folder that counts as the repository: this checkout, git's top level, and,
    from a worktree, the main checkout that holds it."""
    roots = {ROOT.resolve()}
    if top := _git("rev-parse", "--show-toplevel"):
        roots.add(Path(top).resolve())
    if common := _git("rev-parse", "--git-common-dir"):
        common_dir = (ROOT / common).resolve()
        if common_dir.name == ".git":
            roots.add(common_dir.parent)
    return tuple(sorted(roots))


def check_outside_repo(path: Path, roots: Sequence[Path]) -> Path:
    """``path`` resolved, symlinks and ``..`` included, or :class:`OutputError` if it is
    inside any of ``roots``."""
    resolved = Path(path).expanduser().resolve()
    for root in roots:
        if resolved == root or root in resolved.parents:
            raise OutputError(
                f"refusing {resolved}: it is inside the repository ({root}). "
                "Reports go outside the repository, never into it."
            )
    return resolved


def default_output_dir(
    *,
    platform: str = sys.platform,
    env: Mapping[str, str] = os.environ,
    home: Path | None = None,
) -> Path:
    """The user cache folder: ``~/Library/Caches`` on macOS, else ``$XDG_CACHE_HOME`` or
    ``~/.cache``."""
    home = home if home is not None else Path.home()
    if platform == "darwin":
        base = home / "Library" / "Caches"
    else:
        base = Path(env["XDG_CACHE_HOME"]) if env.get("XDG_CACHE_HOME") else home / ".cache"
    return base / "channel-partner-ask-eval"


def _write_private(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically, readable by its owner only."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with contextlib.suppress(FileNotFoundError):
        tmp.unlink()
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


# --- the report ---------------------------------------------------------------------

REPORT_KIND = "partner-ask-eval-report"
REPORT_VERSION = 1


class ReportError(Exception):
    """A report that can't be resumed or summarised."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _check_run(n: int, raw: Any, ids: Sequence[str]) -> None:
    """One run of a report, which a person may have edited: refuse anything off-shape."""
    if not isinstance(raw, dict):
        raise ReportError(f"run {n} is not an object")
    for name, kind in (("round", int), ("status", int), ("outcome", str)):
        if type(raw.get(name)) is not kind:
            raise ReportError(f"run {n}: {name} is missing or of another type")
    if raw.get("question_id") not in ids:
        raise ReportError(f"run {n}: question_id is not one of the report's questions")
    if raw.get("grade") not in (*GRADES, None):
        raise ReportError(f"run {n}: grade must be right, partial, wrong, miss or null")
    if raw.get("says_so") is not None and type(raw.get("says_so")) is not bool:
        raise ReportError(f"run {n}: says_so must be true, false or null")
    for name in ("refused", "stop"):
        if type(raw.get(name, "")) is not str:
            raise ReportError(f"run {n}: {name} must be text")


class Report:
    """The JSON report, plus a Markdown sheet beside it. Saved after every run."""

    def __init__(self, path: Path, data: dict[str, Any]) -> None:
        self.path = path
        self.data = data

    @classmethod
    def new(
        cls, out_dir: Path, qset: QuestionSet, *, target: str, repeat: int, model: str
    ) -> Report:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = Path(out_dir).expanduser() / f"partner-ask-eval-{qset.kind}-{target}-{stamp}.json"
        data = {
            "kind": REPORT_KIND,
            "version": REPORT_VERSION,
            "set": {"kind": qset.kind, "ids": qset.ids},
            "target": target,
            "repeat": repeat,
            "model": model,
            "created_at": _now(),
            "updated_at": None,
            "pass_mark": pass_mark_for(len(qset.questions), repeat).describe(),
            "tokens": {"in": 0, "out": 0},
            "stopped": None,
            "starts": [],
            "runs": [],
        }
        return cls(path, data)

    @classmethod
    def load(cls, path: Path, roots: Sequence[Path]) -> Report:
        resolved = check_outside_repo(path, roots)
        try:
            data = json.loads(resolved.read_text(encoding="utf-8"))
        except OSError as exc:
            raise ReportError(f"the report can't be read ({type(exc).__name__})") from None
        except ValueError:
            raise ReportError("the report is not JSON") from None
        if (
            not isinstance(data, dict)
            or data.get("kind") != REPORT_KIND
            or data.get("version") != REPORT_VERSION
            or not isinstance(data.get("runs"), list)
            or not isinstance(data.get("set"), dict)
            or not isinstance(data["set"].get("ids"), list)
        ):
            raise ReportError("not a partner-ask eval report of this version")
        data.setdefault("starts", [])
        for n, raw in enumerate(data["runs"], start=1):
            _check_run(n, raw, data["set"]["ids"])
        return cls(resolved, data)

    @property
    def sheet_path(self) -> Path:
        return self.path.with_suffix(".md")

    @property
    def kind(self) -> str:
        return str(self.data["set"]["kind"])

    @property
    def ids(self) -> list[str]:
        return list(self.data["set"]["ids"])

    @property
    def repeat(self) -> int:
        return int(self.data["repeat"])

    @property
    def runs(self) -> list[Run]:
        return [Run.from_dict(raw) for raw in self.data["runs"]]

    def completed(self) -> set[tuple[int, str]]:
        return {(r.round, r.question_id) for r in self.runs}

    def check_resumes(self, ids: Sequence[str], target: str) -> None:
        if sorted(ids) != sorted(self.ids):
            raise ReportError("the question ids differ from the report's")
        if self.data.get("target") != target:
            raise ReportError(f"the report was made with the {self.data.get('target')} target")

    def add(self, run: Run) -> None:
        self.data["runs"].append(run.to_dict())
        tokens = self.data["tokens"]
        tokens["in"] += run.tokens_in
        tokens["out"] += run.tokens_out

    def stop(self, reason: str | None, **detail: Any) -> None:
        self.data["stopped"] = None if reason is None else {"reason": reason, **detail}

    def save(self, roots: Sequence[Path]) -> None:
        path = check_outside_repo(self.path, roots)
        sheet = check_outside_repo(self.sheet_path, roots)
        folder = path.parent
        if not folder.exists():
            folder.mkdir(parents=True, mode=0o700)
            os.chmod(folder, 0o700)
        self.path = path
        self.data["updated_at"] = _now()
        _write_private(path, json.dumps(self.data, indent=2, ensure_ascii=False) + "\n")
        _write_private(sheet, render_sheet(self))


# --- the summary, as text -----------------------------------------------------------


def _seconds(ms: int | None) -> str:
    return "-" if ms is None else f"{ms / 1000:.1f}"


def summary_table(labels: Sequence[str], summaries: Sequence[QuestionSummary]) -> list[str]:
    """The per-question summary as fixed-width lines: counts, seconds and tokens only."""
    head = (
        f"{'question':<20} {'runs':>4} {'right':>5} {'part':>4} {'wrong':>5} {'miss':>4} "
        f"{'todo':>4} {'step s':>6} {'mean s':>6} {'max s':>6} {'tok mean':>9} {'tok max':>9}"
    )
    lines = [head, "-" * len(head)]
    for label, s in zip(labels, summaries, strict=True):
        lines.append(
            f"{label[:20]:<20} {s.runs:>4} {s.right:>5} {s.partial:>4} {s.wrong:>5} "
            f"{s.miss:>4} {s.ungraded:>4} {_seconds(s.mean_first_step_ms):>6} "
            f"{_seconds(s.mean_end_ms):>6} {_seconds(s.slowest_end_ms):>6} "
            f"{s.mean_tokens:>9,} {s.max_tokens:>9,}"
        )
    return lines


def report_verdict(report: Report) -> tuple[PassMark, list[QuestionSummary], Verdict]:
    mark = pass_mark_for(len(report.ids), report.repeat)
    summaries = summarise(report.ids, report.runs)
    return mark, summaries, verdict(mark, summaries, report.repeat)


def _labels(report: Report) -> list[str]:
    """Question labels for anything printed: made-up ids, or positions for a local set."""
    if report.kind == "made-up":
        return report.ids
    return [f"#{n}" for n in range(1, len(report.ids) + 1)]


def _source_text(source: Mapping[str, Any]) -> str:
    if source.get("tool") == "map":
        return f"{source.get('read')} map clock {source.get('now')}"
    ref = f" ref {source['ref']}" if source.get("ref") else ""
    counts = f" given {source.get('given')} of {source.get('total')}"
    complete = "" if source.get("complete") else " (incomplete)"
    return (
        f"{source.get('read')} rows {source.get('station')}/{source.get('dataset')} "
        f"\u201c{source.get('title')}\u201d{ref}{counts}{complete}"
    )


def _why(run: Run) -> list[str]:
    """Why a run ended as it did, from the stream's end line: codes only."""
    return [
        f"{name} {value}" for name, value in (("refused", run.refused), ("stop", run.stop)) if value
    ]


def _refused_texts(kept: Mapping[str, Any]) -> list[str]:
    """A refused answer's statements as the sheet shows them: each one's text, or
    its JSON when it has no text, whatever shape the model sent."""
    statements = kept.get("statements")
    items = statements if isinstance(statements, list) else [statements]
    return [
        str(item["text"])
        if isinstance(item, dict) and "text" in item
        else json.dumps(item, ensure_ascii=False)
        for item in items
    ]


def render_sheet(report: Report) -> str:
    """The Markdown sheet: summary, verdict, then every run with its statements.

    It holds question and answer text, so, like the JSON, it is only ever
    written outside the repository.
    """
    mark, summaries, outcome = report_verdict(report)
    data = report.data
    reasons = f": {'; '.join(outcome.reasons)}" if outcome.reasons else ""
    lines = [
        f"# Partner ask eval: {report.kind} set, {data['target']} target",
        "",
        f"- Report: `{report.path.name}`",
        f"- Rounds: {report.repeat} · Model: {data['model']} · Runs: {len(data['runs'])} · "
        f"Tokens: {data['tokens']['in']:,} in, {data['tokens']['out']:,} out",
        f"- Pass mark: {mark.describe()}",
        f"- Verdict: **{outcome.status}**{reasons}",
    ]
    if data.get("stopped"):
        lines.append(f"- Stopped: {json.dumps(data['stopped'])}")
    lines += [
        "",
        "Grades are the runner's. To correct one, edit the run's `grade` (`right`, `partial`, "
        "`wrong` or `miss`) or `says_so` in the JSON report, then run "
        f"`uv run python scripts/partner_ask_eval.py --summarize {report.path}`.",
        "",
        "## Summary",
        "",
        "```",
        *summary_table(report.ids, summaries),
        "```",
        "",
        "## Runs",
    ]
    runs = report.runs
    for qid in report.ids:
        lines += ["", f"### {qid}"]
        for run in (r for r in runs if r.question_id == qid):
            size = sum(read.get("bytes") or 0 for read in run.reads)
            says = {True: "yes", False: "no", None: "-"}[run.says_so]
            lines += [
                "",
                f"**Round {run.round}** · {run.outcome} · first step "
                f"{_seconds(run.first_step_ms)} s · end {_seconds(run.end_ms)} s · "
                f"tokens {run.tokens:,} · reads {len(run.reads)} ({size:,} bytes)"
                + "".join(f" · {part}" for part in _why(run)),
                "",
                f"> {run.question}",
                "",
                f"grade: {run.grade} · says so: {says}",
            ]
            if run.missing:
                lines.append(f"missing: {', '.join(run.missing)}")
            if run.forbidden:
                lines.append(f"forbidden: {', '.join(run.forbidden)}")
            if run.note:
                lines.append(f"note: {run.note}")
            for n, statement in enumerate(run.statements, start=1):
                partial = " (partial)" if statement.get("partial") else ""
                lines.append(f"{n}. {statement.get('text')}{partial}")
                for source in statement.get("sources") or ():
                    lines.append(f"   - {_source_text(source)}")
            for kept in run.refused_answers:
                codes = ", ".join(kept.get("codes") or ()) or "-"
                lines += ["", f"refused (check {kept.get('check', '?')}): {codes}"]
                lines += [f"   {n}. {text}" for n, text in enumerate(_refused_texts(kept), start=1)]
    return "\n".join(lines) + "\n"


# --- the stream, as the partner app sees it --------------------------------------------

ASK_PATH = "/api/ask"
_CODE = re.compile(r"[a-z_]{1,40}")


def _refusal_code(body: bytes) -> str:
    """A refusal's ``code`` (contract rule 1.3), or ``unavailable`` for any other body."""
    try:
        parsed = json.loads(body)
    except ValueError:
        return "unavailable"
    code = parsed.get("code") if isinstance(parsed, dict) else None
    return code if isinstance(code, str) and _CODE.fullmatch(code) else "unavailable"


class StreamReader:
    """Reads the ask stream as it arrives and times it: the first ``step``, and the
    ``answer`` or ``error``. Frames are ``data: <json>`` lines and a blank line;
    comment lines (``: keep-alive``) are skipped (contract v1 §7)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._started = clock()
        self._buffer = b""
        self.events: list[dict[str, Any]] = []
        self.first_step: float | None = None
        self.end: float | None = None
        self.done = False

    def feed(self, chunk: bytes) -> None:
        self._buffer += chunk
        while b"\n\n" in self._buffer:
            block, self._buffer = self._buffer.split(b"\n\n", 1)
            for line in block.split(b"\n"):
                if line.startswith(b"data: "):
                    with contextlib.suppress(ValueError):
                        self._event(json.loads(line[6:]))

    def _event(self, event: Any) -> None:
        if not isinstance(event, dict):
            return
        now = self._clock()
        kind = event.get("type")
        if kind == "step" and self.first_step is None:
            self.first_step = now
        elif kind in ("answer", "error") and self.end is None:
            self.end = now
        elif kind == "done":
            self.done = True
        self.events.append(event)

    def _ms(self, moment: float | None) -> int | None:
        return None if moment is None else round((moment - self._started) * 1000)

    def run(
        self, *, round_no: int, question_id: str, status: int, body: bytes, capture: Any
    ) -> Run:
        finished = self._clock()
        end: float | None
        if status != 200:
            outcome, statements, end = _refusal_code(body), [], finished
        else:
            answer = next((e for e in self.events if e.get("type") == "answer"), None)
            error = next((e for e in self.events if e.get("type") == "error"), None)
            statements = list(answer.get("statements") or []) if answer else []
            if answer is not None:
                outcome = "answer"
            elif error is not None and isinstance(error.get("code"), str):
                outcome = error["code"]
            else:
                outcome = "dropped"
            end = self.end
        report = dict(capture.ctx.report) if capture is not None and capture.ctx else {}
        return Run(
            round=round_no,
            question_id=question_id,
            outcome=outcome,
            status=status,
            statements=statements,
            reads=list(capture.reads) if capture is not None else [],
            first_step_ms=self._ms(self.first_step),
            end_ms=self._ms(end),
            total_ms=self._ms(finished),
            tokens_in=int(report.get("tokens_in", 0)),
            tokens_out=int(report.get("tokens_out", 0)),
            model=report.get("model"),  # type: ignore[arg-type]
            tries=report.get("tries"),  # type: ignore[arg-type]
            read_bytes=report.get("read_bytes"),  # type: ignore[arg-type]
            refused=str(report.get("refused", "")),
            stop=str(report.get("stop", "")),
            refused_answers=list(capture.refused_answers) if capture is not None else [],
            dropped=status == 200 and not self.done,
        )


ASGIApp = Callable[..., Awaitable[None]]


async def post_asgi(
    app: ASGIApp,
    path: str,
    headers: Mapping[str, str],
    body: bytes,
    on_chunk: Callable[[bytes], None],
) -> tuple[int, bytes]:
    """POST ``body`` to an in-process ASGI app, handing each body chunk to ``on_chunk``
    as the app sends it.

    httpx's ``ASGITransport`` collects the whole body before it returns, which
    would make the time to the first step the time to the end.
    """
    status = 0
    collected = bytearray()
    complete = asyncio.Event()
    request_sent = False
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()],
        "client": ("127.0.0.1", 0),
        "server": ("127.0.0.1", 443),
    }

    async def receive() -> dict[str, Any]:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        await complete.wait()  # the client stays until the answer is complete
        return {"type": "http.disconnect"}

    async def send(message: Mapping[str, Any]) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = int(message["status"])
        elif message["type"] == "http.response.body":
            chunk = bytes(message.get("body", b""))
            if chunk:
                collected.extend(chunk)
                on_chunk(chunk)
            if not message.get("more_body", False):
                complete.set()

    try:
        await app(scope, receive, send)
    finally:
        complete.set()
    return status, bytes(collected)


# --- the in-process ask app --------------------------------------------------------

MODEL_ENV = "CHANNEL_ASK_MODEL"
_ORIGIN_VERIFY_ENV = ("CHANNEL_ORIGIN_VERIFY_SECRET", "CHANNEL_ORIGIN_VERIFY_PARAM")


class _Capture:
    """One question's measurements from inside the app: the stream's context (whose
    ``report`` the stream's end line logs) and each read's size. Never a row.

    With ``keep_refused`` (the local target only), also each answer the check
    refused, whole, for the report.
    """

    def __init__(self, *, keep_refused: bool = False) -> None:
        self.keep_refused = keep_refused
        self.ctx: Any = None
        self.reads: list[dict[str, Any]] = []
        self.checks = 0
        self.refused_answers: list[dict[str, Any]] = []

    def reset(self) -> None:
        self.ctx = None
        self.reads = []
        self.checks = 0
        self.refused_answers = []


# A refused answer bigger than this is kept as its size alone.
MAX_REFUSED_BYTES = 32_768


def _refused_answer(check: int, submission: Any, result: Any) -> dict[str, Any]:
    """One refused answer for the report: which time the check ran, its codes
    as the stream's end line gives them, its reasons, and the statements as
    the model sent them (or their size, past :data:`MAX_REFUSED_BYTES`, or
    ``unreadable`` when UTF-8 can't hold them). Never raises for odd text,
    so keeping an answer can't change what the check returns."""
    from channel.partner_ask.tools import try_codes

    statements = submission.get("statements") if isinstance(submission, dict) else None
    try:
        size = _compact_size(statements)
    except UnicodeEncodeError:  # a lone surrogate: no UTF-8 report could hold it
        statements, size = {"unreadable": True}, 0
    return {
        "check": check,
        "codes": list(try_codes(reason.code for reason in result.reasons)),
        "reasons": [
            {"code": r.code, "statement": r.statement, "fact": r.fact} for r in result.reasons
        ],
        "statements": statements if size <= MAX_REFUSED_BYTES else {"too_long_bytes": size},
    }


def _compact_size(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


class _MeasuredReads:
    """The app's read client for one question, recording each read's tool, station,
    table, size and outcome as it goes. Never an argument's other values or a row."""

    def __init__(self, inner: Any, capture: _Capture) -> None:
        self._inner = inner
        self._capture = capture

    async def __aenter__(self) -> _MeasuredReads:
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *exc: Any) -> Any:
        return await self._inner.__aexit__(*exc)

    @property
    def reads_made(self) -> int:
        return int(self._inner.reads_made)

    async def list_tools(self) -> None:
        await self._inner.list_tools()

    async def call(self, tool: str, arguments: dict[str, Any]) -> Any:
        from channel.partner_ask.errors import StreamStop

        def key(name: str) -> str | None:
            value = arguments.get(name)
            return value if isinstance(value, str) else None

        entry: dict[str, Any] = {
            "read": f"r{len(self._capture.reads) + 1}",
            "tool": "map" if tool == "station_map" else "rows",
            "station": key("station"),
            "dataset": key("id"),
            "bytes": None,
            "outcome": "pending",
        }
        self._capture.reads.append(entry)
        try:
            answer = await self._inner.call(tool, arguments)
        except StreamStop as stop:
            entry["outcome"] = stop.code
            raise
        except Exception as exc:
            entry["outcome"] = type(exc).__name__
            raise
        if answer.error is not None:
            entry["outcome"] = answer.error.code
            return answer
        structured = answer.structured or {}
        entry.update(outcome="ok", bytes=_compact_size(structured))
        if entry["tool"] == "rows":
            entry.update(total=structured.get("total"), complete=structured.get("complete"))
        return answer


async def _no_metric() -> None:
    """Stands in for the swap's alarm metric: an eval run emits no CloudWatch data."""


@contextlib.contextmanager
def _app_hooks(app_mod: Any, capture: _Capture, model: str | None) -> Iterator[None]:
    """Hook the in-process ask app for measuring, and restore it after.

    - its answerer is the real one, with the question's context kept for ``report``
    - its check is the real one, with each refused answer kept when ``capture`` asks
    - its read client is the real one (or the stand-in's), measured
    - no origin-secret check (there is no CloudFront in-process), no metric
    - ``CHANNEL_ASK_MODEL`` from ``--model`` when given
    """
    from channel.partner_ask import agent as agent_mod
    from channel.partner_ask import swap as swap_mod
    from channel.partner_ask import tools as tools_mod

    def answerer(ctx: Any) -> Any:
        capture.ctx = ctx
        return agent_mod.ask_answerer(ctx)

    real_check = tools_mod.check_answer

    def check_answer(submission: Any, *args: Any, **kwargs: Any) -> Any:
        result = real_check(submission, *args, **kwargs)
        capture.checks += 1
        if capture.keep_refused and not result.ok:
            capture.refused_answers.append(_refused_answer(capture.checks, submission, result))
        return result

    inner = app_mod.ReadClient
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.dict(os.environ))
        for name in _ORIGIN_VERIFY_ENV:
            os.environ.pop(name, None)
        if model:
            os.environ[MODEL_ENV] = model
        stack.enter_context(mock.patch.object(app_mod, "_answerer", answerer))
        stack.enter_context(mock.patch.object(tools_mod, "check_answer", check_answer))
        stack.enter_context(
            mock.patch.object(
                app_mod,
                "ReadClient",
                lambda *args, **kwargs: _MeasuredReads(inner(*args, **kwargs), capture),
            )
        )
        stack.enter_context(
            mock.patch.object(swap_mod, "record_partner_ask_swap_client_invalid", _no_metric)
        )
        yield


@dataclass
class RoundLink:
    """One round's partner: how to get a pass 1, the browser origin to ask from, and
    the round's questions, as read at its start."""

    app: Any  # the ask app's module
    capture: _Capture
    mint: Callable[[], Awaitable[str]]
    app_origin: str
    questions: QuestionSet


async def ask_once(
    link: RoundLink,
    question: Question,
    round_no: int,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> Run:
    """Ask one question through the in-process app, as the partner's browser would."""
    pass1 = await link.mint()
    link.capture.reset()
    # The app's per-person backstop (6 a minute) guards a deployed function; an
    # eval measures answers, so each question starts the app's state afresh.
    link.app._reset_state()
    body = json.dumps(
        {
            "v": 1,
            "pass": pass1,
            "question": question.question,
            "station": question.station,
            "turns": list(question.turns),
        }
    ).encode()
    headers = {"origin": link.app_origin, "content-type": "application/json"}
    reader = StreamReader(clock)
    status, raw = await post_asgi(link.app.app, ASK_PATH, headers, body, reader.feed)
    run = reader.run(
        round_no=round_no,
        question_id=question.id,
        status=status,
        body=raw,
        capture=link.capture,
    )
    run.question = question.question
    return run


def _check_ids(questions: QuestionSet, report: Report) -> None:
    if sorted(questions.ids) != sorted(report.ids):
        raise QuestionsChanged(
            "the question ids changed since the report began; ids must stay the same in every round"
        )


# --- the stand-in target ----------------------------------------------------------


class StandInTarget:
    """Channel's ask app and agent, in-process, wired to the stand-in partner.

    A fresh stand-in each round, on its made-up data at its fixed clock, and
    the question file read afresh. Only the model is real.
    """

    name = "stand-in"

    def __init__(self, questions_path: Path = MADE_UP_SET, *, model: str | None = None) -> None:
        self.questions_path = Path(questions_path)
        self.model = model

    @contextlib.asynccontextmanager
    async def round(self, round_no: int, report: Report) -> AsyncIterator[RoundLink]:
        from channel.partner_ask import app as app_mod
        from tests.partner_ask_fake import FakePartner, default_data

        questions = load_question_set(self.questions_path)
        _check_ids(questions, report)
        fake = FakePartner(data=default_data())
        fake.daily_limit = 10**6  # the eval measures answers, not the stand-in's day limit
        capture = _Capture()

        async def mint() -> str:
            return fake.mint_pass1()

        with fake.wired(app_mod), _app_hooks(app_mod, capture, self.model):
            yield RoundLink(
                app=app_mod,
                capture=capture,
                mint=mint,
                app_origin=fake.app_origin,
                questions=questions,
            )


# --- the local partner target ----------------------------------------------------------

# The partner's local copy allows at most this many passes a minute.
MINT_LIMIT = 10
MINT_WINDOW_SECONDS = 60.0
MINT_TIMEOUT_SECONDS = 10.0
MAX_PASS_BYTES = 2048  # contract v1 §2

_LOCAL_ORIGIN = re.compile(r"http://(?:localhost|127\.0\.0\.1):[0-9]{1,5}")
_HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
# Headers the runner sets itself, or that only the HTTP client may set.
_RESERVED_HEADERS = frozenset({"cookie", "host", "content-length", "transfer-encoding"})


def _printable(value: Any, *, spaces: bool = False) -> bool:
    """Non-empty printable ASCII, so it can't break a header (no CR or LF)."""
    low = " " if spaces else "!"
    return isinstance(value, str) and bool(value) and all(low <= ch <= "~" for ch in value)


@dataclass(frozen=True)
class LocalFile:
    """The local partner file, validated. Its secret, cookie, headers and questions
    never print."""

    issuer: str
    app_origin: str
    ask_address: str
    mint_path: str
    shared_secret: str = field(repr=False)
    mint_headers: Mapping[str, str] = field(repr=False)
    cookie: str = field(repr=False)
    questions: QuestionSet = field(repr=False)

    def settings_json(self) -> str:
        """Channel's ``CHANNEL_PARTNER_ASK_SETTINGS`` for this start."""
        return json.dumps(
            {
                "enabled": True,
                "issuer": self.issuer,
                "ask_address": self.ask_address,
                "app_origin": self.app_origin,
                "shared_secret": self.shared_secret,
            }
        )


def _local_field_error(name: str, rule: str) -> LocalFileError:
    return LocalFileError(f"the local partner's file: {name} {rule}")


def _parse_mint(raw: Any) -> tuple[str, dict[str, str], str]:
    if not isinstance(raw, dict):
        raise _local_field_error("mint", "must be {path, headers, cookie}")
    path = raw.get("path")
    if not isinstance(path, str) or not _printable(path) or not path.startswith("/"):
        raise _local_field_error("mint.path", "must be a path starting with /")
    headers = raw.get("headers", {})
    if not isinstance(headers, dict):
        raise _local_field_error("mint.headers", "must map header names to values")
    for name, value in headers.items():
        if not _HEADER_NAME.fullmatch(name) or name.lower() in _RESERVED_HEADERS:
            raise _local_field_error("mint.headers", "holds a name a header can't have")
        if not _printable(value, spaces=True):
            raise _local_field_error("mint.headers", "holds a value a header can't carry")
    cookie = raw.get("cookie")
    if not isinstance(cookie, str) or not _printable(cookie, spaces=True):
        raise _local_field_error("mint.cookie", "must be the signed-in cookie text")
    return path, dict(headers), cookie


def read_local_file(path_text: str | None, roots: Sequence[Path]) -> LocalFile:
    """Read and check the local partner file. Read again at the start of every round.

    Refused unless it is a regular file outside the repository, owned by this
    user and readable by its owner only (mode 0600 or tighter), for a partner
    on this machine, with settings Channel itself would accept and questions
    of the shared shape.
    """
    if not path_text:
        raise LocalFileError(
            f"set {LOCAL_FILE_ENV} to the local partner's file: outside the repository, mode 0600"
        )
    try:
        resolved = Path(path_text).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        raise LocalFileError(
            f"the local partner's file named by {LOCAL_FILE_ENV} is missing"
        ) from None
    try:
        check_outside_repo(resolved, roots)
    except OutputError:
        raise LocalFileError("the local partner's file must sit outside the repository") from None
    info = resolved.stat()
    if not stat.S_ISREG(info.st_mode):
        raise LocalFileError("the local partner's file is not a regular file")
    if info.st_mode & 0o077:
        raise LocalFileError(
            "the local partner's file must be readable by its owner only (mode 0600 or tighter)"
        )
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        raise LocalFileError("the local partner's file must belong to the user running this")
    try:
        raw = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise LocalFileError("the local partner's file is not readable JSON") from None
    if not isinstance(raw, dict):
        raise LocalFileError("the local partner's file must hold a JSON object")
    for name in ("issuer", "app_origin"):
        if not isinstance(raw.get(name), str) or not _LOCAL_ORIGIN.fullmatch(raw[name]):
            raise _local_field_error(name, "must be an http://localhost:<port> origin")
    if not isinstance(raw.get("ask_address"), str):
        raise _local_field_error("ask_address", "must be Channel's ask address")
    mint_path, mint_headers, cookie = _parse_mint(raw.get("mint"))
    try:
        questions = parse_question_set(
            {"questions": raw.get("questions"), "says_so": raw.get("says_so", DEFAULT_SAYS_SO)},
            kind="local",
        )
    except SetError as exc:
        raise LocalFileError(f"the local partner's file: {exc}") from None
    local = LocalFile(
        issuer=raw["issuer"],
        app_origin=raw["app_origin"],
        ask_address=raw["ask_address"],
        mint_path=mint_path,
        shared_secret=raw.get("shared_secret"),  # type: ignore[arg-type]
        mint_headers=mint_headers,
        cookie=cookie,
        questions=questions,
    )
    from channel.partner_ask import settings as partner_settings

    if partner_settings._parse(local.settings_json()).settings is None:
        raise LocalFileError(
            "Channel would not accept the local partner's settings (issuer, ask_address, "
            "app_origin, shared_secret); see the warning above for which"
        )
    return local


class MintPacer:
    """At most ``limit`` passes in any ``window`` seconds: a sliding window."""

    def __init__(
        self,
        limit: int = MINT_LIMIT,
        window: float = MINT_WINDOW_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._sleep = sleep
        self._times: deque[float] = deque()

    async def wait(self) -> None:
        """Return once another pass may be asked for, and count it."""
        while True:
            now = self._clock()
            while self._times and now - self._times[0] >= self._window:
                self._times.popleft()
            if len(self._times) < self._limit:
                self._times.append(now)
                return
            await self._sleep(self._window - (now - self._times[0]))


class MintRefused(Exception):
    """The local partner would not mint a pass 1. ``code`` is its refusal code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Minter:
    """Mints pass 1 from the local partner, once per run, paced.

    ``POST <issuer><mint.path>``, no body, the file's headers and its cookie.
    A 200 is ``{"v": 1, "pass": "<pass 1>", "expires_in": 120}``. Anything
    else raises :class:`MintRefused` with the refusal's code (contract rule
    1.3), or ``unavailable`` for a body of another shape, or ``unreachable``.
    The run stops there: a refusal is never retried.
    """

    def __init__(self, local: LocalFile, *, pacer: MintPacer, transport: Any = None) -> None:
        import httpx

        self._url = f"{local.issuer}{local.mint_path}"
        self._headers = {**local.mint_headers, "cookie": local.cookie}
        self._pacer = pacer
        self._http = httpx.AsyncClient(
            transport=transport,
            follow_redirects=False,
            timeout=MINT_TIMEOUT_SECONDS,
            trust_env=False,  # never send the cookie through a proxy
        )

    async def __aenter__(self) -> Minter:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self._http.aclose()

    async def mint(self) -> str:
        import httpx

        await self._pacer.wait()
        try:
            response = await self._http.post(self._url, headers=self._headers)
        except httpx.HTTPError:
            raise MintRefused("unreachable") from None
        if response.status_code != 200:
            raise MintRefused(_refusal_code(response.content))
        try:
            body = response.json()
        except ValueError:
            raise MintRefused("unavailable") from None
        if not isinstance(body, dict):
            raise MintRefused("unavailable")
        pass1 = body.get("pass")
        if (
            body.get("v") != 1
            or not isinstance(pass1, str)
            or not pass1
            or len(pass1.encode()) > MAX_PASS_BYTES
            or type(body.get("expires_in")) is not int
        ):
            raise MintRefused("unavailable")
        return pass1


@contextlib.contextmanager
def _route_partner(app_mod: Any, transport: Any) -> Iterator[None]:
    """Send the app's three partner calls (key set, swap, reads) through ``transport``.
    Tests only: a real run reaches the local partner over the network."""
    from channel.partner_ask import pass_check, read_client, swap

    async def fetch(url: str) -> dict[str, Any]:
        return await pass_check.fetch_jwks(url, transport=transport)

    seams = {
        "PartnerKeySet": functools.partial(pass_check.PartnerKeySet, fetch=fetch),
        "swap_pass": functools.partial(swap.swap_pass, transport=transport),
        "ReadClient": functools.partial(read_client.ReadClient, transport=transport),
    }
    with contextlib.ExitStack() as stack:
        for name, replacement in seams.items():
            stack.enter_context(mock.patch.object(app_mod, name, replacement))
        yield


class LocalTarget:
    """Channel's ask app, in-process, against the partner app's local copy.

    Every round reads the local file again, questions included, and builds
    Channel's settings from it, so a restarted partner (new port, secret and
    cookie) is picked up and the old ones are never used again.
    """

    name = "local"

    def __init__(
        self,
        *,
        roots: Sequence[Path],
        model: str | None = None,
        env: Mapping[str, str] | None = None,
        partner_transport: Callable[[LocalFile], Any] | None = None,
        mint_transport: Callable[[LocalFile], Any] | None = None,
        pacer: MintPacer | None = None,
    ) -> None:
        self._roots = tuple(roots)
        self.model = model
        self._env = env
        self._partner_transport = partner_transport
        self._mint_transport = mint_transport
        self._pacer = pacer or MintPacer()

    def read_file(self) -> LocalFile:
        env = self._env if self._env is not None else os.environ
        return read_local_file(env.get(LOCAL_FILE_ENV), self._roots)

    @contextlib.asynccontextmanager
    async def round(self, round_no: int, report: Report) -> AsyncIterator[RoundLink]:
        from channel.partner_ask import app as app_mod
        from channel.partner_ask import settings as partner_settings

        local = self.read_file()  # afresh, every round
        _check_ids(local.questions, report)
        report.data["starts"].append({"round": round_no, "issuer": local.issuer})
        capture = _Capture(keep_refused=True)
        mint_transport = self._mint_transport(local) if self._mint_transport else None
        with contextlib.ExitStack() as stack:
            settings_env = {partner_settings.SETTINGS_ENV: local.settings_json()}
            stack.enter_context(mock.patch.dict(os.environ, settings_env))
            stack.callback(partner_settings._reset_cache)
            stack.callback(app_mod._reset_state)
            partner_settings._reset_cache()
            app_mod._reset_state()
            if self._partner_transport is not None:
                stack.enter_context(_route_partner(app_mod, self._partner_transport(local)))
            stack.enter_context(_app_hooks(app_mod, capture, self.model))
            async with Minter(local, pacer=self._pacer, transport=mint_transport) as minter:
                yield RoundLink(
                    app=app_mod,
                    capture=capture,
                    mint=minter.mint,
                    app_origin=local.app_origin,
                    questions=local.questions,
                )


# --- the run loop ---------------------------------------------------------------------


def _run_line(label: str, run: Run, repeat: int) -> str:
    grade = run.grade or ""
    return (
        f"round {run.round}/{repeat}  {label[:20]:<20} {run.outcome:<14} {grade:<8} "
        f"step {_seconds(run.first_step_ms):>5} s  end {_seconds(run.end_ms):>5} s  "
        f"tokens {run.tokens:>9,}  reads {len(run.reads)}"
        + "".join(f"  {part}" for part in _why(run))
    )


async def run_eval(
    target: Any,
    report: Report,
    *,
    budget: Budget,
    roots: Sequence[Path],
    rounds: int | None = None,
    out: Callable[[str], None] = print,
) -> str:
    """Run the rounds still to do. Returns why it stopped: ``done``, ``rounds``,
    ``budget``, ``short``, ``mint_refused``, ``local_file`` or ``questions``. The
    report is saved after every run and on the way out, whatever happens."""
    report.stop(None)
    done = report.completed()
    labels = dict(zip(report.ids, _labels(report), strict=True))
    started = 0

    def stopped(reason: str, **detail: Any) -> str:
        report.stop(reason, **detail)
        return reason

    try:
        for round_no in range(1, report.repeat + 1):
            pending = [qid for qid in report.ids if (round_no, qid) not in done]
            if not pending:
                continue
            where = {"round": round_no, "question": pending[0]}
            if rounds is not None and started >= rounds:
                return stopped("rounds", **where)
            if budget.exhausted:
                return stopped("budget", **where)
            started += 1
            try:
                async with target.round(round_no, report) as link:
                    by_id = link.questions.by_id
                    for qid in pending:
                        where = {"round": round_no, "question": qid}
                        if budget.exhausted:
                            return stopped("budget", **where)
                        try:
                            run = await ask_once(link, by_id[qid], round_no)
                        except MintRefused as refused:
                            out(
                                f"round {round_no}: the local partner refused a pass "
                                f"({refused.code})"
                            )
                            return stopped("mint_refused", code=refused.code, **where)
                        apply_grade(run, grade_run(by_id[qid], run, link.questions.says_so))
                        report.add(run)
                        budget.add(run.tokens)
                        report.save(roots)
                        out(_run_line(labels[qid], run, report.repeat))
            except LocalFileError as exc:
                out(f"round {round_no}: {exc}")
                return stopped("local_file", **where)
            except (SetError, QuestionsChanged) as exc:
                out(f"round {round_no}: {exc}")
                return stopped("questions", **where)
            if round_no < report.repeat:
                _, _, outcome = report_verdict(report)
                if outcome.status in ("short", "fail"):
                    out(f"round {round_no}: the result already falls short; stopping early")
                    return stopped("short", round=round_no)
        return "done"
    finally:
        report.save(roots)


# --- the command line -----------------------------------------------------------------


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def build_parser() -> argparse.ArgumentParser:
    from channel.partner_ask.agent import ALLOWED_MODELS

    parser = argparse.ArgumentParser(
        prog="partner_ask_eval.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--target",
        choices=("stand-in", "local"),
        default="stand-in",
        help="where to ask (default: stand-in)",
    )
    parser.add_argument(
        "--questions",
        type=Path,
        help="the stand-in's made-up question file (default: the repository's made-up set). "
        "The local target's questions come from its local file",
    )
    parser.add_argument(
        "--repeat", type=_positive, help=f"rounds in a full run (default {DEFAULT_REPEAT})"
    )
    parser.add_argument(
        "--rounds",
        type=_positive,
        help="rounds this invocation runs before stopping (default: all on the stand-in, "
        "1 on the local target)",
    )
    parser.add_argument(
        "--stop-after",
        type=_positive,
        metavar="TOKENS",
        help="stop before the next run once this invocation has spent this many tokens",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help=f"report folder outside the repository (default {default_output_dir()})",
    )
    parser.add_argument("--model", choices=ALLOWED_MODELS, help="sets CHANNEL_ASK_MODEL")
    parser.add_argument("--resume", type=Path, metavar="REPORT", help="continue this report")
    parser.add_argument(
        "--summarize", type=Path, metavar="REPORT", help="print a report's summary and verdict"
    )
    parser.add_argument(
        "--verbose", action="store_true", help="show Channel's own log lines (codes and counts)"
    )
    return parser


_STOP_HINTS = {
    "rounds": "the rounds asked for are done",
    "budget": "the token budget is spent",
    "mint_refused": "the local partner refused a pass. If its per-start cap is used up, "
    "restart its local copy and update the local file first",
    "local_file": "the local partner's file is not ready (see above)",
    "questions": "the question file is not ready (see above)",
    "interrupted": "interrupted; the run in progress was not kept",
    "error": "the runner failed; the run in progress was not kept",
}


def _stop_text(report: Report, stopped: Mapping[str, Any]) -> str:
    reason = stopped.get("reason")
    if reason == "short":
        return "Stopped early: the result already falls short of the pass mark."
    where = ""
    if stopped.get("question") in report.ids:
        label = _labels(report)[report.ids.index(stopped["question"])]
        where = f" at round {stopped.get('round')}, {label}"
    code = f" ({stopped['code']})" if stopped.get("code") else ""
    hint = _STOP_HINTS.get(str(reason), str(reason))
    return f"Stopped{where}{code}: {hint}. Continue with --resume {report.path}"


def _print_summary(report: Report, out: Callable[[str], None] = print) -> Verdict:
    mark, summaries, outcome = report_verdict(report)
    out("")
    for line in summary_table(_labels(report), summaries):
        out(line)
    out("")
    out(f"Pass mark: {mark.describe()}")
    reasons = f" ({'; '.join(outcome.reasons)})" if outcome.reasons else ""
    out(f"Verdict: {outcome.status}{reasons}")
    stopped = report.data.get("stopped")
    if stopped:
        out(_stop_text(report, stopped))
    out(f"Report: {report.path}")
    out(f"Sheet:  {report.sheet_path}")
    return outcome


def _rounds(count: int) -> str:
    return f"{count} round{'' if count == 1 else 's'}"


def _exit_code(outcome: Verdict) -> int:
    return 1 if outcome.status in ("fail", "short") else 0


def main(argv: Sequence[str] | None = None, *, roots: Sequence[Path] | None = None) -> int:
    import logging

    # Imported first: importing the app configures Channel's logging.
    from channel.partner_ask import app as _app  # noqa: F401
    from channel.partner_ask.agent import ask_model

    args = build_parser().parse_args(argv)
    channel_logger = logging.getLogger("channel")
    level = channel_logger.level
    if not args.verbose:
        channel_logger.setLevel(logging.WARNING)
    try:
        return _main(args, tuple(roots) if roots is not None else repo_roots(), ask_model)
    finally:
        channel_logger.setLevel(level)


def _main(args: argparse.Namespace, roots: tuple[Path, ...], ask_model: Callable[[], str]) -> int:
    try:
        if args.summarize:
            report = Report.load(args.summarize, roots)
            print(
                f"Partner ask eval report: {report.kind} set, {report.data['target']} target, "
                f"model {report.data['model']}, {_rounds(report.repeat)}"
            )
            return _exit_code(_print_summary(report))
        questions_path = (args.questions or MADE_UP_SET).expanduser()
        if args.target == "local":
            if args.questions is not None:
                raise SetError(
                    f"the local target's questions come from the local file ({LOCAL_FILE_ENV})"
                )
            # Refuse up front, before any report is written; every round reads it again.
            qset = read_local_file(os.environ.get(LOCAL_FILE_ENV), roots).questions
        else:
            qset = load_question_set(questions_path)
        if args.resume:
            report = Report.load(args.resume, roots)
            report.check_resumes(qset.ids, args.target)
            if args.repeat is not None and args.repeat != report.repeat:
                raise ReportError(f"the report runs {_rounds(report.repeat)}; drop --repeat")
            model = str(report.data["model"])
            if args.model is not None and args.model != model:
                raise ReportError(f"the report runs on {model}; drop --model")
        else:
            out_dir = check_outside_repo(args.out or default_output_dir(), roots)
            model = args.model or ask_model()
            repeat = args.repeat or DEFAULT_REPEAT
            report = Report.new(out_dir, qset, target=args.target, repeat=repeat, model=model)
            report.save(roots)
        # The report's model is the one every run uses, resumed runs included.
        target: Any
        if args.target == "stand-in":
            target = StandInTarget(questions_path, model=model)
        else:
            target = LocalTarget(roots=roots, model=model)
        rounds = args.rounds or (1 if args.target == "local" else None)
        budget = Budget(args.stop_after)
        print(
            f"Partner ask eval: {qset.kind} set ({len(qset.questions)} questions), "
            f"{args.target} target, model {model}, {_rounds(report.repeat)}"
            + (f", at most {rounds} this time" if rounds else "")
            + (f", stop after {budget.limit:,} tokens" if budget.limit else "")
        )
        try:
            asyncio.run(run_eval(target, report, budget=budget, roots=roots, rounds=rounds))
        except KeyboardInterrupt:
            report.stop("interrupted")
            report.save(roots)
        except Exception as exc:
            # The type only: an exception's text may quote a question or an answer.
            print(f"partner_ask_eval: the runner failed ({type(exc).__name__})", file=sys.stderr)
            report.stop("error", type=type(exc).__name__)
            report.save(roots)
            if args.verbose:
                raise
            _print_summary(report)
            return 3
        print(f"Tokens this invocation: {budget.spent:,}")
        return _exit_code(_print_summary(report))
    except (SetError, OutputError, ReportError, LocalFileError) as exc:
        print(f"partner_ask_eval: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
