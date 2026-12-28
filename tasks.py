# Copyright (c) 2026 John Carter. All rights reserved.
"""
Invoke task definitions for Channel.

Usage:
    uv run inv --list                       # list all tasks
    uv run inv lint                         # lint + typecheck everything
    uv run inv fmt                          # auto-format Python source
    uv run inv test                         # run unit + integration + frontend tests
    uv run inv test-unit                    # unit tests only (no external deps)
    uv run inv test-integration             # integration tests (requires DynamoDB Local)
    uv run inv dev                          # start DynamoDB Local + API + UI dev servers
    uv run inv e2e                          # run e2e tests against deployed stack
    uv run inv e2e-local                    # run e2e tests against local dev stack (inv dev must be running)
    uv run inv deploy                       # deploy to AWS via CDK
    uv run inv synth                        # synthesize CDK template (runs Docker asset bundling; needs Docker running)
    uv run inv outputs                      # print CloudFormation stack outputs
    uv run inv check-blockers               # sweep the backlog for stale `Blocked by #N` refs
    uv run inv install-hooks               # install pre-push hook (run once after clone)
    uv run inv worktree-setup              # prep a fresh worktree: python + ui/ + desktop/ deps
    uv run inv pre-push                    # full local CI gate (lint+typecheck+unit+combined-coverage+frontend+desktop)
    uv run inv test-combined-coverage      # unit+integration combined 100% gate (matches CI; requires DynamoDB Local)
"""

import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from invoke import Exit, task

ROOT = Path(__file__).parent
UI = ROOT / "ui"
DESKTOP = ROOT / "desktop"
INFRA = ROOT / "infra"
REGION = "us-east-1"
# DynamoDB Local always listens on 8000 *inside* the container — only the
# host side of the mapping is configurable, so it is always <host>:8000.
DYNAMO_LOCAL_PORT = 8000


def _resolve_dynamo_port(raw: str | None) -> int:
    """Host port for DynamoDB Local, from ``CHANNEL_DYNAMO_PORT`` (#466).

    Concurrent runs are isolated at the *table* level by
    ``tests/integration/conftest.py``, which is enough for the common
    case. This knob covers the coarser contention: ``inv dev`` force-
    removes the shared container on startup, taking an in-flight
    integration run's tables down with it. A worker that exports
    ``CHANNEL_DYNAMO_PORT`` gets its own container (named for the port)
    and stops sharing that fate.

    An unparseable value raises rather than falling back to the default:
    a silent fallback would put the caller back on the shared container
    while they believe they are isolated — the exact confusion #466 is
    about. Note this resolves at **import** time, so a typo'd value
    fails every invoke task (``inv --list`` included), not just the
    DynamoDB ones. That blast radius is accepted deliberately: the
    variable is opt-in, so a malformed one is always a mistake worth
    surfacing immediately, and the message names the variable.
    """
    value = (raw or "").strip()
    if not value:
        return DYNAMO_LOCAL_PORT
    # ``isascii()`` matters: ``str.isdigit()`` alone accepts non-ASCII
    # numerals, and ``int()`` happily converts them — so "٥" (Arabic-Indic
    # five) and "８１２３" (fullwidth) would sail through as ports 5 and
    # 8123. ``isdecimal()`` is not enough either; it accepts both. A port
    # is ASCII digits or it is not a port.
    if not (value.isascii() and value.isdigit()) or not 1 <= int(value) <= 65535:
        raise ValueError(f"CHANNEL_DYNAMO_PORT must be a TCP port number, got {raw!r}")
    return int(value)


def _dynamo_container_name(port: int) -> str:
    """Container name for a DynamoDB Local host ``port`` (#466).

    The default port keeps the historical name, so existing containers
    and every ``docker rm -f channel-dynamo-local`` in muscle memory
    still resolve. A non-default port gets its own name — two containers
    cannot share one, and the name is what ``inv dev`` force-removes.
    """
    if port == DYNAMO_LOCAL_PORT:
        return "channel-dynamo-local"
    return f"channel-dynamo-local-{port}"


DYNAMO_PORT = _resolve_dynamo_port(os.environ.get("CHANNEL_DYNAMO_PORT"))
DYNAMO_CONTAINER = _dynamo_container_name(DYNAMO_PORT)
API_PORT = 8001
UI_PORT = 5173


# ── Helpers ───────────────────────────────────────────────────────────────────


def _stack_name(env="prod"):
    return "ChannelStack" if env == "prod" else f"ChannelStack-{env}"


def _infer_next_version(ctx):
    """Infer the next semver from commits since the last release tag (vX.Y.Z).

    Only ``v*`` tags are considered: the ``dev`` pre-release tag is
    force-recreated on every push to ``development`` by the
    publish-dev-artifacts CI job (ADR-0010), so an unconstrained
    ``git describe`` would return ``dev`` and crash the semver parse (#318).
    """
    try:
        last_tag = ctx.run('git describe --tags --match "v*" --abbrev=0', hide=True).stdout.strip()
    except Exception:
        last_tag = "v0.0.0"

    # Defensive parse: a tag can match the ``v*`` glob without being
    # vX.Y.Z-form (e.g. ``vNext``). Treat an unparseable tag like no
    # release tag at all rather than crashing (#318).
    parsed = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", last_tag)
    if parsed is None:
        last_tag = "v0.0.0"
        major, minor, patch = 0, 0, 0
    else:
        major, minor, patch = (int(g) for g in parsed.groups())

    # With no usable release tag there is no ``v0.0.0`` ref to start a range
    # from, so walk the whole history instead. A ``v0.0.0..HEAD`` range fails
    # in git and would make the first release a patch (0.0.1).
    log_range = "HEAD" if last_tag == "v0.0.0" else f"{last_tag}..HEAD"
    try:
        log = ctx.run(f"git log {log_range} --pretty=format:%s", hide=True).stdout.strip()
    except Exception:
        log = ""

    bump = "patch"
    for msg in log.splitlines():
        if re.search(r"^[a-z]+(\(.+\))?!:|BREAKING CHANGE", msg):
            bump = "major"
            break
        elif re.search(r"^feat(\(.+\))?:", msg) and bump != "major":
            bump = "minor"

    if bump == "major":
        return f"{major + 1}.0.0"
    elif bump == "minor":
        return f"{major}.{minor + 1}.0"
    else:
        return f"{major}.{minor}.{patch + 1}"


def _aws_account(ctx) -> str:
    """Get the current AWS account ID via STS."""
    return ctx.run(
        "aws sts get-caller-identity --query Account --output text",
        hide=True,
    ).stdout.strip()


def _ssm_param_path(name: str, env: str) -> str:
    """Return the SSM path of a stack-created parameter.

    Must match ``_ssm_path`` in ``infra/stacks/channel_stack.py``: prod has no
    env segment.
    """
    return f"/channel/{name}" if env == "prod" else f"/channel/{env}/{name}"


def _origin_verify_secret(ctx, env: str) -> str:
    """Read the env's origin-verify-secret from SSM (see ``_ssm_param_path``).

    Passed to the CDK stack as the ``origin_verify_secret`` context value so
    the CloudFront origin custom-header is a literal string, not a CFN
    dynamic reference. Background: warlordofmars/channel#5 — CFN does not
    reliably re-resolve {{resolve:ssm:}} for CloudFront origin custom-headers
    on subsequent deploys after an SSM ``put-parameter --overwrite``.

    The SSM parameter is created by the stack itself with a
    ``CHANGE_ME_ON_FIRST_DEPLOY`` placeholder. On a *first* deploy to a new
    env, that placeholder is still in SSM and gets read here — the stack
    then deploys with the same placeholder in the CloudFront origin header,
    which is fine until the operator overwrites the SSM value and re-deploys.
    """
    return (
        ctx.run(
            f"aws ssm get-parameter --name {_ssm_param_path('origin-verify-secret', env)}"
            " --query Parameter.Value --output text",
            hide=True,
            warn=True,
        ).stdout.strip()
        or "CHANGE_ME_ON_FIRST_DEPLOY"
    )


def _hosted_zone_id(ctx, zone_name: str = "warlordofmars.net") -> str:
    """Resolve the Route53 hosted zone ID.

    Checks HOSTED_ZONE_ID env var first; falls back to a Route53 API lookup.
    """
    if zone_id := os.environ.get("HOSTED_ZONE_ID"):
        return zone_id
    return (
        ctx.run(
            f"aws route53 list-hosted-zones-by-name --dns-name {zone_name}"
            " --query 'HostedZones[0].Id' --output text",
            hide=True,
        )
        .stdout.strip()
        .split("/")[-1]
    )


def _cfn_output(ctx, key, env="prod"):
    stack = _stack_name(env)
    return ctx.run(
        f"aws cloudformation describe-stacks --stack-name {stack} --region {REGION}"
        f" --query \"Stacks[0].Outputs[?OutputKey=='{key}'].OutputValue\""
        " --output text",
        hide=True,
    ).stdout.strip()


def _wait_for_http(url: str, label: str, timeout: int = 30) -> bool:
    """Poll url until it responds or timeout (seconds) elapses. Returns True on success."""
    for _ in range(timeout):
        try:
            urllib.request.urlopen(url, timeout=1)
            return True
        except Exception:
            time.sleep(1)
    print(f"  {label} did not start in time")
    return False


def _find_vite_port() -> int | None:
    """Scan ports 5173-5179 to find the Channel Vite dev server.

    Identifies the dev server by probing /auth/login?test_email=probe — only the
    Starter API (via Vite proxy) responds with the bypass HTML.  Other projects
    on the same port range won't have this endpoint.
    """
    for port in range(5173, 5180):
        try:
            url = f"http://localhost:{port}/auth/login?test_email=probe"
            resp = urllib.request.urlopen(url, timeout=2)
            body = resp.read(512).decode("utf-8", errors="ignore")
            if "localStorage.setItem" in body:
                return port
        except Exception:
            pass
    return None


# ── Lint ──────────────────────────────────────────────────────────────────────


@task
def lint_backend(ctx):
    """Lint backend Python with ruff (check + format)"""
    ctx.run("uv run ruff check src tests", pty=True)
    ctx.run("uv run ruff format --check src tests", pty=True)


@task
def lint_frontend(ctx):
    """Lint frontend with ESLint"""
    with ctx.cd(UI):
        ctx.run("npm run lint", pty=True)


@task
def lint_infra(ctx):
    """Lint CDK infra with ruff"""
    ctx.run("uv run ruff check infra", pty=True)


@task
def typecheck(ctx):
    """Type-check backend with mypy"""
    ctx.run("uv run mypy src/channel", pty=True)


@task
def check_copyright(ctx):
    """Check all source files have a copyright header"""
    ctx.run("uv run python scripts/check_copyright.py", pty=True)


@task(
    help={
        "json": "Machine-readable output",
        "fix": "Apply the two unambiguous label flips (stale-block, missing-block)",
        "repo": "owner/name to sweep (default: the current repo)",
        "limit": "Max open issues to fetch (raise it if the sweep warns about truncation)",
    }
)
def check_blockers(ctx, json=False, fix=False, repo=None, limit=None):
    """Sweep the backlog for `Blocked by #N` refs that outlived their blocker.

    Read-only unless ``--fix`` is passed. Deliberately NOT part of ``lint`` or
    ``pre-push``: it needs network + an authenticated ``gh``, and a stale label
    on someone else's issue must never block your push. It is the weekly
    triage step (CLAUDE.md §"Triage cadence"), also run on a cron by
    ``.github/workflows/stale-blockers.yml`` (report-only there — never ``--fix``).

    Exit codes mirror the script: 0 clean, 1 findings, 2 fetch error.
    """
    cmd = "uv run python scripts/check_stale_blockers.py"
    if json:
        cmd += " --json"
    if fix:
        cmd += " --fix"
    if repo:
        # ctx.run goes through a shell — quote the caller-supplied values.
        cmd += f" --repo {shlex.quote(repo)}"
    if limit is not None:
        cmd += f" --limit {shlex.quote(str(limit))}"
    # warn=True so a findings exit (1) reports the backlog state instead of
    # raising invoke's UnexpectedExit traceback over the report.
    result = ctx.run(cmd, pty=True, warn=True)
    raise Exit(code=result.exited)


@task(lint_backend, lint_frontend, lint_infra, typecheck, check_copyright)
def lint(ctx):
    """Lint + typecheck everything (backend + frontend + infra)"""


@task
def fmt(ctx):
    """Auto-format Python source with ruff"""
    ctx.run("uv run ruff format src tests", pty=True)
    ctx.run("uv run ruff check --fix src tests", pty=True)


# ── Audit ─────────────────────────────────────────────────────────────────────


@task
def audit_backend(ctx):
    """Security audit backend dependencies (pip-audit)"""
    ctx.run("uv run pip-audit --skip-editable", pty=True)


@task
def audit_frontend(ctx):
    """Security audit frontend dependencies (npm audit)"""
    with ctx.cd(UI):
        ctx.run("npm audit --audit-level=high", pty=True)


@task(audit_backend, audit_frontend)
def audit(ctx):
    """Audit all dependencies (backend + frontend)"""


# ── Test ──────────────────────────────────────────────────────────────────────


@task
def test_unit(ctx):
    """Run unit tests (no external deps)"""
    ctx.run("uv run pytest tests/unit -v", pty=True)


@task
def test_integration(ctx):
    """Run integration tests (requires DynamoDB Local on port 8000)"""
    env = {
        "DYNAMODB_ENDPOINT": f"http://localhost:{DYNAMO_PORT}",
        "AWS_ACCESS_KEY_ID": "local",
        "AWS_SECRET_ACCESS_KEY": "local",
        "AWS_DEFAULT_REGION": "us-east-1",
        "CHANNEL_JWT_SECRET": "test-secret",
    }
    ctx.run("uv run pytest tests/integration -v", env=env, pty=True)


def _dynamodb_local_running() -> bool:
    """Return True if DynamoDB Local is reachable on DYNAMO_PORT.

    Used by ``test_combined_coverage`` to decide between running the
    real combined gate (matches CI) and a clear "skipped" warning when
    the local stack isn't up. Mirrors the CI invariant: both unit and
    integration tests collectively reach 100% on src/channel.

    DynamoDB Local responds to ``GET /`` with HTTP 400 (it expects a
    DynamoDB API request, not a plain GET) — that 400 is the
    "port is listening with a working HTTP server" signal we care
    about, so an HTTPError counts as available. Connection failures
    (URLError without code, OSError, timeout) count as unavailable.
    """
    try:
        with urllib.request.urlopen(f"http://localhost:{DYNAMO_PORT}", timeout=1) as resp:
            resp.read()
        return True
    except urllib.error.HTTPError:
        # Port is bound and serving HTTP — DynamoDB Local just doesn't
        # like GET /. That's fine, the integration tests use the
        # DynamoDB API which speaks proper DDB JSON.
        return True
    except (urllib.error.URLError, OSError):
        return False


@task
def test_combined_coverage(ctx):
    """Run unit + integration tests as one pytest invocation, gated at 100%.

    Mirrors the CI ``Integration Tests`` job — the combined report is
    what CI enforces, so the local pre-push gate must too. The unit-only
    and frontend-only gates can mask gaps that integration tests fill
    (or vice versa); see issue #32 for the structural rationale.

    Skips with a clear warning when DynamoDB Local isn't reachable on
    port 8000. To run the gate locally, start the stack with
    ``inv dynamo-start`` (or ``inv dev``) before invoking pre-push.
    """
    if not _dynamodb_local_running():
        print(
            "WARNING: DynamoDB Local not running on port "
            f"{DYNAMO_PORT} — skipping combined-coverage gate.\n"
            "         CI will still enforce 100% combined coverage on "
            "push. Run `inv dynamo-start` (or `inv dev`) to enable the "
            "gate locally."
        )
        return
    env = {
        "DYNAMODB_ENDPOINT": f"http://localhost:{DYNAMO_PORT}",
        "AWS_ACCESS_KEY_ID": "local",
        "AWS_SECRET_ACCESS_KEY": "local",
        "AWS_DEFAULT_REGION": "us-east-1",
        "CHANNEL_JWT_SECRET": "test-secret",
        # CHANNEL_TABLE_NAME is deliberately NOT set here: a fixed name is
        # shared state between concurrent runs, which is what #466 removes.
        # tests/integration/conftest.py assigns a per-session table name.
    }
    ctx.run(
        "uv run pytest tests/unit tests/integration "
        "--cov=src/channel --cov-report=term-missing --cov-fail-under=100",
        env=env,
        pty=True,
    )


@task
def test_frontend(ctx):
    """Run frontend vitest tests"""
    ci = bool(os.environ.get("CI"))
    extra = " -- --reporter=verbose" if ci else ""
    with ctx.cd(UI):
        ctx.run(f"npm test{extra}", pty=not ci)


@task(help={"coverage": "Run the v8 coverage gate (100% on main/* + preload/*)"})
def desktop_test(ctx, coverage=False):
    """Run desktop main-process unit tests."""
    cmd = "npm run test:coverage" if coverage else "npm test"
    ctx.run(f"cd {DESKTOP} && {cmd}", pty=True)


@task(
    help={
        "platform": "mac | win | linux | current",
        "api_base": "API base URL — used for both the SPA (VITE_API_BASE) AND the desktop main process (baked in via CHANNEL_API_BASE)",
    }
)
def desktop_build(ctx, platform="current", api_base="https://channel.warlordofmars.net"):
    """Build the Electron desktop app for the named platform.

    Outputs unsigned artifacts in desktop/release/. Signing + auto-update are
    sub-project B (see docs/superpowers/specs/2026-05-30-electron-shell-oauth-design.md).
    """
    # Build SPA with the Electron-specific API base URL
    ctx.run(f"cd {UI} && VITE_API_BASE={api_base} npm run build", pty=True)
    # Bundle main + preload via esbuild. CHANNEL_API_BASE is read by
    # desktop/scripts/build-main.js and baked into the bundle so the
    # packaged main process uses the same URL as the SPA (otherwise the
    # OAuth flow would split — SPA at dev, main process at prod).
    ctx.run(f"cd {DESKTOP} && CHANNEL_API_BASE={api_base} npm run build:main", pty=True)
    # Copy SPA bundle into desktop/dist-renderer/
    ctx.run(f"cd {DESKTOP} && npm run build:renderer", pty=True)
    # Package for the target platform via electron-builder
    flag = "" if platform == "current" else f"--{platform}"
    ctx.run(f"cd {DESKTOP} && npx electron-builder {flag}", pty=True)


@task
def desktop_dev(ctx):
    """Start FastAPI + Vite + Electron pointing at localhost (Ctrl-C tears down all three)."""
    # Reuse the existing inv dev orchestration (DynamoDB Local + FastAPI + Vite)
    # and launch Electron alongside it. The Vite proxy in ui/vite.config.js
    # handles /auth + /api + /oauth + /mcp routes to FastAPI on :8001.
    env = os.environ.copy()
    env["VITE_DEV_SERVER_URL"] = f"http://localhost:{UI_PORT}"
    env["CHANNEL_API_BASE"] = f"http://localhost:{API_PORT}"

    # Rebuild the main+preload bundle so source edits to desktop/main/
    # or desktop/preload/ are reflected at launch (Electron loads the
    # bundled CJS output, not source).
    ctx.run(f"cd {DESKTOP} && npm run build:main", pty=True)

    api_proc = subprocess.Popen(["uv", "run", "inv", "dev"], cwd=ROOT)

    # Wait for Vite to be reachable before launching Electron
    vite_url = env["VITE_DEV_SERVER_URL"]
    for _ in range(60):
        try:
            urllib.request.urlopen(vite_url, timeout=1)
            break
        except Exception:
            time.sleep(1)

    electron_proc = subprocess.Popen(["npm", "run", "dev:electron"], cwd=DESKTOP, env=env)

    try:
        electron_proc.wait()
    finally:
        api_proc.send_signal(signal.SIGINT)
        api_proc.wait()


@task(test_unit, test_integration, test_frontend)
def test(ctx):
    """Run all tests (unit + integration + frontend)"""


@task(
    lint_backend,
    typecheck,
    check_copyright,
    test_unit,
    test_combined_coverage,
    test_frontend,
    desktop_test,
)
def pre_push(ctx):
    """Local CI gate: lint + typecheck + copyright check + unit tests + combined coverage gate + frontend tests + desktop tests (run before every push)"""


@task
def e2e(ctx, env="prod"):
    """Run e2e tests against the deployed stack. Fetches URLs from CloudFormation."""
    api_url = _cfn_output(ctx, "ApiFunctionUrl", env=env)
    ui_url = _cfn_output(ctx, "UiUrl", env=env)
    extra_env = {
        "CHANNEL_API_URL": api_url,
        "CHANNEL_UI_URL": ui_url,
    }
    ctx.run(
        "uv run pytest tests/e2e -v",
        env=extra_env,
        pty=True,
    )


@task
def e2e_local(ctx, tests="tests/e2e", n=1):
    """Run e2e tests against the local dev stack (inv dev must already be running).

    Automatically detects the Vite port — no env vars to set manually.
    Pass --n=N to run the suite N times (useful for flakiness detection).

    test_docs_e2e.py is excluded by default — it requires a deployed VitePress
    build which is not served in the local dev stack.
    """
    api_url = f"http://localhost:{API_PORT}"
    if not _wait_for_http(f"{api_url}/health", "API", timeout=3):
        print(f"ERROR: API not responding at {api_url} — is 'inv dev' running?")
        sys.exit(1)
    vite_port = _find_vite_port()
    if not vite_port:
        print("ERROR: Could not find Channel Vite dev server on ports 5173-5179")
        print("       Make sure 'inv dev' is running and the UI has started.")
        sys.exit(1)
    ui_url = f"http://localhost:{vite_port}"
    print(f"  API: {api_url}")
    print(f"  UI:  {ui_url}")
    extra_env = {
        **os.environ,
        "CHANNEL_API_URL": api_url,
        "CHANNEL_UI_URL": ui_url,
    }
    # Docs tests require a deployed VitePress build — skip unless explicitly targeted
    ignore = " --ignore=tests/e2e/test_docs_e2e.py" if tests == "tests/e2e" else ""
    for i in range(n):
        if n > 1:
            print(f"\n--- run {i + 1}/{n} ---")
        ctx.run(f"uv run pytest {tests}{ignore} -v", env=extra_env, pty=True)


# ── Local dev ─────────────────────────────────────────────────────────────────


@task
def worktree_setup(ctx):
    """Prepare a fresh worktree/checkout: Python deps (incl. infra group) + ui/ and desktop/ node_modules.

    Idempotent, re-runnable dependency prep so a freshly-created worktree can
    pass ``inv pre-push`` without hunting for missing ``aws_cdk`` (mypy /
    synth) or ``vitest`` (frontend / desktop tests) deps. The Python step
    mirrors the install line CI's infra jobs run
    (``uv sync --all-extras --group infra`` — the ``dev`` group installs by
    default; ``--all-extras`` is a no-op today, kept for parity with CI).

    Uses ``npm install`` (not ``npm ci``) in both node projects — matching the
    ``deploy`` / ``desktop_dev`` precedent — so re-running on an already-prepared
    checkout is fast and non-destructive (``npm ci`` wipes ``node_modules`` on
    every run, the wrong shape for a re-runnable prep task).

    Also deliberately omits the ``--ignore-scripts`` that CI's installs and
    ``deploy`` carry (#441). That flag hardens *CI runners* against a
    compromised dependency's lifecycle script; a developer worktree already
    runs this repo's own code, so the threat model doesn't apply, and leaving
    scripts enabled keeps local setup working if a future dependency genuinely
    needs its postinstall for dev tooling. Don't "fix" the inconsistency.
    """
    ctx.run("uv sync --all-extras --group infra", pty=True)
    ctx.run(f"cd {UI} && npm install", pty=True)
    ctx.run(f"cd {DESKTOP} && npm install", pty=True)


@task
def dynamo_start(ctx):
    """Start DynamoDB Local in Docker (detached)"""
    ctx.run(
        f"docker run -d --name {DYNAMO_CONTAINER} -p {DYNAMO_PORT}:{DYNAMO_LOCAL_PORT}"
        " amazon/dynamodb-local:latest",
        warn=True,
        hide=True,
    )
    print(f"DynamoDB Local running on port {DYNAMO_PORT}")


@task
def dynamo_stop(ctx):
    """Stop and remove the DynamoDB Local container"""
    ctx.run(f"docker rm -f {DYNAMO_CONTAINER}", warn=True, hide=True)
    print("DynamoDB Local stopped")


@task
def dev(ctx, seed=False):
    """Start DynamoDB Local + management API + UI dev server (Ctrl-C to stop all).

    Pass --seed to automatically seed demo data once the API is ready.
    """
    jwt_secret = os.environ.get("CHANNEL_JWT_SECRET", "dev-secret")
    # Allow all localhost Vite ports (5173–5179) so CORS doesn't break when
    # 5173 is already occupied by another project and Vite picks the next port.
    cors_origins = ",".join(f"http://localhost:{p}" for p in range(5173, 5180))
    # DDB Local accepts any credentials (including those from
    # ~/.aws/credentials), so we don't override AWS_ACCESS_KEY_ID /
    # AWS_SECRET_ACCESS_KEY. That lets Bedrock-backed endpoints
    # authenticate against real AWS using the developer's profile,
    # while DDB Local still works through the DYNAMODB_ENDPOINT override.
    # If the developer has NO AWS credentials at all, boto3 will raise
    # NoCredentialsError on the first DDB call; in that case set
    # AWS_ACCESS_KEY_ID + AWS_SECRET_ACCESS_KEY to anything before
    # running `inv dev`.
    dev_env = {
        **os.environ,
        "CHANNEL_JWT_SECRET": jwt_secret,
        "CHANNEL_TABLE_NAME": "channel",
        "DYNAMODB_ENDPOINT": f"http://localhost:{DYNAMO_PORT}",
        "AWS_DEFAULT_REGION": "us-east-1",
        "CORS_ORIGINS": cors_origins,
        # Prevents VectorStore instantiation from crashing on every request;
        # semantic search will still fail locally (no real S3 Vectors bucket).
        # No vector store in channel,
        # Enable auth bypass paths for local dev. Two distinct shortcuts gate
        # off this flag, each safe in its own way:
        #   - `?test_email=` on /auth/login → e2e Playwright suites mint a
        #     JWT directly (only fires when the query param is present;
        #     normal browser flows that omit it are unaffected).
        #   - `desktop_callback=...` on /auth/login → only fires when BOTH
        #     this flag AND CHANNEL_DESKTOP_DEV_EMAIL below are set, so the
        #     deployed dev env (which sets only this flag) routes real
        #     desktop sign-in to Google.
        "CHANNEL_BYPASS_GOOGLE_AUTH": "1",
        # Second gate for the desktop OAuth short-circuit: when both this
        # and CHANNEL_BYPASS_GOOGLE_AUTH are set, the Electron loopback
        # flow on /auth/login mints a synthetic JWT for this email instead
        # of bouncing through Google. Local dev only — the deployed dev
        # stack deliberately does NOT set this so real desktop sign-in on
        # the dev environment goes through Google.
        "CHANNEL_DESKTOP_DEV_EMAIL": "dev@channel.local",
        # Phase 7c: mount /api/_debug/* so the Playwright e2e can verify
        # AgentCore writes. Prod stacks do NOT set this — see
        # tests/unit/test_channel_stack.py for the guard.
        "CHANNEL_ENABLE_DEBUG_ENDPOINTS": "1",
        # #207 MCP registry — local-dev sentinel for KMS so the encrypt/
        # decrypt helpers don't try to talk to a real AWS KMS key. The
        # passthrough wrapping is documented in src/channel/mcp/crypto.py
        # and guarded by tests/unit/test_channel_stack.py against ever
        # reaching a deployed env.
        "CHANNEL_MCP_TOKEN_KMS_KEY_ID": "local",
        "CHANNEL_MCP_REDIRECT_URI": "http://localhost:8001/auth/mcp/callback",
        "CHANNEL_SPA_BASE_URL": "http://localhost:5173",
        "CHANNEL_MCP_REGISTRY_ENABLED": "1",
        # Allow http://localhost MCP server URLs in local dev only — the
        # SSRF defender in src/channel/api/mcp.py refuses non-https
        # otherwise. Production sets neither.
        "CHANNEL_MCP_ALLOW_LOCALHOST": "1",
        # Phase 7c: AgentCore Memory writes need an env tag for the
        # ``channel-{env}`` naming convention. Personal dev points at
        # the developer's own AWS account, so default to "jc"; override
        # via CHANNEL_AGENTCORE_MEMORY_NAME if pointing at a shared
        # pre-existing Memory.
        "CHANNEL_ENV": os.environ.get("CHANNEL_ENV", "jc"),
        # Phase 7d: both kill-switches explicit-on for local-dev so
        # behaviour mirrors the prod default and the env vars are
        # discoverable. Set to "0" to disable either feature.
        "CHANNEL_RECALL_ENABLED": "1",
        "CHANNEL_AUTO_TITLE_ENABLED": "1",
    }
    # #182 — pull Exa API key from SSM into the local Lambda env so the
    # web_search tool can call Exa during `inv dev` smoke tests. Path
    # derives from CHANNEL_ENV (default "jc") so dev clones pointing at
    # `/channel/dev/exa-api-key` (or any other env) load the right key.
    # Skip cleanly if the parameter isn't set — the tool only fires when
    # CHANNEL_WEB_SEARCH_ENABLED=1 AND the user asks something that needs
    # it, so missing key = clear runtime error when it's actually needed.
    exa_param = f"/channel/{dev_env['CHANNEL_ENV']}/exa-api-key"
    try:
        import boto3

        ssm = boto3.client("ssm", region_name=REGION)
        resp = ssm.get_parameter(Name=exa_param, WithDecryption=True)
        dev_env["EXA_API_KEY"] = resp["Parameter"]["Value"]
    except Exception as exc:
        print(
            f"  warn: could not read {exa_param} from SSM ({exc}); "
            "web_search will fail until you set EXA_API_KEY manually"
        )
    ui_env = {
        **os.environ,
        "VITE_API_BASE": f"http://localhost:{API_PORT}",
    }

    # Start DynamoDB Local
    subprocess.run(
        ["docker", "rm", "-f", DYNAMO_CONTAINER],
        capture_output=True,
    )
    dynamo_proc = subprocess.Popen(
        [
            "docker",
            "run",
            "--name",
            DYNAMO_CONTAINER,
            "-p",
            f"{DYNAMO_PORT}:{DYNAMO_LOCAL_PORT}",
            "amazon/dynamodb-local:latest",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    # Start management API
    api_proc = subprocess.Popen(
        ["uv", "run", "uvicorn", "channel.api.main:app", f"--port={API_PORT}", "--reload"],
        cwd=ROOT,
        env=dev_env,
    )

    # Start UI dev server
    ui_proc = subprocess.Popen(
        ["npm", "run", "dev"],
        cwd=UI,
        env=ui_env,
    )

    procs = [dynamo_proc, api_proc, ui_proc]

    def _shutdown(sig, frame):
        print("\nShutting down...")
        for p in procs:
            p.terminate()
        subprocess.run(["docker", "rm", "-f", DYNAMO_CONTAINER], capture_output=True)
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    # Detect the actual Vite port (may differ from UI_PORT if that port is taken)
    _wait_for_http(f"http://localhost:{API_PORT}/health", "API", timeout=20)
    actual_ui_port = _find_vite_port() or UI_PORT

    print("\nServices starting:")
    print(f"  DynamoDB Local → http://localhost:{DYNAMO_PORT}")
    print(f"  Management API  → http://localhost:{API_PORT}")
    print(f"  UI dev server   → http://localhost:{actual_ui_port}")
    print()

    if seed:
        print("--seed is not implemented — add your own seed script.")
    print("Press Ctrl-C to stop all services.\n")

    for p in procs:
        p.wait()


# ── CDK ───────────────────────────────────────────────────────────────────────


@task
def export_openapi(ctx, out="docs-site/public/openapi.json"):
    """Export the FastAPI management-API OpenAPI spec to a static file (#421).

    The docs site renders the spec via Scalar from ``openapi.json``; the
    CI ``openapi-spec-check`` job re-runs this task and fails if the
    committed file has drifted from the live schema. Re-run after
    changing any ``@router.*`` signature, summary, or response model.

    ``info.version`` is normalised to ``"dev"`` so the committed spec is
    stable across environments — the installed channel package version
    varies by build (``setuptools_scm`` appends the git sha + date) and
    would otherwise trip the drift check on every commit.
    """
    import json
    from pathlib import Path

    # Import lazily so `inv --help` doesn't need the full app tree on sys.path.
    from channel.api.main import app

    spec = app.openapi()
    spec.setdefault("info", {})["version"] = "dev"
    out_path = Path(out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n")
    print(f"wrote {out_path} ({len(json.dumps(spec))} bytes)")


@task
def synth(ctx, env="prod"):
    """Synthesize CDK template locally (runs Docker asset bundling; needs Docker running). Use --env dev for dev stack."""
    account = _aws_account(ctx)
    zone_id = _hosted_zone_id(ctx)
    origin_verify = _origin_verify_secret(ctx, env)
    stack = _stack_name(env)
    with ctx.cd(INFRA):
        ctx.run(
            f"uv run cdk synth {stack} --no-staging"
            f" -c account={account} -c env={env} -c hosted_zone_id={zone_id}"
            f" -c origin_verify_secret={origin_verify}",
            pty=True,
        )


@task
def diff(ctx, env="prod"):
    """Show CDK diff against the deployed stack. Use --env dev for dev stack."""
    account = _aws_account(ctx)
    zone_id = _hosted_zone_id(ctx)
    origin_verify = _origin_verify_secret(ctx, env)
    stack = _stack_name(env)
    with ctx.cd(INFRA):
        ctx.run(
            f"uv run cdk diff {stack}"
            f" -c account={account} -c env={env} -c hosted_zone_id={zone_id}"
            f" -c origin_verify_secret={origin_verify}",
            pty=True,
        )


@task
def deploy(ctx, env="prod"):
    """Deploy CDK stack to AWS. Use --env dev for dev stack."""
    account = _aws_account(ctx)
    zone_id = _hosted_zone_id(ctx)
    origin_verify = _origin_verify_secret(ctx, env)
    stack = _stack_name(env)
    if env == "prod":
        # In CI, APP_VERSION is set by the release job. Locally, infer from commits.
        app_version = os.environ.get("APP_VERSION", _infer_next_version(ctx))
    else:
        short_sha = ctx.run("git rev-parse --short HEAD", hide=True).stdout.strip()
        app_version = f"{_infer_next_version(ctx)}-{env}.{short_sha}"

    # Build the React UI so assets are included in the S3 deployment.
    # CI does this explicitly before cdk deploy; local deploys must do the same.
    #
    # VITE_RELEASE_CHANNEL drives the marketing Download page's release URLs
    # per ADR-0010 — prod → ``latest`` (the GitHub /releases/latest/download/
    # redirect), every other env → ``dev`` (the explicit-tag form pointing at
    # the force-updated ``dev`` pre-release). Personal envs (e.g. ``jc``)
    # use the ``dev`` channel because that's the only pre-release with
    # actual assets attached today; the prod ``latest`` release does not
    # exist until v0.1 ships.
    release_channel = "latest" if env == "prod" else "dev"
    build_env = {**os.environ, "VITE_RELEASE_CHANNEL": release_channel}
    with ctx.cd(UI):
        # --ignore-scripts matches the workflow installs (#441). Without it
        # the deploy path would re-run the very dependency lifecycle scripts
        # `npm ci --ignore-scripts` just skipped in the CI job above. No
        # dependency in ui/ needs one — the only install-script package in
        # that tree is the optional, macOS-only `fsevents`, which ships a
        # prebuilt binding.
        ctx.run("npm install --ignore-scripts --silent", hide=True)
        ctx.run("npm run build", pty=True, env=build_env)

    with ctx.cd(INFRA):
        ctx.run(
            f"uv run cdk deploy {stack} --require-approval never"
            f" -c account={account} -c env={env} -c hosted_zone_id={zone_id}"
            f" -c origin_verify_secret={origin_verify}",
            env={"APP_VERSION": app_version},
            pty=True,
        )


@task
def outputs(ctx, env="prod"):
    """Print CloudFormation stack outputs. Use --env dev for dev stack."""
    stack = _stack_name(env)
    ctx.run(
        f"aws cloudformation describe-stacks --stack-name {stack}"
        f" --region {REGION}"
        " --query 'Stacks[0].Outputs' --output table --no-cli-pager",
        pty=True,
    )


# ── Lambda logs ───────────────────────────────────────────────────────────────


def _lambda_name(ctx, logical_id: str, env: str = "prod") -> str:
    """Look up the physical Lambda function name from the CloudFormation stack."""
    stack = _stack_name(env)
    return ctx.run(
        f"aws cloudformation describe-stack-resources --stack-name {stack}"
        f" --logical-resource-id {logical_id} --region {REGION}"
        " --query 'StackResources[0].PhysicalResourceId' --output text",
        hide=True,
    ).stdout.strip()


@task
def logs_api(ctx, env="prod"):
    """Tail management API Lambda CloudWatch logs (Ctrl-C to stop)."""
    fn_name = _lambda_name(ctx, "ApiFunction", env=env)
    ctx.run(f"aws logs tail /aws/lambda/{fn_name} --follow --region {REGION}", pty=True)


# ── Release ───────────────────────────────────────────────────────────────────


@task
def version(ctx):
    """Print the next semantic version inferred from conventional commits."""
    print(_infer_next_version(ctx))


@task
def back_merge(ctx):
    """Open a PR to merge main back into development after a prod release (auto-merges)."""
    # Check if main has commits not in development — nothing to do if branches are identical.
    ahead = ctx.run(
        "git fetch origin main development --quiet"
        " && git rev-list --count origin/development..origin/main",
        hide=True,
        warn=True,
    ).stdout.strip()
    if ahead == "0":
        print("main and development are already in sync — nothing to back-merge")
        return
    main_sha = ctx.run("git rev-parse origin/main", hide=True, warn=True).stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", main_sha):
        raise Exit(f"Could not resolve origin/main to a commit (got {main_sha!r})", code=1)

    # Check if a PR already exists. Same-repository PRs only: `--head main`
    # matches by branch NAME, so in this public repo a fork's `main` → our
    # `development` PR would match too, and arming auto-merge on it with
    # the job's write-scoped token would merge outside code.
    lookup = ctx.run(
        "gh pr list --base development --head main --state open"
        " --json number,isCrossRepository"
        " --jq '[.[] | select(.isCrossRepository == false)][0].number // empty'",
        hide=True,
        warn=True,
    )
    if not lookup.ok:
        raise Exit(f"Could not list open back-merge PRs: {lookup.stderr.strip()}", code=1)
    existing = lookup.stdout.strip()
    # Every failure below raises Exit(1). This task used to print and
    # return 0, and the CI step after it reads "no back-merge PR open" as
    # "already in sync", so a back-merge that never happened went green
    # (v0.1.0 and v0.1.1: GITHUB_TOKEN was refused with "GitHub Actions is
    # not permitted to create or approve pull requests").
    if existing:
        print(f"Back-merge PR #{existing} already open")
        _merge_back_merge_pr(ctx, existing, main_sha)
        return

    result = ctx.run(
        "gh pr create"
        " --base development"
        " --head main"
        " --title 'chore: merge main back to development'"
        " --body 'Back-merge after prod release. Merge using **merge commit** (not squash).'",
        warn=True,
    )
    if not result.ok:
        raise Exit(
            f"gh pr create failed: {result.stderr.strip()}\n"
            "main has commits development lacks, so the back-merge PR is required. If the "
            "error says GitHub Actions may not create pull requests, enable 'Allow GitHub "
            "Actions to create and approve pull requests' (Settings → Actions → General), "
            "or open it by hand: gh pr create --base development --head main",
            code=1,
        )
    pr_url = result.stdout.strip().splitlines()[-1]
    print(f"PR created: {pr_url}")
    _merge_back_merge_pr(ctx, pr_url, main_sha)


# GitHub `mergeStateStatus` values in which the required checks are already
# satisfied, so the PR can merge right now. GitHub refuses to ENABLE
# auto-merge on such a PR ("Pull request is in unstable status"), and that
# is the normal case here: the head is the release commit, whose required
# checks already passed in the release run, while that run's non-required
# jobs are still going (UNSTABLE). This broke the v0.1.2 back-merge.
_BACK_MERGE_NOW_STATES = frozenset({"CLEAN", "UNSTABLE", "HAS_HOOKS"})
# GitHub computes mergeability asynchronously; a fresh PR reads UNKNOWN.
_BACK_MERGE_STATE_POLLS = 12
_BACK_MERGE_STATE_POLL_SECONDS = 5


def _merge_back_merge_pr(ctx, pr, main_sha):
    """Merge the back-merge PR now if it can merge, else arm auto-merge; fail otherwise.

    The PR is merged with a write-scoped token, so it is first checked to be
    exactly the back-merge: this repository's own `main` (never a fork),
    into `development`, at the `origin/main` commit this task resolved.
    `--match-head-commit` pins that commit, so the head cannot change
    between the check and the merge.
    """
    state = "UNKNOWN"
    for attempt in range(_BACK_MERGE_STATE_POLLS):
        view = ctx.run(
            f"gh pr view '{pr}' --json"
            " mergeStateStatus,isCrossRepository,headRefName,baseRefName,headRefOid",
            hide=True,
            warn=True,
        )
        if not view.ok:
            raise Exit(f"Could not read back-merge PR {pr}: {view.stderr.strip()}", code=1)
        info = json.loads(view.stdout)
        identity = (
            info.get("isCrossRepository"),
            info.get("headRefName"),
            info.get("baseRefName"),
            info.get("headRefOid"),
        )
        if identity != (False, "main", "development", main_sha):
            raise Exit(
                f"Refusing to merge PR {pr}: it is not this repository's main → development "
                f"at {main_sha} (isCrossRepository, head, base, head commit = {identity})",
                code=1,
            )
        state = info.get("mergeStateStatus") or "UNKNOWN"
        if state != "UNKNOWN":
            break
        if attempt < _BACK_MERGE_STATE_POLLS - 1:
            time.sleep(_BACK_MERGE_STATE_POLL_SECONDS)

    pin = f"--match-head-commit {main_sha}"
    if state in _BACK_MERGE_NOW_STATES:
        command, action = f"gh pr merge '{pr}' --merge {pin}", "merge"
    elif state == "BLOCKED":
        # Required checks still pending: let GitHub merge when they pass.
        command, action = f"gh pr merge '{pr}' --auto --merge {pin}", "enable auto-merge on"
    else:
        # BEHIND / DIRTY / still UNKNOWN. The head is `main`, so the PR cannot
        # be brought up to date from here without pushing to `main`.
        raise Exit(
            f"Back-merge PR {pr} cannot merge automatically (mergeStateStatus={state}). "
            "BEHIND means development moved after the release branch was cut; DIRTY means "
            "conflicts. Resolve it by hand.",
            code=1,
        )

    result = ctx.run(command, warn=True)
    if not result.ok:
        raise Exit(f"Could not {action} back-merge PR {pr}: {result.stderr.strip()}", code=1)
    print(f"Back-merge PR {pr}: {action} succeeded (mergeStateStatus was {state})")


# ── Hooks ─────────────────────────────────────────────────────────────────────


@task
def install_hooks(ctx):
    """Install git hooks from hooks/ into .git/hooks/ (run once after cloning)"""
    hooks_src = ROOT / "hooks"
    hooks_dst = ROOT / ".git" / "hooks"
    for hook in hooks_src.iterdir():
        dst = hooks_dst / hook.name
        dst.unlink(missing_ok=True)
        dst.symlink_to(hook.resolve())
        dst.chmod(0o755)
        print(f"  Installed {hook.name} → .git/hooks/{hook.name}")
    print("Git hooks installed.")


# ── Clean ─────────────────────────────────────────────────────────────────────


@task
def clean(ctx):
    """Remove build artifacts (cdk.out, ui/dist, __pycache__, .pytest_cache, .mypy_cache)"""
    ctx.run(
        "find . -path ./.venv -prune -o -type d -name __pycache__ -print -exec rm -rf {} + 2>/dev/null; true"
    )
    ctx.run("rm -rf infra/cdk.out ui/dist .pytest_cache .mypy_cache .ruff_cache")
    print("Clean.")
