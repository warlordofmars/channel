# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## v0.4.0 — 2027-01-02

The partner-ask answer check now writes counts and orders itself, and
fails closed on any claim that something is missing. A statement the
model writes may only say what the cells it cites hold. On the
24-question local test set, the scored set on this code passed with one
declared exception, with no wrong answer in 120 scored runs.

### Added

- **Code writes every count.** A count, or a claim that there are
  none, is a count statement, `{"count": {"read": "rN"}}`.
  - Code writes its sentence from the read's own filters: "225 days
    have kwh more than 20.", 'No orders lack status "delivered".'
  - A text statement may no longer give a count, in digits or in
    words.
  - It also tolerates a missing project and empty text or facts, and
    doesn't repeat a filter another one implies (#698, #704).
- **Code writes every order.** The highest, lowest, latest or earliest
  is an order statement, `{"order": {"read": "rN", "name": "<column>"}}`.
  - Code writes it from a sorted read's first row: "Tue 2026-12-22 has
    the highest kwh, 31.7." The read's filters lead, and a known tie is
    said.
  - Rows given out of order, or of another kind, a wrong weekday, or a
    value that is no real number, date or time are refused.
  - The contract's §7 (b) marks it exact, not partial, only with no
    filter and a second row that differs (#711, #712).

### Changed

- **Partner ask contract v2.**
  - An exact count isn't partial (§7 (a)).
  - `!=` is the exact opposite of `=`, so it matches a row with nothing
    in the column (§4.2). A zero under it is written with "lack".
  - Every message's `v` stays 1 (#705, #706).
- **Only an order statement puts rows in an order.** An order or bound
  word in text ("next", "coldest", "the most", "peaked at", "up to") is
  refused, whatever it cites. The prompt asks for the row's other cells
  in a text line, and an unlimited read (#713, #714).
- **After a refused claim of none, the last try may send only
  code-written statements.**
  - A true "holds no price" was once refused, and the retry dropped the
    "no" to claim a price column that doesn't exist.
  - The claim counts even where the capped reasons or a shape refusal
    hid it (#709, #710).

### Fixed

- **A claim that something is missing fails closed.**
  - "The data doesn't record any findings", citing only the
    appointment, was accepted and wrong.
  - Now any negation in a statement the model writes is a claim of none
    and is refused: not, "n't" in any spelling, never, without,
    missing, unknown, only, just, except, pending, "non" and "un"
    words, and the like.
  - The one exemption is a cited value quoted whole (#707, #708).
- **False refusals from the test rounds.**
  - Abbreviations in values, a name's case, hyphened numbers, the
    `!=` guidance and long lists (#702).
  - Pairing values from several rows with the row that names them
    (#700).

## v0.3.1 — 2027-01-01

Closes a gap in the partner-ask answer check. It accepted claims about
rows an answer doesn't cite, which can be false of rows the model never
read:

- ranges, peaks and bounds;
- "the rest" and "the only";
- descriptions of the rows as a whole.

It also makes a refused answer's second try more likely to land. On the
24-question test set, no round has given a wrong answer.

### Changed

- **A cutoff the question sets may be said back in one fixed wording.**
  - The wording is "225 days have kwh more than 20.", citing only the
    total of a read filtered by that limit alone.
  - Any other repeat of the number is refused with a new reason,
    `cutoff_form`. Its reason gives the wording: the comparison in
    words, never a symbol, and nothing after the limit, not even a unit.
  - Free wording was tried twice, and let false claims through each
    time (#686, #687, #690, #691, #692).
- **A refused answer's retry names the statements that passed**, by
  position only. It says the model may send just those, unchanged, if
  they answer the question on their own. Code never drops a statement
  itself (#689, #690).
- **The prompt asks for only what the question asks, and never a
  worked-out number.** That rules out added counts and remarks, and
  differences, sums, conversions or counts of the rows listed. Both
  sank right answers in the test rounds (#689, #690, #691, #692).

### Fixed

- **The answer check refuses claims about rows a statement doesn't
  cite** (#693, #695). It leans toward refusing:
  - A bound is the highest or lowest value said another way, so it
    needs a cited cell from the first row of a read sorted that way, as
    order words do. Bound words include "peaked at", "up to", "as low
    as", "3 or more", "leads", and any superlative ending in "est".
  - A range needs such a read each way. That covers a range word, and
    two numbers, dates or times joined across rows, units included
    ("from 3 to 6.5", "3 kWh to 6.5 kWh").
  - "The rest", "the only", remaining, other and the like need a
    filtered total of 0, as "all" does.
  - Numbers, dates or times from several rows of one column need each
    row named by another cited cell of its own (`rows_unnamed`, a new
    reason).
  - What rows mostly, usually or on average are, trends, patterns,
    rates and rough amounts are refused outright
    (`summary_unsupported`, a new reason).

  An outside review and two automated security reviews tested the
  rules. The gaps word rules can't reach are recorded in the check's
  docstring: generic plurals, comparison bounds, and a wrong link
  between two correct facts. Code-written counts are the planned fix
  for them (#694).

### Meta

- The v0.3.0 release was merged back into `development` (#688).

## v0.3.0 — 2027-01-01

Makes the partner-ask answer check refuse far fewer right answers, and
adds a manual test runner that measures answers against the pass mark.
On a 24-question test set against a partner app's local copy, right
answers went from 14 to 18 or 19 a round, with no wrong answer in any
round.

### Added

- **A manual test runner for partner-ask answers, with the pass mark.**
  `scripts/partner_ask_eval.py` asks a question set through Channel's
  real ask app, in-process. It runs against either the stand-in partner
  or a partner app's local copy, and grades each run right, partial,
  wrong or a miss. The pass mark:
  - no wrong run;
  - every partial answer says so;
  - at least 19 of 24 questions fully right in 4 of their 5 runs.

  It is started by hand, never in CI. Its reports stay outside the
  repository, readable by their owner only (#663, #678).
- **Refused answers, kept for diagnosis.** On a local run, the report
  keeps each answer the check refused, whole, with its reason codes, so
  a miss can be read from what the model actually wrote. They are never
  printed, and the stand-in keeps none (#683, #684).

### Changed

- **The answer check accepts more right answers** (#679, #680, #681,
  #682):
  - A written date ("Wednesday, 30 December") is checked whole against
    the listed ISO dates.
  - A weekday beside a date must be the day that date falls on, a new
    reason, `weekday_mismatch`, which makes 26.
  - The degree sign is allowed, and °F and °C are units. A shape refusal
    names an odd character by its code point, never the character itself.
  - A cited read's column names count as listed names, where the read's
    answer bears them out, so a unit like "kWh" passes.
  - ETA, ID, OK, UTC and GMT are not names. UTC and GMT need a listed
    time at offset zero.
  - An answering "No," is not a count.

  A filter value or threshold is still never listed, by design.
- **Refusals do more to help the second try.** The retry text asks the
  model to make any read a reason asks for, and says that filter values
  are not a source. An order-word refusal now says the word may simply
  be left out when the answer needs no order (#680, #682, #684).
- **A rows read asks for at least 25 rows**, so a small limit doesn't
  leave out rows the answer needs (#680).

### Fixed

- **A reply cut off at the model's output cap counts as a refused try**
  (`answer_too_long`). With no try left, the question ends
  `not_supported`, not `unavailable` (#680).
- **One retry after a mid-stream Bedrock server error**
  (`serviceUnavailableException`, `internalServerException` or
  `modelStreamErrorException`). It runs only while at least 20 seconds
  of the question's deadline remain, and is logged as `model_retries`
  (#680).
- **The end log line says why a question got no answer:** each refused
  try's codes (`refused`) and what stopped it (`stop`). Both are
  Channel's own codes, never any text from the question or the data
  (#680).

### Meta

- The v0.2.0 CHANGELOG section is headed with the version the pipeline
  actually released (#676, #677).

## v0.2.0 — 2026-12-31

Adds the partner-ask path. A partner app's signed-in user can ask one
question about the partner's own data. Channel answers with short
statements, and each one links to the row it came from. It ships
switched off: nothing changes until an environment's partner setting is
saved. This release also stops the access log from recording callers'
IP addresses.

### Added

- **The partner-ask contract and its trust model.** ADR-0012 sets the
  trust class of everything on the ask path. The partner's data and
  wording are untrusted data, never instructions. The public v1
  contract, `docs/contracts/partner-ask-v1.md`, fixes:
  - the pass;
  - the swap;
  - the two read tools;
  - the event stream;
  - the error codes (#654, #657).
- **A strict verifier for the partner's one-question pass, plus
  private partner settings.** The pass is a short-lived ES256 token
  bound to one question. Each environment keeps its partner settings in
  one SecureString, cached for 60 seconds. A missing or malformed
  setting means the path is off (#658).
- **`POST /api/ask`, on its own function.** The route checks the
  request and the pass, then trades the pass at the partner for a read
  credential. It reads through the partner's read address and streams
  `step` events, then one `answer` or `error`, then `done`. The function
  runs under its own role, which can read only two parameters, invoke
  the ask models and write its logs, so a fault on this path can't
  reach Channel's data. An alarm fires if the partner refuses Channel's
  shared secret (#661, #665).
- **A plain-code answer check.** Before the user sees anything, every
  statement must rest on facts from this question's own reads, with
  values copied exactly. Twenty-five refusal reasons cover numbers,
  counts, dates, names, quotes, projects and wording. The rules lean
  toward refusing. The check's known gaps are listed in its docstring
  and tracked in #669 (#656, #671).
- **The ask agent.** It runs on Claude Sonnet 4.6 by default; any of
  three allowed models can be set in `CHANNEL_ASK_MODEL`. Its three
  tools are the partner's map, the partner's rows, and
  `submit_answer`. A question gets:
  - at most 12 reads (96 KB in all);
  - two tries at the answer check;
  - 16 model turns.

  Two refusals end with "not supported". Each question logs one line
  with counts only: its outcome, reads, tries and tokens (#662, #672).

### Fixed

- **The access log no longer records callers' IP addresses.** Uvicorn's
  access line logged the client address of every request. It is now
  turned off in `run.sh`, and the logger is disabled in
  `logging_config.py`. The earlier `propagate=False` setting had never
  stopped it (#666, #667).

### Meta

- **A stand-in partner for tests.** It runs on made-up data and serves
  the full contract: passes, swap, map and rows, plus switches to
  force each error. The ask path is tested end to end against it, with
  no real partner (#668).
- **Release Drafter's config moved to v8** (#659, #664), and the
  GitHub Actions group was bumped (#649).

## v0.1.3 — 2026-12-28

Stops the firewall log from keeping sign-in credentials, and finishes
the automatic back-merge.

### Fixed

- **The firewall log no longer records credentials.** The WAF logging
  configuration redacted nothing. Every `/api/*` request was logged with
  its full bearer access token, and every `/auth/*` request with its
  `channel_refresh` session cookie, for the log group's 30-day
  retention. The `authorization` and `cookie` headers are now redacted,
  and a stack test holds that in place. Logs written before this
  release age out normally (#641, #644).
- **The back-merge PR merges itself.** v0.1.2's back-merge job opened
  its pull request but could not merge it. GitHub refuses to enable
  auto-merge on a pull request that can already merge, and the
  back-merge always can: its head is the release commit, whose required
  checks have already passed. `inv back-merge` now waits for GitHub's
  merge state, merges directly when the required checks are satisfied,
  queues auto-merge only while they are pending, and otherwise fails
  with a clear reason. Before merging it confirms the pull request is
  this repository's `main` → `development` at the `origin/main` commit
  it resolved, and pins that commit for the merge (#643, #645).

## v0.1.2 — 2026-12-27

Finishes the release pipeline, so a merge to `main` now runs from tag
to back-merge with no hand-fixes. The app and the infrastructure are
unchanged.

### Fixed

- **Releases are published, not left as drafts.** Release Drafter
  keeps one rolling draft named after the next version, and the Release
  job's "already released?" check matched it. So v0.1.1 was skipped,
  stayed a draft, and was never marked latest. The job now skips only
  when a *published* release exists. If it finds Release Drafter's
  draft, it promotes it in place with the curated CHANGELOG notes and
  marks it latest (#635, #636).
- **The back-merge happens or fails loudly.** GitHub Actions was not
  allowed to open pull requests here, and `inv back-merge` swallowed
  the refusal. The next step then reported "already in sync", so the
  v0.1.0 and v0.1.1 back-merges went green without happening. The task
  now exits non-zero when it cannot open the PR or enable auto-merge.
  Actions may now open pull requests in this repository (#637, #638).

### Meta

- **The back-merge only ever picks up this repository's own `main`.**
  The back-merge lookup matched the head branch by name, so in this
  public repository a fork's `main` → `development` pull request would
  have been taken for the back-merge and armed for auto-merge. Both
  the task and the CI conflict check now ignore pull requests from
  forks (#637, #638).

## v0.1.1 — 2026-12-27

Ships the desktop installers that v0.1.0 was meant to carry. Nothing in
the app or the infrastructure changes.

### Fixed

- **Production releases now publish the desktop installers.** On
  `main`, the `Publish desktop (macOS)` job died in its first real step
  without printing anything. The stack-name line,
  `STACK="ChannelStack$([[ "$CDK_ENV" == "dev" ]] && echo "-dev")"`,
  exits 1 when the test is false, and the step runs under `bash -e`.
  The `development` path never hit it, so the bug surfaced only on the
  first `main` run. v0.1.0 went out with no dmg, exe, AppImage, deb or
  rpm, and the marketing Download links, which point at the latest
  release, returned 404. The line is now an explicit `if`/`else`. This
  release also brings up the prod auto-update feed under
  `/updates/latest/` (#630, #631).

## v0.1.0 — 2026-12-27

First production release, served at `channel.warlordofmars.net`. It covers
everything since Channel was forked from the `agentcore-starter` template.
PR and issue numbers refer to this repository; work inherited from the
template is described without numbers, because the template's numbering
does not match this repo's.

### Added

- The Channel web app and marketing site: OKLCH design tokens and the route
  shell, a ten-page marketing site, the chat app shell with Google sign-in,
  the Conversation view, Projects, Artifacts and Customize (#4, #7, #8, #18,
  #21, #24), plus a Docs link into the VitePress docs site (#287).
- Persistent chats in DynamoDB with a CRUD API (#48), archive (#161, #164),
  copy-to-clipboard (#159), composer dictation through the Web Speech API
  (#160), per-message thumbs feedback (#170), an effort tier that sets the
  Bedrock `max_tokens` budget (#165), and assistant Markdown rendering,
  including Mermaid diagrams as SVG (#67, #409).
- A desktop app for macOS, Windows and Linux. It is an Electron wrapper
  around the same SPA that signs in through the system browser and a
  loopback redirect (#23). macOS builds are signed, notarized and kept
  current by an electron-updater feed served from CloudFront `/updates/*`
  (#43, #44, #45, #52, #86). Every build from `development` publishes to the
  `dev` pre-release (#30).
- File attachments: a private S3 bucket with presign and finalize endpoints,
  files forwarded to the model as multipart content blocks, a drop zone and
  paste-to-attach in the composer, and an e2e suite (#187, #189, #193, #194,
  #195, #203, #204, #386).
- A unified asset model (`ASSET#` rows plus the `AssetOwnerIndex` GSI) with a
  REST surface, inline asset cards in the transcript, a real Artifacts browse
  view with its panel, and inline image, CSV table, Markdown document and
  code previews (#339, #340, #348, #349, #364, #366, #381, #408).
- A `web_fetch` tool for reading a given URL directly (#255).
- MCP registry additions: static-token (PAT) servers (#382), a per-server
  tool budget to curb per-turn token burn (#396), GitHub as a featured
  first-party server with one-click Enable (#403, #412), and awareness of
  Channel's own development system, read live through the GitHub tools
  (#415).
- Long-chat context: proactive compression with native token counts (#226),
  then a token-budgeted history window with a rolling head summary of the
  turns that scroll out of it (#463).
- Agent-callable `remember` / `recall` memory tools (#398), plus user control
  over stored memory: full export (#523), forget by record, chat, date or
  everything (#546), correcting a stale note (#594), and a "What Channel
  remembers" section in Customize (#525).
- Sessions that survive the access token's 1-hour TTL:
  - logout with a `jti` denylist (#166, #298);
  - server-side, hard-rotated refresh tokens with reuse detection (#443,
    #456, #464);
  - silent refresh in the SPA, serialised across tabs with a Web Lock (#488,
    #572);
  - desktop refresh tokens kept in the OS keychain (#500);
  - per-family rate limiting on `/auth/refresh` (#491);
  - a sessions API and a signed-in-devices view with per-device and
    all-device sign-out (#460, #591).
- An admin area, gated by role, with user list and detail views and a
  CloudWatch metrics dashboard (#330, #331, #338, #342, #343, #346), plus an
  admin-only audit-log query endpoint that records every read of the log
  (#610).
- Observability: request and Bedrock SLIs, live CloudWatch alarms and a
  dashboard (#462), separate counters for tool-driven and hook-driven memory
  activity (#426), and a release gate that requires a confirmed subscriber
  on the prod alarm topic (#585).
- A responsive mobile layout (#427) and an installable PWA (#440).
- Fail-closed startup: the API refuses to start while any SSM secret still
  holds its `CHANGE_ME_ON_FIRST_DEPLOY` placeholder (inherited from the
  template).
- Memory read model + `GET /api/memory/records` (#475, epic #129). The
  first honest answer to "what does Channel remember about me": the new
  endpoint enumerates the caller's AgentCore Memory grouped by chat,
  labels every record's provenance (`conversation` / `remembered` /
  `meta`, derived from the `[remember]` / `[meta]` text prefixes and
  applied only to ASSISTANT turns so a user message can't masquerade),
  and — critically — flags which records are actually reaching the model
  via `used_in_recall`, alongside a `recall_window` block read straight
  from `recall.py`'s cap constants. Showing stored records alone implies
  Channel uses far more than it does; showing only the recalled slice
  implies it has forgotten far more than it has (#227). The #245 rolling
  head summaries ride along read-only, because they are injected into
  their chat's system prompt every single turn. Enumeration lives in a
  new shared `agents/memory_records.py` so the later forget / edit /
  export surfaces inherit one definition of a record; `_debug` is
  untouched. **Security:** the actor-id derivation was not injective
  when this landed (#474 — `jc+work@x.com` and `jc_work@x.com` derived
  the same `actorId`), so scoping by actor alone could expose a
  colliding user's memory; every session is therefore additionally
  verified against its chat row's owner using the raw JWT sub, and
  anything unverified is dropped and counted in
  `withheld_record_count`. #474 itself is fixed below, but the gate
  stays: a read boundary must not depend on a derivation's properties,
  and the count is now a standing canary that should read 0. Record
  text is returned in full and is **data**: render it as plain text,
  never as Markdown (#465).
- Image generation via the `generate_image` tool (#279, epic #321).
  Channel can now draw: a single narrow `generate_image(prompt,
  aspect_ratio)` Strands tool calls Stability AI Stable Image Core
  (`stability.stable-image-core-v1:1`) through Bedrock `InvokeModel`,
  and the generated PNG persists as an `origin=generated` / `kind=image`
  asset through the #321 pipeline — surfaced via the `asset_created` SSE
  frame + inline card, never as base64 over the wire. Content
  moderation is Bedrock's built-in Stability RAI filter (a blocked
  prompt surfaces over SSE as a `tool_error` with
  `error_type="content_filtered"`); there is no cost gating (billing
  deferred), only the `CHANNEL_IMAGE_GEN_ENABLED` kill-switch and the
  `ImageGenInvocations` / `ImageGenFailures` EMF counters. The API
  Lambda's IAM role gains `bedrock:InvokeModel` on the Stability
  image-generation foundation model; `CHANNEL_IMAGE_GEN_MODEL` can flip
  to Stable Image Ultra or SD3.5 Large with no code change (all three
  share one request/response contract).
- Asset producers + `asset_created` SSE (#326, epic #321). Chats now
  persist their assets: verified uploads project into `origin=upload`
  ASSET rows at message-send (same S3 object, no byte copy), code-exec
  output images persist to S3 under `assets/chat/{chat_id}/{asset_id}`
  as `origin=tool_output`, and — behind the
  `CHANNEL_ASSET_EXTRACTION_ENABLED` kill-switch — fenced code blocks
  of 15+ lines (mermaid excluded) in the settled assistant text become
  `kind=code` assets with `source.fence_index` for a deterministic
  fence → card swap. New `asset_created` / `asset_updated` SSE frames
  carry the inline-card descriptor, emitted only after the row
  persists; message text is never mutated, and asset content never
  reaches AgentCore Memory (pinned by a regression test).
- MCP-server registry + per-chat selection. Users can register external
  Model Context Protocol servers from `/app/customize`; each chat
  inherits the globally-enabled set or opts into an explicit list via a
  new composer popover. Channel owns OAuth 2.1 + DCR + refresh while
  Strands' `MCPClient` consumes a pre-authenticated transport thunk —
  MCP tools flow through the existing `BeforeToolCallEvent` /
  `AfterToolCallEvent` chassis hooks identically to native tools.
  Tokens are KMS-encrypted at the application layer (dedicated CMK with
  annual rotation; passthrough sentinel for local dev) and refreshed
  lazily on every turn. A defensive SSRF guard validates the
  user-supplied URL (reject userinfo, require https except an explicit
  localhost carve-out, resolve hostname and block any
  loopback/link-local/private/reserved address). (#207, #184 spike,
  epic #128 part D)
- Code execution via Lambda sandbox: `code_exec` tool registered on the
  chassis behind `CHANNEL_CODE_EXEC_ENABLED` (default on in deployed envs;
  kill switch only). A separate `CodeExecLambda` CDK construct runs user
  Python in a subprocess on a least-privilege IAM role (no DDB / S3 /
  Bedrock / Secrets / SSM — pure compute), with SnapStart on Python 3.13,
  reserved-concurrency 5 (since moved into a zero-egress VPC; see
  Changed), 270s subprocess cap, 20 KB stdout / 5 KB
  stderr length caps, `/tmp` wiped at entry, and post-exec `/tmp/*.png|jpg`
  harvest (≤3 × 1 MB base64-encoded) with symlink-escape rejection.
  Sci-stack pre-installed (numpy, pandas, matplotlib, requests, httpx,
  python-dateutil — scipy excluded from v1 because the full stack
  exceeded Lambda's 250 MB unzipped limit; follow-up will move scipy
  to a Lambda layer). The chassis SSE protocol grew an optional
  `kind="code-output"` + structured `payload` field on `tool_finished`
  events, and the SPA's `ToolResultBlock` gained the matching code-output
  branch (collapsible stdout pane >5 lines, `<details>`-wrapped stderr,
  inline images, meta line with exit/duration/truncation/timeout flags).
  Closes epic #128 part C (#183).
- Web search via Exa: `web_search` tool registered on the chassis behind
  `CHANNEL_WEB_SEARCH_ENABLED` (default on in all envs; kill switch only,
  not progressive rollout). The model writes replies with inline markdown
  links (`[claim](url)`) as the citation channel — no SSE protocol change,
  no new SPA renderer. Rate limit deferred for v1; the chassis chain-cap
  (8 tools/chain) is the de-facto budget. (#182, epic #128)
- Tool-use chassis: Strands `tools=[...]` wiring on `build_agent()`,
  three new hook handlers (`ModelVisibilityAddendumHook` for the
  in-prompt addendum, `ToolCallGuardHook` for chain-cap / wall-clock /
  mid-chain cancel enforcement, `ToolCallTelemetryHook` for EMF +
  AgentCore Memory META-fact writes), four new SSE event types
  (`sse_tool_started` / `sse_tool_progress` / `sse_tool_finished` /
  `sse_tool_error`), a collapsible step list in the Conversation view
  (default collapsed, expandable, distinct chain-cap affordance), the
  `ToolResultBlock` seed component, and the `current_time` smoke-test
  tool behind `CHANNEL_CLOCK_TOOL_ENABLED` (default on in jc/dev, off
  in prod per strategy spec policy P2). EMF counters
  `ToolCallSuccesses` / `ToolCallFailures` land alongside (#181, epic
  #128).
- Server-side user preferences. `/app/customize` now persists across
  devices via a new `PK=USER#{u}, SK=PREFS` DDB row exposed at
  `GET / PUT /api/me/prefs`. The `useChannelPrefs` hook hydrates from
  the server once on first mount when a mgmt JWT is present, and
  debounce-writes each change back (200ms per-key, last value wins).
  localStorage stays the canonical source of truth so the UI never
  blocks on network. Part of #113.
- Send on Enter toggle in `/app/customize` is now live. When on
  (default), Enter sends and Shift+Enter inserts a newline. When off,
  Enter inserts a newline and Cmd/Ctrl+Enter sends — matches Slack /
  GitHub / Discord convention. Part of #113.
- Follow-up suggestion chips. When the Suggest follow-ups pref is on
  (default), each assistant reply is followed by a chip row carrying
  2-3 generated prompts; clicking a chip drops its text into the
  composer for editing (no auto-send). Backend emits a new
  `follow_ups_suggested` SSE event powered by a Haiku one-shot
  Strands Agent that runs after the auto-title block, behind the
  `CHANNEL_FOLLOWUPS_ENABLED` (default on) and `CHANNEL_FOLLOWUPS_MODEL`
  (default `claude-haiku-4-5`) env knobs. Generation failures log +
  emit a `FollowupGenFailures` CloudWatch counter and are swallowed —
  no visible regression to the chat reply. Part of #113.
- Conversation view now shows a header strip with the chat title and
  a menu trigger. Clicking the title opens the same Pin / Rename /
  Change project / Remove from project / Delete menu that the
  sidebar row's `⋮` button does. A placeholder share icon sits on
  the right for future wiring.
- Chat rename + delete from the sidebar. Hovering a chat in the
  Recents list reveals a `⋮` menu button; clicking it opens a popover
  with Rename (wired), Delete (wired, permanent), and three disabled
  placeholders (Pin, Change project, Remove from project). Delete
  wipes the chat from both DynamoDB AND AgentCore Memory so the
  agent stops recalling the deleted conversation in future chats.
  Introduces a reusable `Modal.jsx` primitive and a `--danger` CSS
  token (no destructive colour existed yet).
- Phase 7d — agent now recalls relevant context from the user's
  PRIOR chats via Bedrock AgentCore Memory, and auto-titles new
  chats in 3-6 words after the first reply. Recall fires per turn
  with a 5-turn cache; injection is a Markdown addendum on the
  system prompt. Auto-title uses a Haiku one-shot Strands Agent
  emitted inline as a new `title_suggested` SSE event. Both
  features fail-soft and ship behind `CHANNEL_RECALL_ENABLED` and
  `CHANNEL_AUTO_TITLE_ENABLED` kill-switches. NOTE: AgentCore's
  `SemanticMemoryStrategy` is asynchronous — newly-written events
  take minutes to appear as queryable recall records.
- Phase 7c — agent now persists every chat turn to Bedrock AgentCore
  Memory via a Strands `AfterInvocationEvent` hook. Writes are
  fire-and-forget (never block the SSE response), failures swallowed
  with EMF + structured-log surfacing, and recall stays disabled —
  that's Phase 7d. Dev environments gain a debug endpoint
  (`GET /api/_debug/memory/events`) for inspecting writes, gated by
  `CHANNEL_ENABLE_DEBUG_ENDPOINTS=1` with a CDK assertion test that
  blocks the flag from leaking to prod.
- Real Bedrock streaming via Strands Agents — replaces the canned reply
  that 7a shipped. Three models served: Sonnet 4.6, Haiku 4.5, Opus 4.6.
- `GET /api/models` — server-side allowlist drives the ModelPicker.
- `POST /api/chats/{id}/regenerate` — drop the last assistant turn and
  re-stream from the same user message. New "Regenerate" button on the
  last assistant turn.
- `scripts/reset_dev_table.py` — drop+recreate the local DDB table with
  the current schema (incl. `ChatByIdIndex` GSI). DDB Local is in-memory
  and `inv dev --seed` doesn't create the table yet; this is the
  stopgap. Run with `uv run python scripts/reset_dev_table.py`.

### Changed

- **Security:** the code-exec sandbox Lambda now runs in a dedicated
  `PRIVATE_ISOLATED` VPC (no IGW, no NAT, no endpoints) with a zero-egress
  security group. This closes the prompt injection → code execution →
  exfiltration path (#312, threat model in #249).
- **Security:** the admin role has its own default-deny allowlist,
  `admin-allowed-emails`, separate from the sign-in allowlist. Before this,
  everyone who could sign in was an admin (#609).
- Recall is relevance-gated rather than recency-only. An off-topic turn
  injects nothing, a topical one gets a smaller and better block, and
  recalled fragments are labelled with their source chat (#577, #550).
- `DEFAULT_SYSTEM_PROMPT` now covers identity, continuity, how to frame
  recalled context, calibration and tool-use discipline (#192, #448).
- New users default to Sonnet 4.6 instead of Opus 4.6 (#395).
- The per-server MCP tool budget ranks read-only tools first, and the
  deployed budget is widened to 35 so write tools survive the cap (#560,
  #564).
- The agent layer moved to Strands. `src/channel/agents/inline_agent.py`
  and `src/channel/agents/bedrock.py` were removed as superseded.
- Desktop app default window size is now **1280 × 900** (landscape)
  instead of 880 × 800 (nearly square). The previous default looked
  cramped next to the sidebar; the new size gives the conversation
  column real breathing room and matches the visual convention of
  Claude Desktop / Linear / Notion. Min size is unchanged at
  720 × 600 — users can still shrink for split-screen work.
- The active chat row in the sidebar Recents list now has a subtle
  selection highlight (matches Claude Desktop's selected-row
  treatment). Reuses the existing `--sel` and `.recent.active` CSS
  rule that had been styled but not wired — the active chat was
  visually indistinguishable from inactive rows before.
- macOS app icon regenerated as a full-bleed brand mark (orange
  squircle with two white pause bars). The previous icon rendered
  the brand mark inside a separate white squircle, producing a
  "rounded square in a rounded square" look that stood out next to
  other apps in Finder. The new icon matches the macOS app-icon
  convention used by Calendar, Books, App Store, etc.
- Phase 8a — memory recall now uses synchronous `ListSessions` +
  `ListEvents` instead of `RetrieveMemoryRecords`. AgentCore's
  `SemanticMemoryStrategy` had a multi-hour ingestion lag in real
  use, leaving recall empty long after events were written. The
  new path retrieves raw prior-chat events directly (cap: 5
  sessions × 2 events each) and works immediately. New Memory
  resources are no longer created with a strategy.
- Lambda timeout raised from 30s to 5 min for streaming chats.
- Bedrock IAM extended to allowlist Opus 4.6 and to grant invocation on
  the US cross-region inference profiles (required for on-demand
  throughput on Sonnet/Haiku/Opus).
- Assistant turn header renders the friendly model label (e.g. "Claude
  Sonnet 4.6") instead of the raw Bedrock ARN — fixes a 7a regression.
- ModelPicker now sources valid model IDs from `GET /api/models` with
  the static MODELS array as fallback when the API is unavailable.

### Fixed

- The prod release path, repaired before it ever ran (#625):
  - the next version is resolved before the desktop matrix builds;
  - the macOS publish waits for the GitHub release to exist;
  - `inv deploy --env prod` reads the origin secret from the prod SSM path,
    which has no env segment;
  - version inference walks the full history while no `v*` tag exists.
  Related: inference only considers `v*` tags (#323), and the release job is
  idempotent and uses this curated CHANGELOG as its notes (#141).
- **Security:** prompt-injection hardening at every seam where untrusted
  text meets a prompt:
  - the auto-titler labels chats instead of replying to them (#372);
  - forged Markdown headings, recall group headers, fence delimiters and
    turn bullets are defused (#524, #532, #547, #555);
  - the follow-ups prompt is framed and capped (#549);
  - defused forgeries are counted (#586).
  The trust model is ADR-0011 (#539).
- **Security:** in the desktop app, off-origin links open in the system
  browser, and the preload bridge never attaches to a foreign origin
  (#484).
- **Security:** the Google-auth bypass is enabled only by exactly `"1"`
  (#450), and the desktop dev bypass no longer silently signs in deployed-dev
  users as the placeholder account (#217). Inherited from the template: the
  bypass is never set on deployed prod, and `ALLOWED_EMAILS` is enforced on
  the OAuth callback.
- **Security:** dependency advisories cleared across Python, `ui/` and
  `desktop/` (#306, #515, #567, #579, #624).
- CSP violation reports now actually arrive. A dangling `report-to`
  suppressed `report-uri` in Chromium, so nothing was delivered. Three
  measured violation classes are now allowlisted. The policy stays
  Report-Only until the inline-script class is resolved (#611).
- Long chats no longer lose recent context. History loads newest-first,
  and chats past 200 messages page backwards instead of showing only the
  oldest 200 (#254, #271).
- Chat failures are visible and recoverable:
  - stream failures arrive as an SSE error frame with an inline chip
    (#310);
  - 4xx and 404 refusals restore the composer input (#314, #455);
  - Bedrock throttles fail fast, and idle keepalives cover the whole stream
    (#401, #420);
  - sending is blocked while an attachment has failed (#379).
- Recall injects into the system prompt, not into the user's message
  (#96, #97).
- Sign-in edge cases:
  - OAuth state persists in DynamoDB, so concurrent Lambdas can complete a
    login (inherited);
  - the route gate renews an expired token before bouncing to login (#522);
  - session end soft-redirects instead of reloading the page (#529).
- Preferences:
  - cross-device sync reads are strongly consistent (#163);
  - failed preference writes are surfaced instead of swallowed (#573,
    #581);
  - the "Suggest follow-ups" pref is honoured by both the SPA and the
    server (#473).
- Tool reliability:
  - `web_search` is async and uses the correct crawl timeout unit (#225,
    #322), and now calls Exa's REST API directly so its error tokens fire
    (#540);
  - large MCP tool results are bounded before they reach Bedrock (#404);
  - empty-text memory events are skipped (#402);
  - the live tool list outranks stale capability claims in the prompt
    (#563).
- Mobile layout:
  - the app is sized from the window rather than the layout viewport;
  - the composer sits flush in the thumb zone above the home indicator;
  - secondary views no longer overflow sideways;
  - popovers stay inside the viewport.
  (#471, #489, #502, #507, #508, #510, #517, #519, #580, #584)
- Infra:
  - the origin-verify secret is baked in at synth time instead of through a
    CloudFormation dynamic reference that went stale (#6);
  - two WAF managed rules that blocked OAuth callbacks are in count mode
    (#82, #83);
  - `/docs/` serves its index (#272);
  - the desktop `app://` origin is allowed on attachment CORS (#385);
  - the Lambda asset fingerprint is stable across worktrees (#317, #336).
- Desktop updates install on quit-and-relaunch (#223, #242). The Download
  page links the right release channel per environment (#80, #142, #191,
  #218).
- **Security:** the AgentCore `actorId` derivation is now injective, so
  two distinct users can no longer share a memory partition (#474). The
  old mapping replaced every disallowed character with `_`, which
  collapsed everyday address shapes onto one id — `jc+work@x.com` and
  `jc_work@x.com` both became `jc_work_x_com`, as did `a.b@x.com` and
  `a@b.x.com`. Since one AgentCore Memory resource serves an entire
  environment and `actorId` is its only partition, a collision meant
  one person's chat content could surface in another's system prompt
  via the recall hook. `derive_actor_id` now appends a 128-bit SHA-256
  suffix to a (still readable) label prefix, and every call site —
  memory hook, recall hook, memory tools, chat-delete session wipe,
  debug endpoints — derives through that one function. Memories written
  under the old ids are deliberately orphaned rather than dual-read: a
  fallback read of the lossy partition would be the very disclosure
  being fixed. See CLAUDE.md §AgentCore Memory for the full migration
  reasoning.
- Auto-titler now salvages partial output when the Haiku titler trips
  `MaxTokensReachedException`. Previously the whole title was
  discarded and the chat stayed on "New chat" in the sidebar. The
  salvage path strips colon-prefixed preamble (e.g. "Here's a title:
  ...") and caps the result at 6 words. Closes #90.
- `useChatStream` no longer aborts the in-flight stream during React
  StrictMode dev double-effect cleanup. The `useEffect(() => () =>
  abort(), [chatId])` pattern fired during the initial mount's cleanup
  and killed the first POST before the body could be sent. Replaced
  with a ref-based prev-chatId check that only aborts on a real
  chatId change.
- SPA was POSTing the full picker object as `model` (e.g.
  `{"id":"claude-sonnet-4-6","name":"Claude Sonnet 4.6", ...}`) but
  the backend's `SendMessageRequest.model` is a short id string.
  `ChatHome.handleSend` and `Conversation.followUp` now extract
  `model.id` before forwarding.
- `inv dev` no longer overrides `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`
  to fake values. The override was a convenience for DDB Local (which
  accepts any non-empty credentials), but it also masked the developer's
  real AWS credentials from Bedrock. Now ambient credentials flow
  through; DDB Local still works.
- `GET /api/memory/records` and `GET /api/memory/export` no longer 500 for
  a signed-in user who has never had a chat turn (#527). An AgentCore
  actor partition is created lazily by the first memory *write*, so those
  users have none, and every read against them raised
  `ResourceNotFoundException`. Both endpoints now answer with an empty
  result — no partition means no records — via a shared
  `memory_records._agentcore_read` seam so `/records` and `/export` can't
  drift apart on it. Only that one AgentCore error code is absorbed; any
  other failure (throttling, access denied, a service fault) still
  surfaces as a 5xx, since an export claiming "you have no memories"
  during an AgentCore outage would be a data-integrity claim the endpoint
  has no basis to make.
- Swapped Opus 4.7 for Opus 4.6 across the model allowlist, IAM grants,
  and SPA defaults. Opus 4.7 requires contacting AWS Sales for account
  enablement, which is not a realistic prerequisite for a dev iteration
  loop. Opus 4.6 is the latest model available via the standard model-
  access self-serve UI in the Bedrock console.

### Meta

- The agent-driven development system, inherited from the template:
  - orchestrator, issue-worker, design-review, code-reviewer and
    backlog-manager agents, plus project skills and ADRs;
  - W1–W7 push discipline;
  - the mechanical scope check for `agent-safe` PRs.
  Added since the fork:
  - a `file-issue` skill (#399) and real Copilot review requests with an
    auto-merge stuck detector (#416);
  - a stale-blocker sweep (#461, #578);
  - `inv worktree-setup` (#369), per-run DynamoDB Local tables (#493) and
    collision-proof worker scratch space (#589).
- CI and supply chain:
  - the 100% combined-coverage gate runs in `inv pre-push` (#140);
  - workflow installs are lockfile-driven with `--ignore-scripts` (#492);
  - a check catches action pins whose SHA disagrees with their version
    comment (#590, #608);
  - a Slack alert fires when the main → development back-merge conflicts
    (#139);
  - the PITR backup-restore test fails legibly, and its unrunnable schedule
    is disabled until prod has history (#458);
  - CI moved to Node 24 and macOS 15 runners, Dependabot is unblocked, and
    SonarCloud is deliberately disabled (#624).
- `.mcp.json` is git-ignored, so a local MCP client config, which can carry
  server URLs and tokens, cannot be committed (#627).
- ADR-0009 unified context budget (#180), ADR-0010 desktop release pipeline
  and macOS signing (#89), ADR-0011 trust classes at prompt-assembly seams
  (#539). The README now describes Channel the product rather than the
  template (#407).
- Removed a stale `(FastAPI + Mangum)` comment from the CDK stack docstring;
  the project has been on AWSLWA since before 7a.
- Cleared the last pockets of `agentcore-starter` template residue from
  the developer-facing surfaces the earlier sweeps missed (#453,
  following #262/#263/#264). `ui/README.md` carried a local-API command
  that could not run — `STARTER_JWT_SECRET=dev-secret uv run uvicorn
  starter.api.main:app` names an env var renamed in #259 *and* a Python
  module that has been `channel.api.main` since the fork — so anyone
  following the README hit an import error; the corrected command is
  now verified to boot and serve `/health`. The same file's project
  tree, feature list, script table and CloudFront path list were all
  describing a SPA that no longer exists, and have been rewritten
  against the live source. Five `.claude/skills/` and eight
  `.claude/agents/` files were repointed the same way: `STARTER_*`
  env-var names became their real `CHANNEL_*` counterparts (checked
  against the definition site, not mechanically prefixed — the drift in
  #259 was not a uniform rename, e.g. `STARTER_JWT_ISSUER` is really
  `CHANNEL_ISSUER`), and dead `src/starter/**` paths were repointed at
  modules that exist. Two agent checks were not merely misnamed but
  contradicted current architecture — `code-reviewer`'s "session
  namespace (inline agent)" check and `security-auditor`'s matching
  section both demanded the pre-Strands `f"{user_id}:{session_id}"`
  Bedrock sessionId prefix, which the chat-index ownership check
  replaced — so both now describe `_load_owned_chat` and its 404-not-403
  rule. Deliberately left alone: `onboarding.md` (its job is onboarding
  the *template*, so its `agentcore-starter` references are correct),
  the `Starter*` CloudFormation logical IDs in
  `infra/stacks/channel_stack.py` (renaming forces a table / CloudFront
  policy / dashboard replace), the still-live `starter_mgmt_token`
  localStorage key (#295), and the frozen `docs/adr/`, `docs/retros/`
  and `docs/superpowers/` trees.
- Brought the automated review instructions back in line with the UI
  conventions they are supposed to enforce (#449). PR #447 removed
  `lucide-react`, but `.claude/agents/code-reviewer.md` still issued a
  `FAIL` against any icon not sourced from that deleted package and
  carried a whole "shadcn/ui primitives" check telling authors to add
  primitives to a `ui/src/components/ui/` directory that has never
  existed — since `code-reviewer` runs as a merge gate on every PR,
  the next UI change would have been blocked on impossible
  instructions. Check 5 now states the real rule (icons come from the
  hand-rolled `ui/src/components/Icon.jsx` stroke set; emoji-as-UI
  stays a `FAIL`; a new icon-package import is also a `FAIL`), and
  check 6 is rewritten from "use shadcn" to the actual convention —
  hand-rolled primitives, no component library, raw HTML with semantic
  class names is correct — while still flagging a re-rolled modal over
  `Modal.jsx` and any new Tailwind/component-library dependency. The
  same correction lands in `.github/copilot-instructions.md`, the
  vestigial `ui/components.json` (shadcn CLI config pointing at a
  Tailwind config and `src/index.css` that don't exist) is deleted, and
  the `react-component` skill drops its now-false "the dependency still
  lingers in `ui/package.json`" parenthetical. Reviewing the rewrite
  surfaced a second, quieter defect in the same file: `gh pr diff` takes
  a PR number and nothing else, so every check written as
  `gh pr diff <PR> -- '*.jsx'` was exiting with `accepts at most 1
  arg(s)` and piping empty stdout into its grep — checks 4, 5 and 7 had
  been silently passing everything. All of them now scope with `grep`,
  anchored so that a convention merely *discussed* in Markdown or
  CHANGELOG prose can't be mistaken for a violation of it, and
  §Invocation states both rules once: `gh pr diff` can't be
  path-scoped, and a grep hit is a candidate rather than a finding
  until the reviewer has confirmed which file it came from.
- Swept `CLAUDE.md` for the stale `STARTER_*` environment-variable
  prefix left behind by the #259 hard-cut rename: all 17 occurrences
  across 13 distinct variables (the debug-endpoint gate, audit
  retention, the image-generation trio, asset extraction, the
  AgentCore Memory name override, the recall / memory-tools /
  auto-title kill-switch family, the titler model override, the
  Google-auth bypass, and the e2e UI URL) now read `CHANNEL_*`, each
  name verified against the live readers in `src/`, `infra/`, and
  `tasks.py` rather than mechanically re-prefixed. This is the
  env-var half of #264 only — the `starter_mgmt_token` localStorage
  key is deliberately left untouched because it is still the key the
  SPA actually writes; that rename rides with #295, and a second
  documentation pass follows it. The same pass also corrects the
  Electron OAuth section, whose closing paragraph still promised a
  desktop-specific dev bypass as future work — it has since shipped, so
  the text now documents the real behaviour: `inv desktop-dev` sets both
  `CHANNEL_BYPASS_GOOGLE_AUTH` and `CHANNEL_DESKTOP_DEV_EMAIL`, and
  `/auth/login` mints a synthetic JWT straight back to the loopback
  callback when both are present, while deployed dev (which sets only the
  former) still goes through Google (#264, part of #258).
- Renamed every production environment variable from the legacy
  `STARTER_*` prefix (a leftover from the `agentcore-starter` fork) to
  `CHANNEL_*` across the CDK Lambda env block
  (`infra/stacks/channel_stack.py`), every `src/channel/` reader,
  `tasks.py`, the CI integration/smoke-test env, and the test suite —
  a single atomic hard-cut (CDK writes the env block and the readers
  ship in the same Lambda zip, so there is no window where old code
  reads a new name or vice versa). Pure mechanical rename, zero
  behaviour change; the SSM parameter *paths* held as `*_PARAM` values
  are untouched (#259, part of #258). Documentation of the new names in
  the READMEs and `CLAUDE.md` follows in #263 and #264.
- Public docs-site operations pages now cite the correct module paths:
  the stale `src/starter/*` references in
  `docs-site/operations/security.md` and
  `docs-site/operations/endpoints.md` (a leftover from the
  starter → channel rename) were corrected to `src/channel/*`, and the
  stale `infra/stacks/starter_stack.py` references in the same two
  files were corrected to `infra/stacks/channel_stack.py`, so readers
  following the docs to inspect the source no longer land on 404s
  (#262, part of #258).
- In-repo docs and module docstrings swept of residual `starter`
  naming. `CONTRIBUTING.md` was actively wrong — its local-dev snippet
  told contributors to export `STARTER_BYPASS_GOOGLE_AUTH=1`, a
  variable #259 removed, so the `?test_email=` bypass silently failed
  for anyone following the guide; it now sets
  `CHANNEL_BYPASS_GOOGLE_AUTH=1` and runs `channel.api.main:app`.
  `infra/README.md` now documents the live `CHANNEL_TABLE_NAME` /
  `CHANNEL_ISSUER` / `CHANNEL_JWT_SECRET_PARAM` names and the real
  `stacks/channel_stack.py` / `cp -r src/channel` bundling step;
  `src/channel/README.md`'s module index was renamed off `src/starter/`
  and refreshed to match the package as it stands; and the
  `starter.auth.*` docstring cross-references plus the
  "Starter management API" OpenAPI description were corrected.
  Each replacement was verified against live code rather than
  mechanically re-prefixed, since the variable set drifted during
  #259 (#263, part of #258). Deliberately left alone: the
  `starter_mgmt_token` localStorage key (still the real key — that
  rename is open as #295), the `Starter*` CDK construct logical IDs in
  `infra/stacks/channel_stack.py` (renaming them would force a
  replace of the DynamoDB table, CloudFront policy, and dashboard),
  and frozen historical records under `docs/adr/`, `docs/retros/`,
  `docs/superpowers/`, and past CHANGELOG sections.
- Web search design doc: `docs/superpowers/specs/2026-06-07-182-web-search-design.md`.
- `strands-agents-tools` was pinned for the native Exa wrapper, then dropped
  once web search moved to Exa's REST API (#540, #557).
- Memory invariant lifted into the `_payload_from_messages` docstring +
  hardened via a recursive structural walker in tests: tool payloads
  (`toolUse` / `toolResult` blocks) never persist to AgentCore Memory
  (#181, epic decision 7).
- Strategy spec for epic #128 sequencing:
  `docs/superpowers/specs/2026-06-06-epic-128-tool-use-sequencing.md`.
- Chassis design doc:
  `docs/superpowers/specs/2026-06-06-tool-use-chassis-design.md`.
- MCP-server registry spike:
  `docs/superpowers/specs/2026-06-06-mcp-server-registry-spike.md`
  (resolved `Strands MCPClient vs fastmcp.Client` — `transport_callable`
  is the seam; Channel owns OAuth + DCR + refresh, Strands gets a
  pre-authenticated transport thunk).
