# Copyright (c) 2026 John Carter. All rights reserved.
"""Unit tests for ``_infer_next_version`` in tasks.py (#318).

Regression context: the ``dev`` pre-release tag is force-recreated on every
push to ``development`` by CI (ADR-0010), so an unconstrained
``git describe --tags --abbrev=0`` returns ``dev`` and the semver parse
crashed with ``ValueError: invalid literal for int() with base 10: 'dev'``.
The fix constrains describe to ``--match "v*"`` and degrades gracefully on
any tag that still isn't ``vX.Y.Z``-form.
"""

from __future__ import annotations

import importlib.util
import shlex
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
TASKS_PATH = ROOT / "tasks.py"

# Load tasks.py as a module — it lives at the repo root, not in a package.
# Registered under a non-clashing name so a hypothetical third-party
# ``tasks`` module is never shadowed.
_spec = importlib.util.spec_from_file_location("channel_tasks", TASKS_PATH)
assert _spec is not None and _spec.loader is not None
channel_tasks = importlib.util.module_from_spec(_spec)
sys.modules["channel_tasks"] = channel_tasks
_spec.loader.exec_module(channel_tasks)

_infer_next_version = channel_tasks._infer_next_version


class FakeCtx:
    """Minimal invoke.Context stand-in with canned per-command responses.

    ``describe`` answers the ``git describe`` call and ``log`` answers the
    ``git log`` call; passing an Exception instance makes that call raise
    (mirroring invoke's UnexpectedExit on a non-zero git exit).
    """

    def __init__(self, describe: str | Exception, log: str | Exception = ""):
        self._describe = describe
        self._log = log
        self.commands: list[str] = []

    def run(self, cmd: str, hide: bool = False) -> SimpleNamespace:
        self.commands.append(cmd)
        result = self._describe if cmd.startswith("git describe") else self._log
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(stdout=result)


# ── describe is constrained to release tags ──────────────────────────────────


def test_describe_only_matches_release_tags():
    """The describe call must carry a --match v* pattern so ``dev`` is never returned."""
    ctx = FakeCtx(describe="v0.20.0")
    _infer_next_version(ctx)
    describe_cmd = ctx.commands[0]
    assert "--match" in describe_cmd
    assert "v*" in describe_cmd


# ── vX.Y.Z tags parse exactly as before ──────────────────────────────────────


def test_patch_bump_from_fix_commit():
    ctx = FakeCtx(describe="v1.2.3", log="fix: repair a thing")
    assert _infer_next_version(ctx) == "1.2.4"


def test_minor_bump_from_feat_commit():
    ctx = FakeCtx(describe="v1.2.3", log="chore: tidy\nfeat(ui): add a thing")
    assert _infer_next_version(ctx) == "1.3.0"


def test_major_bump_from_breaking_change():
    ctx = FakeCtx(describe="v1.2.3", log="feat!: break the world")
    assert _infer_next_version(ctx) == "2.0.0"


def test_major_bump_wins_over_later_feat():
    ctx = FakeCtx(describe="v1.2.3", log="chore: x\nBREAKING CHANGE: y\nfeat: z")
    assert _infer_next_version(ctx) == "2.0.0"


def test_empty_log_defaults_to_patch_bump():
    ctx = FakeCtx(describe="v1.2.3", log="")
    assert _infer_next_version(ctx) == "1.2.4"


# ── no-release-tag fallback is unchanged ─────────────────────────────────────


def test_no_tags_at_all_falls_back_to_v000():
    ctx = FakeCtx(describe=Exception("fatal: No tags can describe"), log=Exception("fatal"))
    assert _infer_next_version(ctx) == "0.0.1"


def test_no_tags_with_feat_commits_bumps_minor():
    ctx = FakeCtx(describe=Exception("fatal: No tags can describe"), log="feat: first feature")
    assert _infer_next_version(ctx) == "0.1.0"


# ── regression: non-semver tag no longer crashes ─────────────────────────────


def test_dev_tag_degrades_gracefully_instead_of_valueerror():
    """The #318 crash shape: a non-semver nearest tag must not raise."""
    ctx = FakeCtx(describe="dev", log=Exception("fatal: bad revision"))
    assert _infer_next_version(ctx) == "0.0.1"


def test_v_glob_tag_that_is_not_semver_degrades_gracefully():
    """A tag like ``vNext`` matches the v* glob but is not vX.Y.Z-form."""
    ctx = FakeCtx(describe="vNext", log=Exception("fatal: bad revision"))
    assert _infer_next_version(ctx) == "0.0.1"


def test_prerelease_v_tag_degrades_gracefully():
    """``v1.2.3-rc.1`` matches the glob but not the strict vX.Y.Z parse."""
    ctx = FakeCtx(describe="v1.2.3-rc.1", log="feat: something")
    assert _infer_next_version(ctx) == "0.1.0"


def test_unparseable_tag_resets_log_range_to_full_history():
    """After the parse fallback, the git log must cover all history, not the bad tag."""
    ctx = FakeCtx(describe="dev", log="")
    _infer_next_version(ctx)
    assert ctx.commands[1].startswith("git log HEAD ")


def test_first_release_in_a_real_untagged_repo_counts_feat_commits(tmp_path):
    """Real git: a ``v0.0.0..HEAD`` range is fatal when no such tag exists.

    The FakeCtx tests above can't see that, which is how the first release
    would have shipped as 0.0.1.
    """

    def git(cmd: str) -> SimpleNamespace:
        return subprocess.run(
            shlex.split(cmd), cwd=tmp_path, check=True, capture_output=True, text=True
        )

    git("git init -q")
    identity = "-c user.name=t -c user.email=t@example.com -c commit.gpgsign=false"
    git(f"git {identity} commit -q --allow-empty -m 'feat: first feature'")
    git(f"git {identity} commit -q --allow-empty -m 'fix: later fix'")
    git("git tag dev")

    ctx = SimpleNamespace(run=lambda cmd, hide=False: git(cmd))
    assert _infer_next_version(ctx) == "0.1.0"


# ── deploy reads the origin secret from the path the stack creates ───────────


@pytest.mark.parametrize(
    ("env", "path"),
    [
        ("prod", "/channel/origin-verify-secret"),
        ("dev", "/channel/dev/origin-verify-secret"),
    ],
)
def test_origin_verify_secret_reads_the_stack_parameter_path(env, path):
    """A wrong path silently falls back to the placeholder, so CloudFront 403s."""
    commands: list[str] = []

    def run(cmd: str, **_: object) -> SimpleNamespace:
        commands.append(cmd)
        return SimpleNamespace(stdout="s3cret\n")

    assert channel_tasks._origin_verify_secret(SimpleNamespace(run=run), env) == "s3cret"
    assert f"--name {path} " in commands[0]


# ── worktree_setup runs the fresh-checkout dependency prep (#333) ─────────────


class RecordingCtx:
    """Context stand-in that records every ``run`` command, ignoring kwargs.

    ``worktree_setup`` shells out with ``pty=True``; this fake accepts (and
    discards) any keyword args so the recorded command list is all the test
    needs to assert against.
    """

    def __init__(self) -> None:
        self.commands: list[str] = []

    def run(self, cmd: str, *args: object, **kwargs: object) -> None:
        self.commands.append(cmd)


def test_worktree_setup_runs_python_then_node_dep_prep():
    """The three prep commands run in order: python sync, then ui/, then desktop/."""
    ctx = RecordingCtx()
    channel_tasks.worktree_setup.body(ctx)
    assert ctx.commands == [
        "uv sync --all-extras --group infra",
        f"cd {channel_tasks.UI} && npm install",
        f"cd {channel_tasks.DESKTOP} && npm install",
    ]


def test_worktree_setup_python_sync_matches_ci_infra_jobs():
    """The Python step must carry --all-extras --group infra (matches ci.yml infra jobs)."""
    ctx = RecordingCtx()
    channel_tasks.worktree_setup.body(ctx)
    assert ctx.commands[0] == "uv sync --all-extras --group infra"


def test_worktree_setup_uses_npm_install_not_ci():
    """npm install (not npm ci) keeps re-runs idempotent + non-destructive."""
    ctx = RecordingCtx()
    channel_tasks.worktree_setup.body(ctx)
    node_cmds = [c for c in ctx.commands if "npm" in c]
    assert len(node_cmds) == 2
    assert all("npm install" in c and "npm ci" not in c for c in node_cmds)


# ── per-run DynamoDB Local port knob (#466) ──────────────────────────────────

_resolve_dynamo_port = channel_tasks._resolve_dynamo_port
_dynamo_container_name = channel_tasks._dynamo_container_name


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_dynamo_port_defaults_when_unset(raw):
    """Unset/blank CHANNEL_DYNAMO_PORT keeps the historical 8000."""
    assert _resolve_dynamo_port(raw) == channel_tasks.DYNAMO_LOCAL_PORT == 8000


def test_dynamo_port_honours_explicit_override():
    assert _resolve_dynamo_port("8123") == 8123


def test_dynamo_port_tolerates_surrounding_whitespace():
    assert _resolve_dynamo_port("  8123  ") == 8123


@pytest.mark.parametrize(
    "raw",
    [
        "eight-thousand",
        "80.80",
        "-1",
        "0",
        "65536",
        # Non-ASCII numerals. str.isdigit() accepts all three and int()
        # converts the latter two, so a naive check would silently yield
        # ports 5 and 8123. str.isdecimal() also accepts them — only an
        # ASCII check rejects them.
        "²",  # superscript two
        "٥",  # Arabic-Indic five
        "８１２３",  # fullwidth 8123
    ],
)
def test_dynamo_port_rejects_non_port_values(raw):
    """A typo'd port must raise, never silently fall back.

    Falling back would drop the caller onto the shared container while
    they believe they are isolated — the #466 confusion, reintroduced.
    """
    with pytest.raises(ValueError, match="CHANNEL_DYNAMO_PORT"):
        _resolve_dynamo_port(raw)


def test_default_port_keeps_the_historical_container_name():
    assert _dynamo_container_name(8000) == "channel-dynamo-local"


def test_non_default_port_gets_its_own_container_name():
    """Two ports must never contend over one container name."""
    assert _dynamo_container_name(8123) == "channel-dynamo-local-8123"
    assert _dynamo_container_name(8123) != _dynamo_container_name(8000)


def test_module_constants_wire_the_helpers_together():
    """DYNAMO_CONTAINER is derived from DYNAMO_PORT, not hardcoded."""
    assert _dynamo_container_name(channel_tasks.DYNAMO_PORT) == channel_tasks.DYNAMO_CONTAINER
