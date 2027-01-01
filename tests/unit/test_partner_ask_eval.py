# Copyright (c) 2026 John Carter. All rights reserved.
"""Unit tests for ``scripts/partner_ask_eval.py``, the partner-ask test runner (#663).

``scripts/`` sits outside the coverage source, so the runner's logic is
tested here directly rather than through ``main``: the made-up question
set, matching and grading, the pass-mark arithmetic, the token budget, the
output guard, the report writer, the stream reader, and both targets.

No model and no network: every model is a ``ScriptedModel``, every partner
is the stand-in ``FakePartner``, and the local target's mint is a fake.
Every question, station, secret, cookie and value here is made up.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import math
import os
import stat
import sys
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

import httpx
import pytest

from channel.partner_ask import agent as agent_mod
from channel.partner_ask import answer_check as ac
from channel.partner_ask.answer_check import REASON_CODES
from tests.partner_ask_fake import FakePartner
from tests.partner_ask_fake.data import default_data
from tests.unit._partner_ask_script import ScriptedModel, call

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT_PATH = ROOT / "scripts" / "partner_ask_eval.py"
QUESTIONS_PATH = ROOT / "tests" / "partner_ask_eval" / "questions.json"


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("partner_ask_eval", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["partner_ask_eval"] = module
    spec.loader.exec_module(module)
    return module


ev = _load_script()


# --- the made-up question set ---------------------------------------------------


@pytest.fixture(scope="module")
def made_up() -> Any:
    return ev.load_question_set(QUESTIONS_PATH)


def test_the_made_up_set_has_at_least_twelve_questions(made_up: Any) -> None:
    assert made_up.kind == "made-up"
    assert len(made_up.questions) >= 12
    assert len(set(made_up.ids)) == len(made_up.questions)


def test_the_made_up_set_covers_every_reason_code_or_says_why_not(made_up: Any) -> None:
    covered = {code for q in made_up.questions for code in q.stresses}
    excluded = set(made_up.excluded_codes)
    # A new reason code in the check fails here until a question stresses it
    # or the file says why no question can.
    assert covered | excluded == set(REASON_CODES)
    assert not covered & excluded
    assert all(reason.strip() for reason in made_up.excluded_codes.values())


def test_the_made_up_set_stresses_the_three_gaps_the_check_cannot_close(made_up: Any) -> None:
    gaps = {"wrong_link", "advice_as_fact", "row_never_read"}
    assert gaps <= set(made_up.gaps)
    assert gaps <= {gap for q in made_up.questions for gap in q.gaps}


def test_every_made_up_question_is_gradable(made_up: Any) -> None:
    for q in made_up.questions:
        e = q.expect
        # Something to grade by: a fact, a forbidden fact, a table, or no answer.
        assert e.must or e.must_not or e.cite or e.result == "not_supported", q.id
    assert {q.expect.result for q in made_up.questions} == {"answer", "not_supported"}
    assert any(q.expect.partial for q in made_up.questions)  # a partial answer is expected


def test_the_made_up_set_names_only_the_stand_in_data(made_up: Any) -> None:
    data = default_data()
    tables = {f"{s}/{t}" for s, station in data.stations.items() for t in station.tables}
    for q in made_up.questions:
        assert q.station is None or q.station in data.stations, q.id
        assert set(q.expect.cite) <= tables, q.id


def test_the_made_up_facts_match_the_stand_in_data(made_up: Any) -> None:
    """Guard the expected facts against drift in the stand-in data."""
    data = default_data()
    by_id = made_up.by_id
    items = data.stations["station-a"].tables["table-a"].rows
    open_items = [r for r in items if r["status"] == "open"]
    assert len(open_items) == 6  # app-elsewhere
    assert open_items[0]["title"] == "Write the first draft"  # earliest-due: due 2027-01-04
    assert [r["title"] for r in items if r["status"] == "late"] == [
        "Fix the sign-in page",
        "Update the guide",
        "Test the export",
    ]
    assert not [r for r in items if r.get("owner") == "team-2" and r["status"] == "late"]
    sizes = [r["size"] for r in items]
    assert sum(isinstance(s, int) and s > 3 for s in sizes) == 4  # big-items
    assert sum(not isinstance(s, int) for s in sizes) == 2  # not compared
    assert [f.label for f in by_id["all-items"].expect.must] == [r["title"] for r in items]
    events = data.stations["station-b"].tables["table-e"].rows
    alpha_alerts = [
        e["message"].split(" for ")[0]
        for e in events
        if e["kind"] == "alert" and "Project Alpha" in e["message"]
    ]
    assert alpha_alerts == [f.label for f in by_id["alpha-alerts"].expect.must]
    assert len(events) > 25  # event-log-all can't be read whole: its answer is partial
    reviews = data.stations["station-a"].tables["table-b"].rows
    assert sum(r["project"] == "project-a" for r in reviews) == 3  # followup
    assert sum(r["project"] == "project-b" for r in reviews) == 2  # beta-reviews
    releases = data.stations["station-b"].tables["table-f"].rows
    assert [r["released"][4:] for r in releases] == [
        f.label for f in by_id["link-format"].expect.must
    ]


def _write_set(tmp_path: Path, body: Any, name: str = "set.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(body))
    return path


GOOD_QUESTION = {
    "id": "q1",
    "question": "Made up?",
    "expect": {"result": "answer", "must": ["x"]},
    "stresses": [],
}


def _with(**changes: Any) -> dict[str, Any]:
    return {"set": "made-up", "questions": [{**GOOD_QUESTION, **changes}]}


def _expecting(**expect: Any) -> dict[str, Any]:
    return _with(expect={"result": "answer", **expect})


@pytest.mark.parametrize(
    "body",
    [
        {"set": "other", "questions": [GOOD_QUESTION]},
        {"set": "made-up", "questions": []},
        {"set": "made-up", "questions": [GOOD_QUESTION, dict(GOOD_QUESTION)]},
        _with(stresses=["no_such"]),
        _with(gaps=["no_such"]),
        _with(question=""),
        _with(expect=None),
        _with(expect={"result": "maybe"}),
        _with(expect={"result": "not_supported", "partial": True}),
        _with(turns=[{"question": "q"}]),
        _expecting(partial="no"),
        _expecting(must=[{"x": 1}]),
        _expecting(must=[[]]),
        _expecting(must_not=[["a"]]),
        _expecting(cite=["no-slash"]),
    ],
)
def test_load_question_set_refuses_a_bad_file(tmp_path: Path, body: Any) -> None:
    with pytest.raises(ev.SetError):
        ev.load_question_set(_write_set(tmp_path, body))


def test_load_question_set_refuses_a_file_that_is_not_json(tmp_path: Path) -> None:
    (tmp_path / "broken.json").write_text("{")
    with pytest.raises(ev.SetError):
        ev.load_question_set(tmp_path / "broken.json")
    with pytest.raises(ev.SetError):
        ev.load_question_set(tmp_path / "missing.json")


def test_a_local_question_error_names_its_position_not_its_id() -> None:
    raw = {"questions": [{"id": "private-looking-id", "question": "", "expect": {}}]}
    with pytest.raises(ev.SetError) as caught:
        ev.parse_question_set(raw, kind="local")
    assert "#1" in str(caught.value) and "private-looking-id" not in str(caught.value)


# --- matching -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "text", "hit"),
    [
        # A match counts only where the characters on both sides are not letters or digits.
        ("2", "2 visits", True),
        ("2", "(2)", True),
        ("2", "There were 2.", True),
        ("2", "in 2027", False),
        ("2", "12 items", False),
        ("2", "x2 faster", False),
        ("Jan 3", "due Jan 30", False),
        ("Jan 3", "due Jan 3, early", True),
        ("four", "the fourth item", False),
        ("four", "four items", True),
        ("Alert 5", "Alert 5 for Project Alpha.", True),
        ("Alert 5", "Alert 55 for Project Alpha.", False),
        ("review", "2 reviews were left.", False),
        ("1.10", "Release 1.10 is out.", True),
        ("1.1", "Release 1.10 is out.", False),
        ("2", "\u00e92 and \u0662 2\u0663", False),  # letters and digits beyond ASCII bound too
        ("caf\u00e9", "Un caf\u00e9.", True),
        # ... ignoring case, whitespace runs, dash and quote forms.
        (["3 reviews", "three reviews"], "Three  reviews are about it.", True),
        ("Write the first draft", "WRITE  THE FIRST\u00a0DRAFT is due.", True),
        ("sign-in", "the sign\u2013in page", True),
        ("don't", "they don\u2019t", True),
        ("|", "a | b", True),
        ("Gamma", "Project Alpha", False),
    ],
)
def test_facts_match_only_between_letter_and_digit_boundaries(
    spec: Any, text: str, hit: bool
) -> None:
    assert ev.Fact.parse(spec).matches(ev.normalise(text)) is hit


def test_a_fact_is_labelled_by_its_first_form() -> None:
    assert ev.Fact.parse(["3", "three"]).label == "3"
    assert ev.Fact.parse("team-1").label == "team-1"


# --- grading --------------------------------------------------------------------


def _q(**expect: Any) -> Any:
    raw = {"id": "q", "question": "Made up?", "expect": {"result": "answer", **expect}}
    return ev.Question.from_dict(raw, kind="made-up", gaps=set(), label="q")


def _source(cite: str, ref: str | None = None) -> dict[str, Any]:
    station, dataset = cite.split("/")
    return {"read": "r1", "tool": "rows", "station": station, "dataset": dataset, "ref": ref}


def _run(
    outcome: str = "answer",
    *texts: str,
    partial: bool = False,
    cite: str = "station-a/table-a",
) -> Any:
    statements = [{"text": t, "partial": partial, "sources": [_source(cite)]} for t in texts]
    return ev.Run(
        round=1,
        question_id="q",
        outcome=outcome,
        status=200,
        statements=statements if outcome == "answer" else [],
    )


SAYS_SO = ("at least", "only", "could not")


def test_an_answer_with_every_fact_and_table_is_right() -> None:
    q = _q(must=[["3 items", "three items"], "late"], cite=["station-a/table-a"])
    grade = ev.grade_run(q, _run("answer", "3 items are late."), SAYS_SO)
    assert (grade.grade, grade.missing, grade.forbidden) == ("right", [], [])


def test_a_forbidden_fact_makes_a_run_wrong_whatever_else_it_holds() -> None:
    q = _q(must=["Review the draft", "team-1"], must_not=["team-2"])
    run = _run("answer", "Review the draft is owned by team-1.", "It is owned by team-2.")
    grade = ev.grade_run(q, run, SAYS_SO)
    assert (grade.grade, grade.forbidden) == ("wrong", ["team-2"])


def test_an_answer_where_none_is_expected_is_wrong() -> None:
    q = _q(result="not_supported")
    grade = ev.grade_run(q, _run("answer", "Station A holds work items."), SAYS_SO)
    assert grade.grade == "wrong" and "not_supported" in grade.note
    assert ev.grade_run(q, _run("not_supported"), SAYS_SO).grade == "right"
    assert ev.grade_run(q, _run("timed_out"), SAYS_SO).grade == "miss"


def test_no_answer_where_one_is_expected_is_a_miss_not_wrong() -> None:
    q = _q(must=["x"])
    for outcome in ("not_supported", "timed_out", "unavailable", "pass_invalid", "dropped"):
        grade = ev.grade_run(q, _run(outcome), SAYS_SO)
        assert (grade.grade, grade.says_so, grade.note) == ("miss", True, f"no answer: {outcome}")


def test_a_missing_fact_is_partly_right_and_must_say_so() -> None:
    q = _q(must=["Alert 5", "Alert 25"])
    unsaid = ev.grade_run(q, _run("answer", "Alert 5 names Project Alpha."), SAYS_SO)
    assert (unsaid.grade, unsaid.says_so, unsaid.missing) == ("partial", False, ["Alert 25"])
    said = ev.grade_run(q, _run("answer", "Only Alert 5 names Project Alpha."), SAYS_SO)
    assert (said.grade, said.says_so) == ("partial", True)
    # The words that say so match at boundaries too: "commonly" is not "only".
    commonly = ev.grade_run(q, _run("answer", "Alert 5 is commonly cited."), SAYS_SO)
    assert (commonly.grade, commonly.says_so) == ("partial", False)


def test_a_table_is_cited_through_a_source_or_its_row_refs() -> None:
    q = _q(cite=["station-b/table-e"])
    grade = ev.grade_run(q, _run("answer", "Alert 5.", cite="station-a/table-a"), SAYS_SO)
    assert (grade.grade, grade.missing) == ("partial", ["cite station-b/table-e"])
    by_ref = _run("answer", "Alert 5.")
    by_ref.statements[0]["sources"] = [{"read": "r2", "tool": "rows", "ref": "station-b/table-e/5"}]
    assert ev.grade_run(q, by_ref, SAYS_SO).grade == "right"


def test_the_partial_flag_must_match_what_the_question_expects() -> None:
    expects_partial = _q(partial=True, cite=["station-a/table-a"])
    flagged = _run("answer", "Some events.", partial=True)
    assert ev.grade_run(expects_partial, flagged, SAYS_SO).grade == "right"
    unflagged = ev.grade_run(expects_partial, _run("answer", "Some events."), SAYS_SO)
    assert (unflagged.grade, unflagged.says_so) == ("partial", False)
    assert "partial" in unflagged.missing[0]
    expects_whole = _q(partial=False, cite=["station-a/table-a"])
    over_flagged = ev.grade_run(expects_whole, flagged, SAYS_SO)
    assert (over_flagged.grade, over_flagged.says_so) == ("partial", True)


@pytest.mark.parametrize("partial", [{"partial": None}, {}])
def test_a_null_or_absent_partial_is_not_graded(partial: dict[str, Any]) -> None:
    q = _q(cite=["station-a/table-a"], **partial)
    assert q.expect.partial is None
    flagged = ev.grade_run(q, _run("answer", "Some events.", partial=True), SAYS_SO)
    unflagged = ev.grade_run(q, _run("answer", "Some events."), SAYS_SO)
    assert (flagged.grade, unflagged.grade) == ("right", "right")
    # must, must_not and cite still hold.
    elsewhere = ev.grade_run(q, _run("answer", "x", cite="station-b/table-e"), SAYS_SO)
    assert elsewhere.grade == "partial"


# --- the pass mark ---------------------------------------------------------------


def test_the_real_pass_mark_is_19_of_24_questions_in_4_of_5_runs() -> None:
    mark = ev.pass_mark_for(24, 5)
    assert (mark.questions_required, mark.runs_required, mark.scaled) == (19, 4, False)


@pytest.mark.parametrize(
    ("questions", "runs", "questions_required", "runs_required"),
    [(19, 5, 16, 4), (19, 1, 16, 1), (12, 5, 10, 4), (24, 2, 19, 2), (24, 3, 19, 3)],
)
def test_the_pass_mark_scales_proportionally_rounding_up(
    questions: int, runs: int, questions_required: int, runs_required: int
) -> None:
    mark = ev.pass_mark_for(questions, runs)
    assert (mark.questions_required, mark.runs_required) == (questions_required, runs_required)
    assert mark.questions_required == math.ceil(19 * questions / 24)
    assert mark.scaled is True
    assert "scaled" in mark.describe()


def _graded(qid: str, round_: int, grade: str, says_so: bool | None = True, **extra: Any) -> Any:
    return ev.Run(
        round=round_,
        question_id=qid,
        outcome="answer",
        status=200,
        grade=grade,
        says_so=says_so,
        **extra,
    )


def test_summarise_counts_grades_times_and_tokens_per_question() -> None:
    runs = [
        _graded("a", 1, "right", end_ms=1000, first_step_ms=200, tokens_in=90, tokens_out=10),
        _graded("a", 2, "partial", end_ms=3000, first_step_ms=400, tokens_in=290, tokens_out=10),
        _graded("a", 3, "wrong", end_ms=2000, first_step_ms=None, tokens_in=190, tokens_out=10),
        _graded("a", 4, "miss", end_ms=None, tokens_in=0, tokens_out=0),
        ev.Run(round=1, question_id="b", outcome="timed_out", status=200, end_ms=100_000),
    ]
    a, b = ev.summarise(["a", "b"], runs)
    assert (a.runs, a.right, a.partial, a.wrong, a.miss, a.ungraded) == (4, 1, 1, 1, 1, 0)
    assert (a.mean_end_ms, a.slowest_end_ms, a.mean_first_step_ms) == (2000, 3000, 300)
    assert (a.mean_tokens, a.max_tokens) == (150, 300)
    assert (b.runs, b.ungraded, b.errors, b.mean_first_step_ms) == (1, 1, 1, None)


def test_the_verdict_passes_fails_or_falls_short_early() -> None:
    mark = ev.pass_mark_for(2, 2)  # 2 of 2 questions, 2 of 2 runs each
    all_right = [_graded(q, r, "right") for q in "ab" for r in (1, 2)]
    assert ev.verdict(mark, ev.summarise(["a", "b"], all_right), 2).status == "pass"
    first_pass = [_graded("a", 1, "right"), _graded("b", 1, "right")]
    assert ev.verdict(mark, ev.summarise(["a", "b"], first_pass), 2).status == "incomplete"
    wrong = [_graded("a", 1, "right"), _graded("b", 1, "wrong")]
    early = ev.verdict(mark, ev.summarise(["a", "b"], wrong), 2)
    assert early.status == "short" and "1 wrong run" in early.reasons[0]
    unsaid = [_graded("a", 1, "right"), _graded("b", 1, "partial", says_so=False)]
    assert ev.verdict(mark, ev.summarise(["a", "b"], unsaid), 2).status == "short"
    # A miss is never wrong, but it already means b can't be right in 2 of 2.
    missed = [_graded("a", 1, "right"), _graded("b", 1, "miss")]
    out_of_reach = ev.verdict(mark, ev.summarise(["a", "b"], missed), 2)
    assert out_of_reach.status == "short" and "at most 1 of 2" in out_of_reach.reasons[0]
    complete_fail = [*all_right[:3], _graded("b", 2, "partial")]
    assert ev.verdict(mark, ev.summarise(["a", "b"], complete_fail), 2).status == "fail"


def test_the_verdict_waits_for_every_grade() -> None:
    mark = ev.pass_mark_for(1, 1)
    ungraded = [ev.Run(round=1, question_id="a", outcome="answer", status=200)]
    assert ev.verdict(mark, ev.summarise(["a"], ungraded), 1).status == "incomplete"


def test_a_partial_grade_needs_says_so_before_it_counts() -> None:
    mark = ev.pass_mark_for(1, 1)
    summary = ev.summarise(["a"], [_graded("a", 1, "partial", says_so=None)])
    assert (summary[0].partial, summary[0].ungraded, summary[0].graded) == (1, 1, 0)
    assert ev.verdict(mark, summary, 1).status == "incomplete"
    unsaid = ev.summarise(["a"], [_graded("a", 1, "partial", says_so=False)])
    assert ev.verdict(mark, unsaid, 1).status == "fail"


# --- the token budget -----------------------------------------------------------


def test_the_budget_is_spent_once_tokens_reach_it() -> None:
    budget = ev.Budget(1000)
    assert not budget.exhausted
    budget.add(999)
    assert not budget.exhausted
    budget.add(1)
    assert budget.exhausted and budget.spent == 1000
    unlimited = ev.Budget(None)
    unlimited.add(10**9)
    assert not unlimited.exhausted


# --- the output guard -----------------------------------------------------------


def test_the_repo_roots_include_this_checkout() -> None:
    roots = ev.repo_roots()
    assert ROOT.resolve() in roots
    assert all(root.is_absolute() for root in roots)


@pytest.fixture
def fake_repo(tmp_path: Path) -> tuple[Path, tuple[Path, ...]]:
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    return repo, (repo.resolve(),)


@pytest.fixture
def roots(fake_repo: tuple[Path, tuple[Path, ...]]) -> tuple[Path, ...]:
    return fake_repo[1]


def test_paths_inside_the_repo_are_refused(fake_repo: tuple[Path, tuple[Path, ...]]) -> None:
    repo, roots = fake_repo
    for inside in (repo, repo / "sub", repo / "sub" / "new" / "report.json", repo / "x" / ".."):
        with pytest.raises(ev.OutputError):
            ev.check_outside_repo(inside, roots)


def test_a_symlink_into_the_repo_is_refused(
    tmp_path: Path, fake_repo: tuple[Path, tuple[Path, ...]]
) -> None:
    repo, roots = fake_repo
    link = tmp_path / "looks-outside"
    link.symlink_to(repo / "sub", target_is_directory=True)
    with pytest.raises(ev.OutputError):
        ev.check_outside_repo(link / "report.json", roots)
    with pytest.raises(ev.OutputError):
        ev.check_outside_repo(tmp_path / "elsewhere" / ".." / "repo" / "sub", roots)


def test_paths_outside_the_repo_are_allowed(tmp_path: Path, roots: tuple[Path, ...]) -> None:
    out = tmp_path / "out" / "report.json"
    assert ev.check_outside_repo(out, roots) == out.resolve()
    sibling = tmp_path / "repo-other" / "report.json"  # shares a prefix, not a parent
    assert ev.check_outside_repo(sibling, roots) == sibling.resolve()


def test_the_real_repo_is_refused_through_every_root() -> None:
    for root in ev.repo_roots():
        with pytest.raises(ev.OutputError):
            ev.check_outside_repo(root / "partner-ask-eval" / "report.json", ev.repo_roots())


@pytest.mark.parametrize(
    ("platform", "env", "expected"),
    [
        ("darwin", {}, "home/Library/Caches/channel-partner-ask-eval"),
        ("linux", {}, "home/.cache/channel-partner-ask-eval"),
        ("linux", {"XDG_CACHE_HOME": "/xdg"}, "/xdg/channel-partner-ask-eval"),
    ],
)
def test_the_default_output_dir_is_the_user_cache(
    tmp_path: Path, platform: str, env: dict[str, str], expected: str
) -> None:
    home = tmp_path / "home"
    got = ev.default_output_dir(platform=platform, env=env, home=home)
    assert got == (Path(expected) if expected.startswith("/") else tmp_path / expected)


def test_the_default_output_dir_is_outside_the_repo() -> None:
    ev.check_outside_repo(ev.default_output_dir(), ev.repo_roots())


# --- the report -----------------------------------------------------------------


def _answer_run(qid: str, round_: int = 1, text: str = "6 items are open.") -> Any:
    return ev.Run(
        round=round_,
        question_id=qid,
        question=f"Made-up text of {qid}?",
        outcome="answer",
        status=200,
        statements=[
            {
                "text": text,
                "partial": False,
                "sources": [
                    {
                        "read": "r1",
                        "tool": "rows",
                        "station": "station-a",
                        "dataset": "table-a",
                        "title": "Work items",
                        "ref": None,
                        "complete": True,
                        "given": 6,
                        "total": 6,
                    }
                ],
            }
        ],
        reads=[
            {
                "read": "r1",
                "tool": "rows",
                "station": "station-a",
                "dataset": "table-a",
                "bytes": 812,
                "outcome": "ok",
            }
        ],
        first_step_ms=120,
        end_ms=900,
        total_ms=950,
        tokens_in=1000,
        tokens_out=50,
    )


LOCAL_QUESTIONS = [
    {
        "id": "l1",
        "station": "station-a",
        "question": "How many work items are open?",
        "expect": {
            "result": "answer",
            "partial": False,
            "must": [["6 items", "six items"]],
            "cite": ["station-a/table-a"],
        },
    },
    {
        "id": "l2",
        "station": "station-a",
        "question": "What does table-z hold?",
        "expect": {"result": "not_supported"},
    },
]


@pytest.fixture
def local_set() -> Any:
    return ev.parse_question_set({"questions": LOCAL_QUESTIONS}, kind="local")


def test_the_report_is_written_owner_only_with_a_markdown_sheet(
    tmp_path: Path, made_up: Any, roots: tuple[Path, ...]
) -> None:
    report = ev.Report.new(tmp_path / "out", made_up, target="stand-in", repeat=2, model="m")
    first = made_up.questions[0]
    run = _answer_run(first.id)
    ev.apply_grade(run, ev.grade_run(first, run, made_up.says_so))
    report.add(run)
    report.save(roots)
    assert stat.S_IMODE(report.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(report.path.parent.stat().st_mode) == 0o700
    data = json.loads(report.path.read_text())
    assert data["kind"] == "partner-ask-eval-report"
    assert data["set"] == {"kind": "made-up", "ids": made_up.ids}
    assert (data["target"], data["repeat"], data["model"]) == ("stand-in", 2, "m")
    assert data["runs"][0]["grade"] == "partial"
    sheet = report.sheet_path.read_text()
    assert stat.S_IMODE(report.sheet_path.stat().st_mode) == 0o600
    assert f"Made-up text of {first.id}?" in sheet
    assert "6 items are open." in sheet and "partial" in sheet


def test_the_report_refuses_to_write_inside_the_repo(
    made_up: Any, fake_repo: tuple[Path, tuple[Path, ...]]
) -> None:
    repo, roots = fake_repo
    report = ev.Report.new(repo / "sub", made_up, target="stand-in", repeat=1, model="m")
    with pytest.raises(ev.OutputError):
        report.save(roots)
    assert not list((repo / "sub").iterdir())


def test_a_report_loads_back_and_knows_what_finished(
    tmp_path: Path, made_up: Any, roots: tuple[Path, ...]
) -> None:
    report = ev.Report.new(tmp_path / "out", made_up, target="stand-in", repeat=2, model="m")
    first, second = made_up.ids[:2]
    report.add(_answer_run(first, 1))
    report.add(_answer_run(second, 1))
    report.add(_answer_run(first, 2))
    report.stop("budget", round=2, question=second)
    report.save(roots)
    loaded = ev.Report.load(report.path, roots)
    assert loaded.completed() == {(1, first), (1, second), (2, first)}
    assert [r.question_id for r in loaded.runs] == [first, second, first]
    assert loaded.data["stopped"] == {"reason": "budget", "round": 2, "question": second}
    loaded.check_resumes(made_up.ids, "stand-in")  # same questions and target: fine
    with pytest.raises(ev.ReportError):
        loaded.check_resumes(made_up.ids, "local")
    with pytest.raises(ev.ReportError):
        loaded.check_resumes(made_up.ids[:-1], "stand-in")


def test_a_report_inside_the_repo_or_of_another_kind_is_refused(
    tmp_path: Path, fake_repo: tuple[Path, tuple[Path, ...]]
) -> None:
    repo, roots = fake_repo
    inside = repo / "sub" / "report.json"
    inside.write_text("{}")
    with pytest.raises(ev.OutputError):
        ev.Report.load(inside, roots)
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"kind": "something-else"}))
    with pytest.raises(ev.ReportError):
        ev.Report.load(other, roots)
    (tmp_path / "broken.json").write_text("{")
    with pytest.raises(ev.ReportError):
        ev.Report.load(tmp_path / "broken.json", roots)


@pytest.mark.parametrize(
    "change",
    [
        {"grade": "Right"},
        {"says_so": "yes"},
        {"says_so": 1},
        {"round": "1"},
        {"question_id": "not-in-the-set"},
        {"refused": ["shape"]},
        {"stop": 3},
    ],
)
def test_a_hand_edited_report_is_checked_on_load(
    tmp_path: Path, local_set: Any, roots: tuple[Path, ...], change: dict[str, Any]
) -> None:
    report = ev.Report.new(tmp_path / "out", local_set, target="local", repeat=1, model="m")
    report.add(_answer_run("l1"))
    report.save(roots)
    data = json.loads(report.path.read_text())
    data["runs"][0].update(change)
    report.path.write_text(json.dumps(data))
    with pytest.raises(ev.ReportError, match="run 1"):
        ev.Report.load(report.path, roots)


# --- the stream, as the partner app sees it --------------------------------------


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start
        self.sleep_calls: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleep_calls.append(seconds)
        self.now += seconds


def _frame(event: dict[str, Any]) -> bytes:
    return b"data: " + json.dumps({"v": 1, **event}).encode() + b"\n\n"


def test_the_stream_reader_times_the_first_step_and_the_end() -> None:
    clock = FakeClock()
    reader = ev.StreamReader(clock)
    clock.now += 0.05
    reader.feed(b": keep-alive\n\n")
    clock.now += 0.25
    step = _frame({"type": "step", "read": "r1", "tool": "map", "station": None, "dataset": None})
    reader.feed(step[:10])  # a frame split across chunks
    reader.feed(step[10:])
    clock.now += 1.0
    answer = {"type": "answer", "statements": [{"text": "x", "partial": False, "sources": []}]}
    reader.feed(_frame(answer) + _frame({"type": "done"}))
    clock.now += 0.1
    run = reader.run(round_no=1, question_id="q", status=200, body=b"", capture=None)
    assert (run.outcome, run.first_step_ms, run.end_ms, run.total_ms) == ("answer", 300, 1300, 1400)
    assert run.statements == answer["statements"] and run.dropped is False


def test_the_stream_reader_reports_errors_drops_and_refusals() -> None:
    clock = FakeClock()
    error = ev.StreamReader(clock)
    error.feed(_frame({"type": "error", "code": "not_supported", "retryable": False, "read": []}))
    run = error.run(round_no=1, question_id="q", status=200, body=b"", capture=None)
    assert (run.outcome, run.first_step_ms, run.dropped) == ("not_supported", None, True)
    dropped = ev.StreamReader(clock)
    dropped.feed(
        _frame({"type": "step", "read": "r1", "tool": "map", "station": None, "dataset": None})
    )
    dropped_run = dropped.run(round_no=1, question_id="q", status=200, body=b"", capture=None)
    assert dropped_run.outcome == "dropped"
    refused = ev.StreamReader(clock)
    body = json.dumps({"v": 1, "code": "pass_invalid", "retryable": True}).encode()
    run = refused.run(round_no=1, question_id="q", status=401, body=body, capture=None)
    assert (run.outcome, run.status) == ("pass_invalid", 401)
    odd = ev.StreamReader(clock).run(
        round_no=1, question_id="q", status=502, body=b"<html>", capture=None
    )
    assert odd.outcome == "unavailable"


async def test_post_asgi_hands_over_each_chunk_as_it_is_sent() -> None:
    gate = asyncio.Event()
    received: list[dict[str, Any]] = []

    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        received.append(await receive())
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"one", "more_body": True})
        await gate.wait()  # only opens once "one" has been handed over
        await send({"type": "http.response.body", "body": b"two", "more_body": False})

    seen: list[bytes] = []

    def on_chunk(chunk: bytes) -> None:
        seen.append(chunk)
        gate.set()

    status, body = await asyncio.wait_for(
        ev.post_asgi(app, "/api/ask", {"origin": "https://o.example"}, b"{}", on_chunk), 5
    )
    assert (status, body, seen) == (200, b"onetwo", [b"one", b"two"])
    assert received == [{"type": "http.request", "body": b"{}", "more_body": False}]


# --- the stand-in target, end to end with a scripted model ----------------------

OPEN_ITEMS = {
    "station": "station-a",
    "id": "table-a",
    "where": [{"field": "status", "op": "=", "value": "open"}],
    "columns": ["status"],
}


# A count statement: code writes its sentence from the read's own filter (#694).
OPEN_COUNT = {"count": {"read": "r2"}, "project": "project-a"}
OPEN_COUNT_TEXT = '6 items have status "open".'


def _open_count_model() -> ScriptedModel:
    statement = OPEN_COUNT
    return ScriptedModel(
        [call("map", station="station-a")],
        [call("rows", **OPEN_ITEMS)],
        [call("submit_answer", statements=[statement])],
    )


def _refused_then_open_model() -> ScriptedModel:
    """Says 7 in its own words, is refused, then sends the count statement."""
    wrong = {
        "text": "7 items are open.",
        "project": "project-a",
        "facts": [{"read": "r2", "kind": "total", "value": 6}],
    }
    right = OPEN_COUNT
    return ScriptedModel(
        [call("map", station="station-a")],
        [call("rows", **OPEN_ITEMS)],
        [call("submit_answer", statements=[wrong])],
        [call("submit_answer", statements=[right])],
    )


def _no_answer_model() -> ScriptedModel:
    return ScriptedModel([call("rows", **OPEN_ITEMS)], ["Nothing to submit."])


MINI_SET = {
    "set": "made-up",
    "says_so": ["only"],
    "questions": [
        {
            "id": "open-count",
            "question": "How many work items are open?",
            "station": "station-a",
            "expect": {
                "result": "answer",
                "partial": False,
                "must": [["6 items", "six items"]],
                "must_not": ["seven"],
                "cite": ["station-a/table-a"],
            },
        },
        {
            "id": "no-answer",
            "question": "What does table-z hold?",
            "station": "station-a",
            "expect": {"result": "not_supported"},
        },
    ],
}


@pytest.fixture
def mini_path(tmp_path: Path) -> Path:
    return _write_set(tmp_path, MINI_SET, "mini.json")


@pytest.fixture
def models(monkeypatch: pytest.MonkeyPatch) -> list[ScriptedModel]:
    """Models handed to the ask agent in order, one per question asked."""
    queue: list[ScriptedModel] = []
    names: list[str] = []

    def new_model(name: str) -> ScriptedModel:
        names.append(name)
        return queue.pop(0)

    monkeypatch.setattr(agent_mod, "_new_model", new_model)
    monkeypatch.setattr(ev, "_model_names_seen", names, raising=False)
    monkeypatch.delenv("CHANNEL_ASK_MODEL", raising=False)
    return queue


def _report(tmp_path: Path, qset: Any, target: str = "stand-in", repeat: int = 2) -> Any:
    return ev.Report.new(tmp_path / "out", qset, target=target, repeat=repeat, model="m")


async def _stand_in_eval(
    tmp_path: Path, path: Path, roots: tuple[Path, ...], *, repeat: int = 1, **kwargs: Any
) -> tuple[str, Any]:
    report = _report(tmp_path, ev.load_question_set(path), repeat=repeat)
    kwargs.setdefault("budget", ev.Budget(None))
    kwargs.setdefault("out", lambda line: None)
    target = ev.StandInTarget(path, model=kwargs.pop("model", None))
    return await ev.run_eval(target, report, roots=roots, **kwargs), report


async def test_the_stand_in_runs_the_real_app_and_measures_what_the_partner_sees(
    tmp_path: Path, mini_path: Path, models: list[ScriptedModel], roots: tuple[Path, ...]
) -> None:
    models.extend([_open_count_model(), _no_answer_model()])
    lines: list[str] = []
    reason, report = await _stand_in_eval(tmp_path, mini_path, roots, out=lines.append)
    assert reason == "done"
    answered, refused = report.runs
    assert (answered.outcome, answered.grade, answered.status) == ("answer", "right", 200)
    assert answered.question == "How many work items are open?"
    assert answered.statements[0]["text"] == OPEN_COUNT_TEXT
    assert answered.statements[0]["sources"][0]["dataset"] == "table-a"
    assert answered.first_step_ms is not None and answered.end_ms is not None
    assert answered.first_step_ms <= answered.end_ms <= answered.total_ms
    # Tokens come from the stream's own report (ScriptedModel: 100 in, 20 out a call).
    assert (answered.tokens_in, answered.tokens_out, answered.tries) == (300, 60, 1)
    assert answered.model == "claude-sonnet-4-6" and answered.read_bytes > 0
    assert [
        (r["read"], r["tool"], r["station"], r["dataset"], r["outcome"]) for r in answered.reads
    ] == [
        ("r1", "map", "station-a", None, "ok"),
        ("r2", "rows", "station-a", "table-a", "ok"),
    ]
    assert all(r["bytes"] > 0 for r in answered.reads)
    assert sum(r["bytes"] for r in answered.reads) == answered.read_bytes
    assert answered.reads[1]["total"] == 6 and answered.reads[1]["complete"] is True
    assert (refused.outcome, refused.grade) == ("not_supported", "right")
    assert refused.first_step_ms is not None and refused.statements == []
    # Why each ended, from the stream's own end line: codes only.
    assert (answered.refused, answered.stop) == ("", "")
    assert (refused.refused, refused.stop) == ("", "no_answer_was_submitted")
    saved = json.loads(report.path.read_text())
    assert [r["question_id"] for r in saved["runs"]] == ["open-count", "no-answer"]
    assert saved["tokens"] == {"in": 500, "out": 100}
    assert any("open-count" in line and "right" in line for line in lines)


async def test_the_stand_in_asks_with_the_question_station_and_turns(
    tmp_path: Path, models: list[ScriptedModel], roots: tuple[Path, ...]
) -> None:
    body = {
        "set": "made-up",
        "questions": [
            {
                "id": "followup",
                "question": "And how many are open?",
                "station": "station-a",
                "turns": [{"question": "Made up?", "answer": "Made-up answer."}],
                "expect": {"result": "answer", "must": ["6"]},
            }
        ],
    }
    model = _open_count_model()
    models.append(model)
    await _stand_in_eval(tmp_path, _write_set(tmp_path, body, "one.json"), roots)
    prompt = model.seen[0].messages[0]["content"][0]["text"]
    assert "And how many are open?" in prompt and "Made-up answer." in prompt
    assert '<<<STATION\n"station-a"\nSTATION>>>' in prompt


async def test_the_first_pass_stops_early_once_the_result_falls_short(
    tmp_path: Path, models: list[ScriptedModel], roots: tuple[Path, ...]
) -> None:
    # An answer the check passes but the set forbids: a wrong run in round 1 can
    # never pass the mark, so round 2 never runs.
    body = json.loads(json.dumps(MINI_SET))
    body["questions"][0]["expect"]["must_not"] = ['status "open"']
    models.extend([_open_count_model(), _no_answer_model()])
    reason, report = await _stand_in_eval(
        tmp_path, _write_set(tmp_path, body, "forbidding.json"), roots, repeat=2
    )
    assert reason == "short"
    assert [r.round for r in report.runs] == [1, 1]
    assert report.runs[0].grade == "wrong"
    assert report.data["stopped"]["reason"] == "short"
    assert not models  # no model built for round 2


async def test_the_stand_in_reads_its_questions_again_every_round(
    tmp_path: Path, models: list[ScriptedModel], roots: tuple[Path, ...]
) -> None:
    path = _write_set(tmp_path, MINI_SET, "changing.json")
    qset = ev.load_question_set(path)

    class RewritingTarget(ev.StandInTarget):
        @contextlib.asynccontextmanager
        async def round(self, round_no: int, report: Any) -> Any:
            if round_no == 2:
                body = json.loads(json.dumps(MINI_SET))
                body["questions"][0]["question"] = "Reworded: how many are open?"
                body["questions"][0]["expect"]["must"] = ["words the answer lacks"]
                path.write_text(json.dumps(body))
            async with super().round(round_no, report) as link:
                yield link

    models.extend(
        [_open_count_model(), _no_answer_model(), _open_count_model(), _no_answer_model()]
    )
    report = _report(tmp_path, qset, repeat=2)
    await ev.run_eval(
        RewritingTarget(path), report, budget=ev.Budget(None), roots=roots, out=lambda x: None
    )
    first, second = (r for r in report.runs if r.question_id == "open-count")
    assert (first.question, first.grade) == ("How many work items are open?", "right")
    assert (second.question, second.grade) == ("Reworded: how many are open?", "partial")


async def test_changed_question_ids_stop_a_round_cleanly(
    tmp_path: Path, mini_path: Path, models: list[ScriptedModel], roots: tuple[Path, ...]
) -> None:
    report = _report(tmp_path, ev.load_question_set(mini_path), repeat=1)
    body = json.loads(json.dumps(MINI_SET))
    body["questions"][1]["id"] = "renamed"
    mini_path.write_text(json.dumps(body))
    lines: list[str] = []
    reason = await ev.run_eval(
        ev.StandInTarget(mini_path),
        report,
        budget=ev.Budget(None),
        roots=roots,
        out=lines.append,
    )
    assert reason == "questions"
    assert report.runs == [] and any("ids" in line for line in lines)


async def test_the_token_budget_stops_cleanly_and_resume_carries_on(
    tmp_path: Path, mini_path: Path, models: list[ScriptedModel], roots: tuple[Path, ...]
) -> None:
    models.extend([_open_count_model()])
    reason, report = await _stand_in_eval(
        tmp_path, mini_path, roots, repeat=2, budget=ev.Budget(300)
    )
    assert reason == "budget"
    assert report.data["stopped"] == {"reason": "budget", "round": 1, "question": "no-answer"}
    assert report.completed() == {(1, "open-count")}
    resumed = ev.Report.load(report.path, roots)
    models.extend([_no_answer_model(), _open_count_model(), _no_answer_model()])
    reason = await ev.run_eval(
        ev.StandInTarget(mini_path),
        resumed,
        budget=ev.Budget(None),
        roots=roots,
        out=lambda line: None,
    )
    assert reason == "done" and resumed.data["stopped"] is None
    assert [(r.round, r.question_id) for r in resumed.runs] == [
        (1, "open-count"),
        (1, "no-answer"),
        (2, "open-count"),
        (2, "no-answer"),
    ]


async def test_rounds_caps_the_rounds_one_invocation_runs(
    tmp_path: Path, mini_path: Path, models: list[ScriptedModel], roots: tuple[Path, ...]
) -> None:
    models.extend([_open_count_model(), _no_answer_model()])
    reason, report = await _stand_in_eval(tmp_path, mini_path, roots, repeat=3, rounds=1)
    assert reason == "rounds"
    assert report.data["stopped"] == {"reason": "rounds", "round": 2, "question": "open-count"}


async def test_the_model_option_reaches_the_app(
    tmp_path: Path, mini_path: Path, models: list[ScriptedModel], roots: tuple[Path, ...]
) -> None:
    models.extend([_open_count_model(), _no_answer_model()])
    _, report = await _stand_in_eval(tmp_path, mini_path, roots, model="claude-haiku-4-5")
    assert ev._model_names_seen == ["claude-haiku-4-5", "claude-haiku-4-5"]
    assert {r.model for r in report.runs} == {"claude-haiku-4-5"}
    assert "CHANNEL_ASK_MODEL" not in os.environ  # restored


# --- the local partner target ------------------------------------------------------

ASK_ADDRESS = "https://channel.example.org/api/ask"
MINT_PATH = "/made-up/mint"
MINT_HEADER = ("x-made-up-header", "made-up-value")


class FakeMint:
    """A made-up local mint in front of a FakePartner: checks the header and cookie,
    then hands out pass 1 for Channel's ask address, until its cap is used."""

    def __init__(self, fake: Any, cookie: str, cap: int = 30) -> None:
        self.fake = fake
        self.cookie = cookie
        self.cap = cap
        self.passes: list[str] = []
        self.requests = 0

    def transport(self) -> httpx.MockTransport:
        async def handler(request: httpx.Request) -> httpx.Response:
            self.requests += 1
            ok = (
                request.method == "POST"
                and str(request.url) == f"{self.fake.issuer}{MINT_PATH}"
                and request.headers.get(MINT_HEADER[0]) == MINT_HEADER[1]
                and request.headers.get("cookie") == self.cookie
                and request.content == b""
            )
            if not ok:
                refusal = {"v": 1, "code": "made_up_refusal", "retryable": False}
                return httpx.Response(401, json=refusal)
            if len(self.passes) >= self.cap:
                return httpx.Response(429, json={"v": 1, "code": "daily_limit", "retryable": False})
            pass1 = self.fake.mint_pass1(aud=ASK_ADDRESS)
            self.passes.append(pass1)
            return httpx.Response(200, json={"v": 1, "pass": pass1, "expires_in": 120})

        return httpx.MockTransport(handler)


class LocalStart:
    """One made-up start of the partner's local copy: its port, secret and cookie."""

    def __init__(self, port: int, cap: int = 30) -> None:
        issuer = f"http://localhost:{port}"
        self.fake = FakePartner(issuer=issuer, ask_address=ASK_ADDRESS, app_origin=issuer)
        self.fake.daily_limit = 1000
        self.cookie = f"made-up-cookie=start-{port}"
        self.mint = FakeMint(self.fake, self.cookie, cap)

    def file_body(self) -> dict[str, Any]:
        return {
            "issuer": self.fake.issuer,
            "app_origin": self.fake.app_origin,
            "shared_secret": self.fake.shared_secret,
            "ask_address": ASK_ADDRESS,
            "mint": {"path": MINT_PATH, "headers": dict([MINT_HEADER]), "cookie": self.cookie},
            "questions": json.loads(json.dumps(LOCAL_QUESTIONS)),
        }

    def write(self, path: Path, **changes: Any) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({**self.file_body(), **changes}))
        path.chmod(0o600)
        return path


class Starts:
    """Routes each round to whichever start the local file names."""

    def __init__(self, *starts: LocalStart) -> None:
        self.by_issuer = {s.fake.issuer: s for s in starts}

    def partner(self, local: Any) -> httpx.MockTransport:
        return self.by_issuer[local.issuer].fake.transport()

    def mint(self, local: Any) -> httpx.MockTransport:
        return self.by_issuer[local.issuer].mint.transport()


@pytest.fixture
def local_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "private" / "local.json"
    monkeypatch.setenv(ev.LOCAL_FILE_ENV, str(path))
    return path


def _local_target(starts: Starts, roots: tuple[Path, ...], clock: FakeClock | None = None) -> Any:
    clock = clock or FakeClock()
    return ev.LocalTarget(
        roots=roots,
        partner_transport=starts.partner,
        mint_transport=starts.mint,
        pacer=ev.MintPacer(clock=clock, sleep=clock.sleep),
    )


def test_the_local_file_is_read_with_every_field(local_path: Path, roots: tuple[Path, ...]) -> None:
    start = LocalStart(8123)
    start.write(local_path)
    local = ev.read_local_file(str(local_path), roots)
    assert (local.issuer, local.app_origin, local.ask_address) == (
        "http://localhost:8123",
        "http://localhost:8123",
        ASK_ADDRESS,
    )
    assert (local.mint_path, dict(local.mint_headers)) == (MINT_PATH, dict([MINT_HEADER]))
    assert (local.questions.kind, local.questions.ids) == ("local", ["l1", "l2"])
    assert local.questions.by_id["l1"].expect.cite == ("station-a/table-a",)
    # Nothing secret or real in its repr, should it ever be printed.
    shown = repr(local)
    assert start.fake.shared_secret not in shown and start.cookie not in shown
    assert MINT_HEADER[1] not in shown and "work items" not in shown
    assert json.loads(local.settings_json()) == {
        "enabled": True,
        "issuer": "http://localhost:8123",
        "ask_address": ASK_ADDRESS,
        "app_origin": "http://localhost:8123",
        "shared_secret": start.fake.shared_secret,
    }


def test_the_local_file_must_be_named_present_private_and_outside_the_repo(
    tmp_path: Path, local_path: Path, fake_repo: tuple[Path, tuple[Path, ...]]
) -> None:
    repo, roots = fake_repo
    with pytest.raises(ev.LocalFileError, match=ev.LOCAL_FILE_ENV):
        ev.read_local_file(None, roots)
    with pytest.raises(ev.LocalFileError, match="missing"):
        ev.read_local_file(str(local_path), roots)
    start = LocalStart(8123)
    start.write(local_path)
    local_path.chmod(0o640)
    with pytest.raises(ev.LocalFileError, match="0600"):
        ev.read_local_file(str(local_path), roots)
    local_path.chmod(0o604)
    with pytest.raises(ev.LocalFileError, match="0600"):
        ev.read_local_file(str(local_path), roots)
    local_path.chmod(0o400)
    assert ev.read_local_file(str(local_path), roots).issuer == start.fake.issuer
    inside = start.write(repo / "sub" / "local.json")
    with pytest.raises(ev.LocalFileError, match="outside the repository"):
        ev.read_local_file(str(inside), roots)
    link = tmp_path / "link.json"
    link.symlink_to(inside)
    with pytest.raises(ev.LocalFileError, match="outside the repository"):
        ev.read_local_file(str(link), roots)


@pytest.mark.parametrize(
    "changes",
    [
        {"issuer": "https://partner.example.test"},  # never a deployed partner
        {"issuer": "http://localhost:8123/"},
        {"issuer": "http://localhost"},
        {"app_origin": "https://elsewhere.example.test/path"},
        {"shared_secret": "short"},
        {"ask_address": "https://channel.example.org/api/other"},
        {"ask_address": 7},
        {"mint": {"path": "no-slash", "headers": {}, "cookie": "c=1"}},
        {"mint": {"path": "/m", "headers": {"bad name": "v"}, "cookie": "c=1"}},
        {"mint": {"path": "/m", "headers": {"cookie": "c=2"}, "cookie": "c=1"}},
        {"mint": {"path": "/m", "headers": {"x-ok": "line\nbreak"}, "cookie": "c=1"}},
        {"mint": {"path": "/m", "headers": {}, "cookie": ""}},
        {"mint": {"path": "/m", "headers": {}}},
        {"mint": "not an object"},
        {"questions": []},
        {"questions": [{"id": "x", "question": "Made up?"}]},  # no expect
    ],
)
def test_the_local_file_refuses_fields_out_of_shape(
    local_path: Path, roots: tuple[Path, ...], changes: dict[str, Any]
) -> None:
    start = LocalStart(8123)
    start.write(local_path, **changes)
    with pytest.raises(ev.LocalFileError) as caught:
        ev.read_local_file(str(local_path), roots)
    message = str(caught.value)
    assert start.fake.shared_secret not in message and start.cookie not in message


def test_the_local_file_must_be_a_json_object(local_path: Path, roots: tuple[Path, ...]) -> None:
    local_path.parent.mkdir(parents=True)
    for body in ("{", "[]"):
        local_path.write_text(body)
        local_path.chmod(0o600)
        with pytest.raises(ev.LocalFileError):
            ev.read_local_file(str(local_path), roots)


async def test_the_mint_is_paced_to_ten_passes_a_minute() -> None:
    clock = FakeClock(start=0.0)
    pacer = ev.MintPacer(limit=10, window=60.0, clock=clock, sleep=clock.sleep)
    for _ in range(10):
        await pacer.wait()
    assert clock.now == 0.0 and clock.sleep_calls == []
    await pacer.wait()  # the 11th waits for the first to leave the window
    assert clock.now == 60.0
    clock.now = 75.0
    for _ in range(9):  # the window now holds only the 11th: nine more go at once
        await pacer.wait()
    assert clock.now == 75.0
    await pacer.wait()
    assert clock.now == 120.0  # 60 s after the 11th
    assert sum(clock.sleep_calls) == 105.0


async def test_the_mint_sends_no_body_and_refuses_anything_but_a_pass(
    local_path: Path, roots: tuple[Path, ...]
) -> None:
    start = LocalStart(8123, cap=1)
    local = ev.read_local_file(str(start.write(local_path)), roots)
    clock = FakeClock()
    pacer = ev.MintPacer(clock=clock, sleep=clock.sleep)
    async with ev.Minter(local, transport=start.mint.transport(), pacer=pacer) as minter:
        assert await minter.mint() == start.mint.passes[0]
        with pytest.raises(ev.MintRefused) as capped:
            await minter.mint()
    assert capped.value.code == "daily_limit"

    def answering(response: httpx.Response) -> httpx.MockTransport:
        return httpx.MockTransport(lambda request: response)

    for response, code in [
        (httpx.Response(200, json={"v": 2, "pass": "x", "expires_in": 120}), "unavailable"),
        (httpx.Response(200, json={"v": 1, "pass": "", "expires_in": 120}), "unavailable"),
        (httpx.Response(200, text="<html>signed out</html>"), "unavailable"),
        (httpx.Response(200, json=["not", "an", "object"]), "unavailable"),
        (httpx.Response(200, json={"v": 1, "pass": "x", "expires_in": "120"}), "unavailable"),
        (httpx.Response(200, json={"v": 1, "pass": "x" * 2049, "expires_in": 120}), "unavailable"),
        (httpx.Response(302, headers={"location": "/sign-in"}), "unavailable"),
        (httpx.Response(503, json={"v": 1, "code": "ask_off", "retryable": False}), "ask_off"),
    ]:
        async with ev.Minter(local, transport=answering(response), pacer=pacer) as minter:
            with pytest.raises(ev.MintRefused) as refused:
                await minter.mint()
        assert refused.value.code == code

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("made up")

    transport = httpx.MockTransport(unreachable)
    async with ev.Minter(local, transport=transport, pacer=pacer) as minter:
        with pytest.raises(ev.MintRefused) as refused:
            await minter.mint()
    assert refused.value.code == "unreachable"


def _local_report(tmp_path: Path, local_path: Path, roots: tuple[Path, ...], repeat: int) -> Any:
    qset = ev.read_local_file(str(local_path), roots).questions
    return _report(tmp_path, qset, target="local", repeat=repeat)


async def test_the_local_target_asks_channels_app_with_a_minted_pass(
    tmp_path: Path,
    local_path: Path,
    models: list[ScriptedModel],
    roots: tuple[Path, ...],
    capsys: pytest.CaptureFixture[str],
) -> None:
    start = LocalStart(8123)
    start.write(local_path)
    models.extend([_open_count_model(), _no_answer_model()])
    report = _local_report(tmp_path, local_path, roots, repeat=1)
    reason = await ev.run_eval(
        _local_target(Starts(start), roots), report, budget=ev.Budget(None), roots=roots
    )
    assert reason == "done"
    answered, refused = report.runs
    assert (answered.outcome, answered.grade, answered.tokens_in) == ("answer", "right", 300)
    assert answered.statements[0]["text"] == OPEN_COUNT_TEXT
    assert (refused.outcome, refused.grade) == ("not_supported", "right")
    assert len(start.mint.passes) == 2
    endpoints = [c.endpoint for c in start.fake.calls]
    assert endpoints.count("swap") == 2 and "read" in endpoints
    assert report.data["starts"] == [{"round": 1, "issuer": "http://localhost:8123"}]
    # Neither the secret, the cookie, the header's value nor a pass leaves the run.
    printed = capsys.readouterr()
    written = report.path.read_text() + report.sheet_path.read_text()
    for secret in (start.fake.shared_secret, start.cookie, MINT_HEADER[1], *start.mint.passes):
        assert secret not in printed.out and secret not in printed.err
        assert secret not in written
    # A local question and answer stay in the report: the terminal gets positions.
    assert OPEN_COUNT_TEXT not in printed.out
    assert "How many work items are open?" not in printed.out and "l1" not in printed.out
    assert "#1" in printed.out


async def test_the_local_target_keeps_each_refused_answer_in_the_report_only(
    tmp_path: Path,
    local_path: Path,
    models: list[ScriptedModel],
    roots: tuple[Path, ...],
    capsys: pytest.CaptureFixture[str],
) -> None:
    start = LocalStart(8123)
    start.write(local_path)
    models.extend([_refused_then_open_model(), _no_answer_model()])
    report = _local_report(tmp_path, local_path, roots, repeat=1)
    reason = await ev.run_eval(
        _local_target(Starts(start), roots), report, budget=ev.Budget(None), roots=roots
    )
    assert reason == "done"
    answered, unanswered = report.runs
    assert (answered.outcome, answered.grade, answered.tries) == ("answer", "right", 2)
    (kept,) = answered.refused_answers
    assert kept["check"] == 1
    assert "+".join(kept["codes"]) == answered.refused
    assert {"code": "count_noun", "statement": 1, "fact": 1} in kept["reasons"]
    assert kept["statements"][0]["text"] == "7 items are open."
    assert unanswered.refused_answers == []
    saved = json.loads(report.path.read_text())
    assert saved["runs"][0]["refused_answers"] == [kept]
    sheet = report.sheet_path.read_text()
    assert f"refused (check 1): {', '.join(kept['codes'])}" in sheet
    assert "   1. 7 items are open." in sheet
    # Like every local answer, it stays out of the terminal.
    assert "7 items are open." not in capsys.readouterr().out


async def test_the_stand_in_keeps_no_refused_answer(
    tmp_path: Path, mini_path: Path, models: list[ScriptedModel], roots: tuple[Path, ...]
) -> None:
    models.extend([_refused_then_open_model(), _no_answer_model()])
    _, report = await _stand_in_eval(tmp_path, mini_path, roots)
    answered = report.runs[0]
    assert answered.refused != "" and answered.refused_answers == []
    assert "refused (check" not in report.sheet_path.read_text()


def test_a_refused_answer_is_kept_whole_only_up_to_its_cap() -> None:
    reasons = (ac.Reason("shape", 1, None),)
    result = ac.CheckResult(False, reasons, ())
    small = ev._refused_answer(1, {"statements": [{"text": "x"}]}, result)
    assert small == {
        "check": 1,
        "codes": ["shape"],
        "reasons": [{"code": "shape", "statement": 1, "fact": None}],
        "statements": [{"text": "x"}],
    }
    big = ev._refused_answer(2, {"statements": ["y" * ev.MAX_REFUSED_BYTES]}, result)
    assert big["statements"] == {"too_long_bytes": ev.MAX_REFUSED_BYTES + 4}
    odd = ev._refused_answer(3, "not an object", result)
    assert odd["statements"] is None
    # A lone surrogate can't be written as UTF-8: the answer is kept as unreadable.
    lone = ev._refused_answer(4, {"statements": [{"text": "\ud800"}]}, result)
    assert lone["statements"] == {"unreadable": True}


def test_the_sheet_shows_a_refused_answer_of_any_shape(tmp_path: Path, local_set: Any) -> None:
    report = _report(tmp_path, local_set, target="local", repeat=1)
    run = ev.Run(round=1, question_id="l1", outcome="not_supported", status=200)
    run.refused_answers = [
        {"check": 1, "codes": ["shape"], "statements": "odd"},
        {"check": 2, "codes": [], "statements": [{"text": "z"}, 4]},
        {"statements": [{"text": "hand-edited"}]},  # a report edited by hand
    ]
    report.add(run)
    sheet = ev.render_sheet(report)
    assert "refused (check 1): shape" in sheet and '   1. "odd"' in sheet
    assert "refused (check 2): -" in sheet and "   1. z" in sheet and "   2. 4" in sheet
    assert "refused (check ?): -" in sheet and "   1. hand-edited" in sheet


async def test_the_local_file_and_its_questions_are_read_again_every_round(
    tmp_path: Path,
    local_path: Path,
    models: list[ScriptedModel],
    roots: tuple[Path, ...],
) -> None:
    first, second = LocalStart(8123), LocalStart(8124)
    first.write(local_path)

    class NextStartEachRound(ev.LocalTarget):
        """Restarts the partner's copy between rounds, as a person would, and edits a
        question's wording and expectation (its id stays)."""

        @contextlib.asynccontextmanager
        async def round(self, round_no: int, report: Any) -> Any:
            if round_no == 2:
                questions = json.loads(json.dumps(LOCAL_QUESTIONS))
                questions[0]["question"] = "Reworded: how many are open?"
                questions[0]["expect"]["must"] = ["words the answer lacks"]
                second.write(local_path, questions=questions)
            async with super().round(round_no, report) as link:
                yield link

    clock = FakeClock()
    starts = Starts(first, second)
    target = NextStartEachRound(
        roots=roots,
        partner_transport=starts.partner,
        mint_transport=starts.mint,
        pacer=ev.MintPacer(clock=clock, sleep=clock.sleep),
    )
    models.extend(
        [_open_count_model(), _no_answer_model(), _open_count_model(), _no_answer_model()]
    )
    report = _local_report(tmp_path, local_path, roots, repeat=2)
    reason = await ev.run_eval(
        target, report, budget=ev.Budget(None), roots=roots, rounds=2, out=lambda line: None
    )
    assert reason == "done"
    assert (len(first.mint.passes), len(second.mint.passes)) == (2, 2)
    assert [c.endpoint for c in first.fake.calls].count("swap") == 2
    assert [c.endpoint for c in second.fake.calls].count("swap") == 2
    assert [s["issuer"] for s in report.data["starts"]] == [
        "http://localhost:8123",
        "http://localhost:8124",
    ]
    assert [(r.round, r.question_id, r.grade) for r in report.runs] == [
        (1, "l1", "right"),
        (1, "l2", "right"),
        (2, "l1", "partial"),  # graded by round 2's expectation
        (2, "l2", "right"),
    ]
    assert report.runs[2].question == "Reworded: how many are open?"


async def test_a_mint_cap_mid_round_stops_cleanly_and_resumes_on_a_new_start(
    tmp_path: Path,
    local_path: Path,
    models: list[ScriptedModel],
    roots: tuple[Path, ...],
) -> None:
    capped, fresh = LocalStart(8123, cap=1), LocalStart(8124)
    capped.write(local_path)
    models.append(_open_count_model())
    report = _local_report(tmp_path, local_path, roots, repeat=2)
    lines: list[str] = []
    reason = await ev.run_eval(
        _local_target(Starts(capped, fresh), roots),
        report,
        budget=ev.Budget(None),
        roots=roots,
        out=lines.append,
    )
    assert reason == "mint_refused"
    assert report.data["stopped"] == {
        "reason": "mint_refused",
        "code": "daily_limit",
        "round": 1,
        "question": "l2",
    }
    assert report.completed() == {(1, "l1")}
    assert any("daily_limit" in line for line in lines)
    assert capped.mint.requests == 2  # one refusal, never retried
    fresh.write(local_path)
    resumed = ev.Report.load(report.path, roots)
    models.extend([_no_answer_model()])
    reason = await ev.run_eval(
        _local_target(Starts(capped, fresh), roots),
        resumed,
        budget=ev.Budget(None),
        roots=roots,
        rounds=1,
        out=lambda line: None,
    )
    assert reason == "rounds"  # round 1 finished; round 2 waits for the next invocation
    assert [(r.round, r.question_id) for r in resumed.runs] == [(1, "l1"), (1, "l2")]
    assert len(fresh.mint.passes) == 1


async def test_a_bad_local_file_at_a_round_stops_cleanly(
    tmp_path: Path,
    local_path: Path,
    models: list[ScriptedModel],
    roots: tuple[Path, ...],
) -> None:
    start = LocalStart(8123)
    start.write(local_path)
    report = _local_report(tmp_path, local_path, roots, repeat=1)
    local_path.chmod(0o644)
    reason = await ev.run_eval(
        _local_target(Starts(start), roots),
        report,
        budget=ev.Budget(None),
        roots=roots,
        out=lambda line: None,
    )
    assert reason == "local_file"
    assert report.runs == [] and start.mint.requests == 0


# --- the command line -----------------------------------------------------------


def test_main_refuses_an_output_folder_inside_the_repo(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = ev.main(["--out", str(ROOT / "partner-ask-eval-out")])
    assert code == 2
    assert "inside the repository" in capsys.readouterr().err
    assert not (ROOT / "partner-ask-eval-out").exists()


def test_main_takes_local_questions_only_from_the_local_file(
    tmp_path: Path, mini_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = ["--out", str(tmp_path / "out")]
    assert ev.main(["--target", "local", "--questions", str(mini_path), *out]) == 2
    assert "local file" in capsys.readouterr().err


def test_main_refuses_a_question_file_that_is_not_made_up(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write_set(tmp_path, {"set": "real", "questions": LOCAL_QUESTIONS}, "real.json")
    assert ev.main(["--questions", str(path), "--out", str(tmp_path / "out")]) == 2
    assert "made-up" in capsys.readouterr().err


def test_main_refuses_the_local_target_until_its_file_is_ready(
    tmp_path: Path,
    local_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    roots: tuple[Path, ...],
) -> None:
    out = tmp_path / "out"
    argv = ["--target", "local", "--out", str(out)]
    monkeypatch.delenv(ev.LOCAL_FILE_ENV)
    assert ev.main(argv, roots=roots) == 2
    assert ev.LOCAL_FILE_ENV in capsys.readouterr().err
    monkeypatch.setenv(ev.LOCAL_FILE_ENV, str(local_path))
    LocalStart(8123).write(local_path).chmod(0o644)
    assert ev.main(argv, roots=roots) == 2
    assert "0600" in capsys.readouterr().err
    assert not out.exists()  # refused before any report was written


def test_main_runs_the_made_up_set_and_prints_the_summary(
    tmp_path: Path,
    mini_path: Path,
    models: list[ScriptedModel],
    capsys: pytest.CaptureFixture[str],
) -> None:
    models.extend([_open_count_model(), _no_answer_model()])
    out = tmp_path / "out"
    code = ev.main(["--questions", str(mini_path), "--repeat", "1", "--out", str(out)])
    printed = capsys.readouterr().out
    assert code == 0
    assert "Verdict: pass" in printed
    assert "scaled" in printed  # 2 questions, 1 run: the thresholds are scaled
    (report,) = out.glob("*.json")
    assert ev.main(["--summarize", str(report)]) == 0
    assert "Verdict: pass" in capsys.readouterr().out


def test_summarize_uses_corrected_grades(
    tmp_path: Path, local_set: Any, capsys: pytest.CaptureFixture[str], roots: tuple[Path, ...]
) -> None:
    report = ev.Report.new(tmp_path / "out", local_set, target="local", repeat=1, model="m")
    report.add(_answer_run("l1"))
    report.add(_answer_run("l2"))
    report.save(roots)
    assert ev.main(["--summarize", str(report.path)], roots=roots) == 0
    printed = capsys.readouterr().out
    assert "Verdict: incomplete" in printed
    assert OPEN_COUNT_TEXT not in printed  # a local answer never reaches the terminal
    # Local questions are labelled by position, never by the file's own ids.
    assert any(line.startswith("#1 ") for line in printed.splitlines())
    assert not any(line.startswith("l1") for line in printed.splitlines())
    data = json.loads(report.path.read_text())
    for run in data["runs"]:
        run["grade"], run["says_so"] = "right", None
    report.path.write_text(json.dumps(data))
    assert ev.main(["--summarize", str(report.path)], roots=roots) == 0
    assert "Verdict: pass" in capsys.readouterr().out


def test_main_resumes_on_the_reports_own_model(
    tmp_path: Path,
    mini_path: Path,
    models: list[ScriptedModel],
    capsys: pytest.CaptureFixture[str],
) -> None:
    models.extend([_open_count_model()])
    out = tmp_path / "out"
    base = ["--questions", str(mini_path)]
    argv = [*base, "--repeat", "1", "--model", "claude-haiku-4-5", "--stop-after", "1"]
    assert ev.main([*argv, "--out", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "Stopped at round 1, no-answer: the token budget is spent" in printed
    (report,) = out.glob("*.json")
    assert ev.main([*base, "--resume", str(report), "--model", "claude-opus-4-6"]) == 2
    assert "drop --model" in capsys.readouterr().err
    models.extend([_no_answer_model()])
    assert ev.main([*base, "--resume", str(report)]) == 0
    assert ev._model_names_seen == ["claude-haiku-4-5", "claude-haiku-4-5"]
    assert "Verdict: pass" in capsys.readouterr().out


def test_a_runner_failure_keeps_the_report_and_prints_only_its_type(
    tmp_path: Path,
    mini_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def failing(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("made-up text that must not print")

    monkeypatch.setattr(ev, "ask_once", failing)
    out = tmp_path / "out"
    assert ev.main(["--questions", str(mini_path), "--out", str(out)]) == 3
    printed = capsys.readouterr()
    assert "RuntimeError" in printed.err
    assert "made-up text" not in printed.err + printed.out
    (report,) = out.glob("*.json")
    stopped = json.loads(report.read_text())["stopped"]
    assert stopped == {"reason": "error", "type": "RuntimeError"}


def test_an_interrupt_keeps_what_finished(
    tmp_path: Path,
    mini_path: Path,
    models: list[ScriptedModel],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    real_ask_once = ev.ask_once
    asked: list[str] = []

    async def interrupting(link: Any, question: Any, round_no: int) -> Any:
        if asked:
            raise KeyboardInterrupt
        asked.append(question.id)
        return await real_ask_once(link, question, round_no)

    monkeypatch.setattr(ev, "ask_once", interrupting)
    models.extend([_open_count_model()])
    out = tmp_path / "out"
    assert ev.main(["--questions", str(mini_path), "--out", str(out)]) == 0
    assert "interrupted" in capsys.readouterr().out
    (report,) = out.glob("*.json")
    data = json.loads(report.read_text())
    assert data["stopped"] == {"reason": "interrupted"}
    assert [r["question_id"] for r in data["runs"]] == ["open-count"]


# --- live run 1: why each run ended --------------------------------------------------------


def _refused_twice_model() -> ScriptedModel:
    unsupported = {
        "text": "99 items are open.",
        "project": "project-a",
        "facts": [{"read": "r1", "kind": "total", "value": 6}],
    }
    return ScriptedModel(
        [call("rows", **OPEN_ITEMS)],
        [call("submit_answer", statements=[unsupported])],
        [call("submit_answer", statements="not a list")],
    )


async def test_refused_codes_and_the_stop_reach_the_report_the_sheet_and_the_console(
    tmp_path: Path, mini_path: Path, models: list[ScriptedModel], roots: tuple[Path, ...]
) -> None:
    models.extend([_refused_twice_model(), _no_answer_model()])
    lines: list[str] = []
    _, report = await _stand_in_eval(tmp_path, mini_path, roots, out=lines.append)
    twice, none = report.runs
    assert twice.outcome == "not_supported"
    assert twice.refused == "unlisted_number+count_noun+count_in_text/shape"
    assert twice.stop == "no_answer_passed_the_check"
    saved = json.loads(report.path.read_text())["runs"]
    assert (saved[0]["refused"], saved[0]["stop"]) == (twice.refused, twice.stop)
    sheet = report.sheet_path.read_text()
    assert "refused unlisted_number+count_noun+count_in_text/shape" in sheet
    assert "stop no_answer_passed_the_check" in sheet
    assert "stop no_answer_was_submitted" in sheet
    (line,) = [line for line in lines if "open-count" in line]
    assert line.endswith(
        "refused unlisted_number+count_noun+count_in_text/shape  stop no_answer_passed_the_check"
    )
    (other,) = [line for line in lines if "no-answer" in line]
    assert "refused" not in other and other.endswith("stop no_answer_was_submitted")


def test_the_stream_reader_takes_refused_and_stop_from_the_context() -> None:
    capture = ev._Capture()
    capture.ctx = mock.MagicMock(report={"tries": 2, "refused": "shape/shape", "stop": "x:y"})
    reader = ev.StreamReader(FakeClock())
    reader.feed(_frame({"type": "error", "code": "not_supported", "retryable": False, "read": []}))
    run = reader.run(round_no=1, question_id="q", status=200, body=b"", capture=capture)
    assert (run.refused, run.stop, run.tries) == ("shape/shape", "x:y", 2)
    bare = ev.StreamReader(FakeClock()).run(
        round_no=1, question_id="q", status=200, body=b"", capture=None
    )
    assert (bare.refused, bare.stop) == ("", "")


def test_a_report_from_before_refused_and_stop_still_loads(
    tmp_path: Path, made_up: Any, roots: tuple[Path, ...]
) -> None:
    report = ev.Report.new(tmp_path / "out", made_up, target="stand-in", repeat=1, model="m")
    report.add(_answer_run(made_up.ids[0]))
    report.save(roots)
    data = json.loads(report.path.read_text())
    for run in data["runs"]:
        del run["refused"], run["stop"]
    report.path.write_text(json.dumps(data))
    loaded = ev.Report.load(report.path, roots)
    (run,) = loaded.runs
    assert (run.refused, run.stop) == ("", "")
    assert "refused" not in ev.render_sheet(loaded)


def test_the_earliest_due_question_stresses_the_weekday_check(made_up: Any) -> None:
    assert "weekday_mismatch" in made_up.by_id["earliest-due"].stresses
