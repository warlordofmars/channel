# Channel

An AI agent chat backend on AWS.
Built with FastAPI (Python), DynamoDB, AWS CDK, and a React management UI.

## Stack

- FastAPI (Python) — management REST API
- React (Vite) — management UI SPA
- DynamoDB — persistent storage (single table design)
- AWS Lambda + Function URL — hosting
- AWS CDK (Python) — IaC
- IAM roles — Lambda <-> DynamoDB auth
- Google OAuth — identity provider for management UI login
- uv — dependency management (pyproject.toml + uv.lock)

## Structure

```text
channel/
├── src/
│   └── channel/
│       ├── storage.py         # DynamoDB read/write logic
│       ├── models.py          # Data models
│       ├── logging_config.py  # Structured JSON logging setup
│       ├── metrics.py         # CloudWatch EMF metrics helpers
│       ├── rate_limit.py      # In-process fixed-window rate limiter (#294)
│       ├── auth/
│       │   ├── tokens.py      # Management JWT issuance + validation
│       │   ├── google.py      # Google OAuth integration
│       │   └── mgmt_auth.py   # Management API authentication
│       ├── partner_ask/       # Partner app ask path (#653, ADR-0012, docs/contracts/partner-ask-v1.md)
│       │   ├── app.py         # POST /api/ask: its own ASGI app + AskFunction Lambda; CORS, §8 order, backstop (#661)
│       │   ├── request.py     # The request body's rules (§6) → question_invalid
│       │   ├── swap.py        # Pass 1 → pass 2 at the partner, server to server (§3)
│       │   ├── read_client.py # The partner's read-only MCP address: tools/list + ≤12 reads, one at a time (§4)
│       │   ├── stream.py      # The event stream (§7): step* → answer|error → done, keep-alive, 100 s deadline
│       │   ├── answer_check.py # Plain-code check of a submit_answer call against this question's reads (#656)
│       │   ├── agent.py       # build_ask_agent (3 tools, no hooks/memory) + seam-built prompt + ask_answerer (#662)
│       │   ├── tools.py       # map / rows / submit_answer in Channel's wording; fenced read results; 2 tries (#662)
│       │   ├── recorder.py    # Read recorder (r1.., steps, 12 reads, 96 KB) + the §7 answer event built from reads (#662)
│       │   ├── errors.py      # Pre-stream refusals and stream error codes (§8)
│       │   ├── settings.py    # The partner's private settings from one SSM entry; fails closed to "off"
│       │   └── pass_check.py  # Strict ES256 verifier for the partner's one-question pass + key-set cache
│       ├── agents/
│       │   ├── __init__.py
│       │   ├── chat_agent.py   # Strands Agent factory + build_titler_agent (7c/7d)
│       │   ├── memory.py       # AgentCoreMemoryHook + get_or_create_memory (Phase 7c)
│       │   ├── memory_ranking.py # Shared candidate pool + lexical ranker (#274)
│       │   ├── recall.py       # AgentCoreRecallHook + cache (7d → 8a → #274)
│       │   └── strands_sse.py  # Strands event → SSE byte translator
│       └── api/
│           ├── main.py        # FastAPI app + routes
│           ├── _auth.py       # Shared mgmt-JWT dependency for /api/* routes
│           ├── _debug.py      # /api/_debug/* — dev-only, gated by CHANNEL_ENABLE_DEBUG_ENDPOINTS
│           ├── admin.py       # Admin REST — user list/detail (#235) + CloudWatch metrics (#236); every route require_admin-gated
│           ├── assets.py      # Asset REST surface — per-chat list/get/content/delete + browse
│           ├── attachments.py # Attachments API (#175) — presigned S3 upload + finalize
│           ├── audit.py       # GET /api/audit/events — admin-only windowed audit-log query (#601)
│           ├── chats.py       # Chat CRUD + SSE streaming + regenerate
│           ├── mcp.py         # MCP-server registry REST (list/register/rename/delete/reauth) + per-chat override + /auth/mcp/callback
│           ├── memory.py      # Memory panel REST — list/export records, forget, PATCH-correct a [remember] note
│           ├── models.py      # GET /api/models — server allowlist
│           ├── prefs.py       # User preferences API — GET/PUT /api/me/prefs (single PREFS row)
│           ├── sessions.py    # Sessions API — GET/DELETE /api/me/sessions[/{device_id}] over refresh rows
│           └── csp.py         # CSP violation reporting endpoint
├── ui/
│   ├── index.html             # Vite entry HTML
│   ├── src/
│   │   ├── App.jsx            # Marketing + app route shell
│   │   ├── main.jsx           # React DOM entry; imports styles/channel.css
│   │   ├── api.js             # API client (fetch wrappers)
│   │   ├── analytics.js       # GA4 trackPageView + trackEvent helpers
│   │   ├── styles/
│   │   │   ├── channel.css    # Design tokens (OKLCH themes, radii, shadows, fonts)
│   │   │   ├── site.css       # Marketing site layout (nav, footer, hero, tiers)
│   │   │   └── app.css        # Chat-app layout (sidebar, composer, popovers, greet)
│   │   ├── lib/
│   │   │   ├── auth.js        # session storage: load/save/clearSession, readToken, TOKEN_KEY
│   │   │   └── utils.js       # cn (class-name join via clsx)
│   │   ├── hooks/
│   │   │   ├── useAssetContent.js   # Auth-fetched asset payload → blob object-URL or text; shared render hook
│   │   │   ├── useChannelPrefs.js   # theme/accent/density/shape/font/model/effort + siteTheme
│   │   │   ├── useChatList.js       # Sidebar Recents + optimistic create/rename/archive
│   │   │   ├── useChatStream.js     # SSE chat stream: history load, send, abort, status/error
│   │   │   └── ChatsContext.jsx     # ChatsProvider + useChats() — single useChatList instance app-wide
│   │   ├── components/
│   │   │   ├── AuthGate.jsx       # Gates /app/*: renews an expired JWT once, else → /app/login
│   │   │   ├── ChannelMark.jsx    # Brand mark SVG (rounded square + two bars)
│   │   │   ├── ErrorBoundary.jsx  # Token-styled error fallback
│   │   │   ├── Icon.jsx           # 24×24 stroke icon set
│   │   │   └── Modal.jsx          # Shared modal primitive (Esc + backdrop dismissal)
│   │   ├── marketing/             # Marketing site routes (Phase 6b)
│   │   │   ├── Nav.jsx, Footer.jsx, SiteLayout.jsx, ThemeToggle.jsx, ImageSlot.jsx
│   │   │   └── pages/             # Home, Product, Models, Pricing, Download, About, Blog, Careers, Privacy, NotFound
│   │   └── app/                   # Chat app routes (Phase 6c onward)
│   │       ├── data.js                                       # MODELS, EFFORTS, QUICK_ACTIONS, PROJECTS, ARTIFACTS, PROJECT_DOCS
│   │       ├── Login.jsx, GoogleG.jsx                        # Centered Google sign-in
│   │       ├── Shell.jsx, Sidebar.jsx, AccountPopover.jsx    # Layout chrome
│   │       ├── Composer.jsx, ModelPicker.jsx, AttachMenu.jsx # Composer + its popovers
│   │       ├── ChatHome.jsx                                  # Empty-state greeting
│   │       ├── ChatRowMenu.jsx                               # Per-row sidebar popover (rename/delete/placeholders)
│   │       ├── Conversation.jsx                              # Streamed-turns view + inline artifact card
│   │       ├── DeleteChatModal.jsx                           # Delete confirm dialog
│   │       ├── RenameChatModal.jsx                           # Rename chat dialog
│   │       ├── renderMarkdown.jsx                            # Tiny markdown helper (paragraphs/bold/OL/cursor)
│   │       └── views/                                        # /app/projects, /app/projects/:id, /app/artifacts, /app/customize, /app/sessions
│   │           ├── Projects.jsx                              # Grid of project cards + 'New project' tile
│   │           ├── ProjectDetail.jsx                         # Project header + Composer + docs + chats list
│   │           ├── Artifacts.jsx                             # List of artifact rows + bookmarkable panel
│   │           ├── ArtifactPanel.jsx                         # Slide-in viewer with 5 renderers (Code/Chart/Data/Interactive/Document)
│   │           ├── Customize.jsx                             # 5 visual prefs (theme/accent/density/model/effort) + 3 behavior toggles
│   │           ├── Sessions.jsx                              # /app/sessions — signed-in devices + per-device / all-device revoke (#296)
│   │           └── artifactHelpers.js                        # colorFor / inkFor / artIcon utilities
│   └── package.json
├── desktop/
│   ├── package.json
│   ├── main/                  # main-process modules
│   ├── preload/               # sandboxed contextBridge
│   ├── electron-builder.yml
│   └── test/
├── docs-site/                 # VitePress documentation site
│   ├── .vitepress/
│   │   ├── config.mjs         # base: "/docs/", nav, sidebar
│   │   └── theme/
│   │       ├── index.js       # Custom Layout (nav-bar-content-after slot)
│   │       └── style.css      # Dark navy navbar, brand colours
│   └── getting-started/       # Introduction and quick-start
├── infra/
│   ├── app.py                 # CDK app entry point
│   └── stacks/
│       └── channel_stack.py   # Lambda + DynamoDB + CloudFront + IAM
├── tests/
│   ├── unit/                  # Pure logic, no AWS deps
│   ├── integration/           # Tests against DynamoDB Local
│   └── e2e/                   # Playwright tests against deployed env
│       ├── __init__.py
│       └── conftest.py        # Shared fixtures (e.g. live_admin_token)
├── scripts/
│   └── check_copyright.py     # Copyright header linter
├── .github/
│   └── workflows/
│       ├── ci.yml             # CI on PRs + deploy on push to dev/main
│       ├── deploy-dev.yml     # Manual dev deploy (workflow_dispatch)
│       └── security.yml       # Scheduled security scans
├── tasks.py                   # Invoke task definitions (lint, test, deploy)
├── pyproject.toml
└── README.md
```

## Auth

Google OAuth is the identity provider for management UI login
(`/auth/login`). On successful Google sign-in, the API mints a
management **access** JWT (`typ=mgmt`, `role=admin|user`, **1-hour
TTL**, revocable via the `DENY#{jti}` denylist — #240) signed with
HS256 using a secret resolved from SSM
(`/channel/{env}/jwt-secret`). All `/api/*` endpoints
require a valid Bearer mgmt JWT. The session is stored client-side in
`localStorage` under the `channel_mgmt_token` key. The value is normally
a JSON `{access_token, expires_at}` envelope, but is a **bare JWT**
between a web login and the first SPA save — the login-completion page
writes the token directly rather than restating the envelope's shape in
a Python string template. Readers accept both and derive the deadline
from the `exp` claim for the bare form. See §"Silent refresh (SPA)".

`decode_mgmt_jwt` (`src/channel/auth/tokens.py`) is the single
validation point: it enforces the signature, `iss`, `exp`, and
`typ=mgmt`, then rejects any `jti` on the `DENY#{jti}` denylist via one
strongly-consistent point read. `require_mgmt_user`
(`src/channel/api/_auth.py`) just maps the resulting `JWTError` to HTTP
401 — revocation lives in the decode path (#291) so a future consumer
cannot forget it. A token minted before #240 carries no `jti` and skips
the read; a denylist *read failure* propagates as a 500 rather than
degrading to "not revoked".

**Two token types, different lifetimes.** The 1h access JWT is the
bearer credential on every `/api/*` request. The long-lived credential
is the opaque refresh token (`REFRESH#{sha256(token)}` rows, #290),
which is server-side, hard-rotated on every use, and revocable.
`MGMT_JWT_TTL_SECONDS` was 8h originally, 30 days under #240 (a stop-gap
while no refresh flow existed), and is 1h again as of #291.

**`/auth/callback` mints the session's first refresh token (#292)** —
bound to a server-side opaque `device_id` generated per sign-in (epic
#241 Q2; never client-supplied). The web flow sets the `channel_refresh`
cookie on the login-completion page; the desktop loopback redirect
carries `{token, refresh_token}` in its query string. Minting is
**fail-soft**: a storage failure logs loudly and degrades the session to
access-token-only rather than turning a DynamoDB blip into a total login
outage. The `?test_email=` and desktop-dev bypass shortcuts on
`/auth/login` deliberately mint **no** refresh token — they run on every
deployed non-prod stack, and the decision was to keep a bypass
credential's blast radius at 1 hour rather than extend it to a 30-day
family. Bypass logins therefore re-auth hourly.

**Invariant — every login-completing response must SET or CLEAR the
refresh cookie, never leave it untouched.** Route new login paths
through `_finish_login` in `mgmt_auth.py`; nothing mechanical catches a
path that skips it. `POST /auth/refresh` is unauthenticated by design,
so identity comes entirely from `row.user_id` of whichever cookie is
presented — the cookie *is* the session. A login that leaves a previous
account's cookie in the jar therefore hands the new user the old user's
session on the next refresh. That was live in review: sign in as A
through Google, then hit `/auth/login?test_email=b@example.com` on any
stack with the bypass enabled — localStorage holds B's access token
while the cookie still holds A's 30-day family. The redirect *to* Google
is deliberately exempt: it is not a login completion, and clearing there
would let an abandoned sign-in sign the user out of the session they
already have.

**`POST /auth/logout` revokes both credentials.** It denies the access
token's `jti` (#240) *and* calls `revoke_refresh_token` on the presented
refresh token, which kills the whole device family — not just the one
row, so a successor minted by a concurrent rotation dies too. The token
reaches it by cookie (web) or `{"refresh_token": ...}` body (desktop),
body winning. The cookie is also cleared, but that is cosmetic next to
the server-side revoke: clearing retires the browser's copy, not one
already exfiltrated. All three writes are best-effort — a failure is
logged, never stranding the visible logout.

### `POST /auth/refresh` (#291)

Exchanges a refresh token for a fresh 1h access JWT, rotating the
refresh token in the same round trip (`src/channel/auth/refresh.py`).
**Unauthenticated by design** — the refresh token is the credential, and
the access JWT it renews has usually already expired.

- **Transport is pluggable.** Web SPA: the token rides the
  `channel_refresh` cookie (`HttpOnly` + `Secure` + `SameSite=Strict`,
  path-scoped to `/auth`, `Max-Age` pinned to the family's
  `absolute_expires_at`) and the rotated successor goes back in a
  `Set-Cookie` — never in the response body. Desktop/mobile: the token
  arrives as `{"refresh_token": ...}` and the successor comes back in
  the JSON body. A body token wins over a stray cookie.
  **Never re-spell the cookie's attributes** — `set_refresh_cookie` /
  `clear_refresh_cookie` in `src/channel/auth/refresh.py` are the single
  definition, shared by the mint (`mgmt_auth.py`), the rotation, and the
  logout clear. `Path` + `Name` together are a cookie's identity, so a
  mismatched `Path` silently *adds* a second cookie instead of replacing
  the first. The path is `/auth`, not `/auth/refresh`, because
  `/auth/logout` has to receive the cookie to revoke the family (#292);
  it still keeps the cookie off every `/api/*` request, which is the
  exposure the scoping exists to limit.
- **CSRF**: a **non-empty** `X-Channel-Refresh` header is required; its
  content is never inspected, so send any non-empty string. (Empty is
  treated as absent — proxies and client stacks routinely strip empty
  headers, so accepting one would put the gate at the mercy of
  intermediaries.) A cross-origin forgery cannot set a custom
  header without a preflight this API won't grant. Missing header → 403,
  checked *before* the token is consumed so a forged request can't burn
  a rotation.
- **Every failure is an indistinguishable 401** (`Invalid or expired
  refresh token`); the not-found / revoked / reused / idle-expired /
  absolute-expired taxonomy stays in the logs, since exposing it would
  be an oracle. On the cookie transport a rejection also clears the dead
  cookie, so a browser can't replay it and re-arm the reuse cascade.
- **No refresh token at all → 401**, which is the epic's migration path
  rather than an error: a session predating the refresh flow keeps using
  its existing access token until it expires.
- Response: `{access_token, token_type: "bearer", expires_in}` plus
  `refresh_token` on the body transport only.
- **Rate limited to 5/min per token-family (#294)** — 429 with
  `Retry-After`, config `CHANNEL_REFRESH_RATE_LIMIT` /
  `CHANNEL_REFRESH_RATE_LIMIT_WINDOW_SECONDS`. `CHANNEL_REFRESH_RATE_LIMIT=0`
  is the kill switch; everything else that would leave the limiter
  *silently* ineffective is corrected back to the default with a warning
  — a malformed or non-finite value, and any window under 1s (which
  rolls between consecutive requests, so the limiter admits everything
  while still reporting itself enabled). Disabling must be legible.

  The scope is the *credential*, never the client IP: a tight per-IP
  limit on a session endpoint would sign out every user behind one NAT
  because one machine looped. The bucket key is a process-local keyed digest of the
  presented token — under hard rotation a family has exactly one live
  token, so that digest *is* the family's address, and a successful
  rotation hands the window to the successor's key (without that
  hand-off every success would start a fresh window and the limit would
  be unreachable). See `src/channel/rate_limit.py` for the limiter
  itself (fixed window, per-process, LRU-capped, fails open).

  Two invariants are load-bearing and pinned by tests — **the 429 is
  returned before `consume_refresh_token` is called**, so a shed request
  leaves the token live and the client's retry is a first use rather
  than a replay (throttling must never manufacture the reuse-detection
  breach signal and revoke a legitimate family), and **a 429 does not
  clear the refresh cookie**, since the credential is still valid.
  Rejected calls do not extend the window, so recovery is guaranteed
  within one window of the last *admitted* call. The limiter runs before
  validity is known, so a 429 is no existence oracle.

### Silent refresh (SPA) (#295)

`ui/src/api.js` renews the access token before it expires, so #291's
1-hour TTL is invisible to the user. Three rules are load-bearing:

- **One seam.** Every authenticated wrapper builds its headers through
  `authHeader()`, which is `async` and renews first. Adding a new
  endpoint wrapper inherits refresh automatically; a raw `fetch` with a
  hand-rolled `Authorization` header does not. **`logout()` is the one
  deliberate exception** — it reads the token synchronously, because
  `Sidebar.signOut` navigates away in the same tick and an awaited
  refresh would let the navigation win, silently losing the family
  revoke and the `jti` denylist write. Rotating a family an instant
  before revoking it is waste besides. `authHeader()` is a thin wrapper
  over **`ensureAccessToken()`**, which is the actual seam and the only
  export of it: `AuthGate` awaits that directly (#520, below) rather
  than reaching for `refreshAccessToken`, so the skew, the cooldown, the
  single-flight collapse and the 401-only rule below have exactly one
  implementation between them.
- **Single-flight is correctness, not optimisation, and it spans
  documents (#495).** #290 hard-rotates on every use and reads a
  re-presented token as an OAuth 2.1 reuse breach that revokes the whole
  device family. Two layers, both load-bearing: within a document all
  callers share one in-flight promise (a page load fires several API
  calls at once); across documents a `navigator.locks` Web Lock named
  `channel:auth-refresh` serialises them, and the document that acquires
  it **re-reads the session first** — `localStorage` is shared and
  synchronous, so the loser returns the winner's freshly rotated token
  rather than presenting the one the winner just consumed. Without that
  re-read the lock only orders the breach.

  **Every way of not getting the lock degrades to the per-document
  promise, never to nothing.** `navigator.locks` is absent in
  non-secure contexts and older browsers; `request` can reject; and the
  wait is bounded at **8s** (`REFRESH_LOCK_WAIT_MS`), matching #520's
  `RENEWAL_HOLD_MS` and chosen for the same reason — one tab on a
  stalled connection must not freeze every other tab's API calls behind
  it. The **hold** is deliberately unbounded: releasing while the
  request is in flight would hand the next document a token being
  rotated right now, which is the bug, self-inflicted. Web Locks release
  automatically when a document goes away, so a closed or crashed tab
  strands nobody.

  Two things this does *not* cover. Desktop (#297) presents the
  keychain's token and shares no lock with a browser — normally
  harmless, since each sign-in mints its own `device_id` and therefore
  its own family, but a second Electron window or app instance sharing
  one `userData` directory would be inside #495's problem and outside
  its fix. And the client guarantee is best-effort by construction, so
  `consume_refresh_token` still treats reuse detection as the authority
  — see its docstring, which now states the guarantee that actually
  exists rather than an unqualified "single-flight in the SPA".
- **A refused refresh is not automatically a sign-out.** `/auth/refresh`
  answers 401 both for a dead token and for a client with no refresh
  credential at all (bypass logins, desktop sessions signed in before
  #297, pre-#292 sessions) — the latter is the epic's migration path.
  The still-valid
  access token is used, with a 30s cooldown before retrying. The session
  ends (`endSession()` — clear storage, route to `/app/login`) only when
  the access token is unusable **and** the refresh was refused with a
  **401**. Anything else — offline, DNS, 5xx, a malformed body, and
  notably the **429** #294 is about to add to this endpoint — says
  nothing about the credential, so local state survives and a later
  attempt can recover; reading any 4xx as a verdict would turn
  throttling into a mass logout. This protection covers the
  non-streaming wrappers: `useChatStream`'s send path still ends the
  session on a 401 from the messages endpoint itself, which is the API's
  own verdict on the token rather than a failed renewal.

Storage lives in `ui/src/lib/auth.js`: a JSON `{access_token,
expires_at}` envelope under `channel_mgmt_token`, renewed when
`expires_at` is within 5 minutes. **A refresh token never enters
localStorage** — web uses the HttpOnly cookie, desktop the OS keychain
(#297, via `readRefreshToken` / `saveRefreshToken` in the same module,
both no-ops in a browser). `saveSession` refuses (throws) anything that is not
structurally a JWT rather than writing an unvalidated `/auth/refresh`
response body into browser storage; both callers already treat a throw
as an ordinary failure. Reads accept the pre-rename `starter_mgmt_token` key
and a bare-JWT value (the shape `/auth/callback`'s login page writes),
deriving the deadline from the `exp` claim; every write goes to the new
key and deletes the legacy one. That read order is only safe while
nothing writes the legacy key, so `MGMT_TOKEN_STORAGE_KEY` in
`mgmt_auth.py` and `TOKEN_KEY` in `lib/auth.js` must move together.
Dropping the legacy fallback is a follow-up, one release out.

**The route gate renews too (#520).** `AuthGate` awaits `api.js`'s
`ensureAccessToken()` before it redirects, and renders a neutral hold
while that one attempt is in flight. It is not a second refresh path —
`ensureAccessToken` is the same seam `authHeader()` uses, so the
single-flight promise, the 30s post-refusal cooldown and the 401-only
rule are inherited rather than restated. Three properties are
load-bearing and each has a test that fails without it:

- **The gate is evaluated on every render**, not once per load —
  `AppLayout` mounts it above the `Outlet`, so every in-app navigation
  re-runs it. It therefore records the token an attempt has resolved
  for (`settledFor`) and makes **one attempt per expired-token episode,
  not one per render**; a navigation-heavy minute must not fire N
  rotations, because #290 answers a re-presented token by revoking the
  device family. A remount is a new episode, bounded by the cooldown.
- **A stored-but-unusable token is the only shape worth a round trip.**
  No token at all still redirects synchronously, matching
  `ensureAccessToken`'s own no-session short-circuit, so a visitor who
  never signed in costs no request and sees no hold.
- **No flash on the common path.** A usable token returns the children
  on the first render with no state and no effect — which matters
  precisely because "every render" includes every navigation.

Not one of the three, but a consequence of adding a hold at all: **the
hold is bounded** (`RENEWAL_HOLD_MS`, 8s). A renewal that never answers
— a stalled connection, not a refusal — falls through to the login page
rather than holding an empty screen until the browser's own fetch
timeout. Falling through neither cancels the renewal (the promise is
`api.js`'s shared single-flight slot; aborting it would sabotage every
concurrent API call) nor counts as a credential verdict, so local state
survives.

Note this gave the then-open multi-tab race a **second trigger**:
renewal can start from a route navigation, not only from an API call, so
two idle tabs could collide on the next click rather than only on the
next request. #495 has since closed that race with the cross-document
lock above; the second trigger remains, and is now covered by it.

Until #520 this was filed here as a deliberate, "status-quo-neutral"
cold-load gap. That framing was wrong twice over: the gate is
render-time rather than load-time, so the dominant path was an ordinary
in-session navigation about an hour after sign-in (no reload, no
relaunch); and it was invisible server-side, since the client redirected
without issuing a request — dev CloudWatch over a six-hour window showed
zero `/api/*` 401s and two *successful* cookie-transport refreshes
alongside two fresh sign-ins.

**The multi-tab gap is closed (#495), with two residual edges.** Until
#495 the in-flight promise was per-document, so a simultaneous two-tab
renewal tripped #290's reuse detection and revoked the whole family —
signing the user out *everywhere*, by the exact mechanism built to keep
them signed in. That was **not** status-quo-neutral; it was a failure
mode that could not occur without silent refresh. The Web Lock above now
serialises documents. What remains:

1. **The 8s wait bound is an escape hatch, by design.** A document that
   cannot acquire the lock in time rotates anyway, so the old race is
   reachable again behind a genuinely stalled holder. That is the
   trade #520 already made for `AuthGate` and the same judgement: a
   deadlock across every tab is worse than a rare, bounded collision the
   server already detects. The escape re-reads the session first, so a
   document escaping after another has already rotated reuses that
   result — which narrows the window without closing it: documents that
   began waiting in the same tick share a deadline, escape together,
   re-read the same stale session, and all rotate.
2. **Desktop shares no lock with a browser** — but every sign-in mints
   its own `device_id` and therefore its own token family
   (`_mint_session_refresh_token`), so an Electron window and a browser
   tab hold *different* families and cannot revoke each other. The
   desktop analogue of the race needs two renderers sharing one
   `userData` directory — a second app window or a second app instance,
   of which the app currently creates neither. Adding either (or a
   `requestSingleInstanceLock`-less multi-instance mode) puts desktop
   back inside this problem; Web Locks are per-origin and would cover
   two renderers of the same origin, so the fix would likely be free.

**Verification note.** CI proves the guarantee against two module
instances sharing one `localStorage` and one Web Locks implementation,
which is a faithful model but not the real thing. Two live tabs whose
access tokens cross the 5-minute skew window against a hard-rotating
server remains a human check.

Server-side companion gap: `/auth/logout` is `Depends(require_mgmt_user)`
and `decode_mgmt_jwt` enforces `exp`, so signing out of a tab left idle
past the 1h mark 401s before the family revoke runs and leaves the
refresh family live. Closing it means letting the refresh cookie alone
authorise a logout. No issue filed for this yet — it needs one.

### `/api/me/sessions` (#293)

`GET` lists the caller's live sessions — one entry per `device_id`,
newest first, projected from the live refresh rows
(`list_live_refresh_tokens`). A *session is a device*, not a refresh
row: hard rotation burns through a chain of rows per device, so the
route collapses live rows by `device_id` and shows the newest. `DELETE
/api/me/sessions/{device_id}` ends one device
(`revoke_device_refresh_tokens`); `DELETE /api/me/sessions` ends every
device **and denylists the caller's own access token**, so "sign out
everywhere" takes effect immediately on the device that pressed it
rather than at that token's `exp` — the same pairing `/auth/logout`
performs at single-device scope (#292). The per-device route can't do
the equivalent for its target: the mgmt JWT still carries no `device_id`
claim, so there is no way to map a device to the `jti` it holds. That
would be a mint-path change and remains unbuilt.

Neither `DELETE` clears the `channel_refresh` cookie. It doesn't need
to: the server-side revoke is the authoritative one, and a browser
presenting the now-dead cookie to `/auth/refresh` gets a 401 that clears
it (see above). Clearing here would be cosmetic, and the cookie's
`Path=/auth` doesn't reach `/api/*` on the request side anyway.

**The SPA surface is `/app/sessions` (#296)** —
`ui/src/app/views/Sessions.jsx`, reached from a "Signed-in devices" row on
`/app/customize`, over three `api.js` wrappers (`listSessions` /
`revokeSession` / `revokeAllSessions`, all built on `authHeader()` so they
inherit #295's silent refresh). Three things the view must keep doing,
each a direct consequence of the API's shape above:

- **A 404 from the per-device revoke is reported as success**, not as an
  error. The list walks the eventually-consistent index, so revoking a row
  it just showed can 404 — and "gone" is what the user asked for. The list
  is re-read either way.
- **No revoked-count is ever displayed.** The `DELETE`s return 204 with no
  count on purpose; the view re-reads the list and shows what is actually
  there.
- **"Sign out everywhere" ends the local session.** It is the
  all-devices route, which includes this device and denylists the caller's
  own access token, so on success the view calls `endSession()` (clear
  storage, route to `/app/login`) rather than returning to a view whose
  every request would now 401. There is no all-but-current variant to call
  instead — see the missing `device_id` claim above — which is the same
  reason no row is badged "this device": the client cannot tell which one
  it is, and guessing would be a confident lie on a security surface.

Ownership is the JWT `sub` claim and a mismatch is **404, not 403**
(`_load_owned_session` mirrors `_load_owned_chat`): lookups run inside
the caller's own `REFRESH_USER#{sub}` index partition, so another user's
`device_id` is indistinguishable from one that never existed. Both
revoke routes write an audit event (`auth.session_revoke` /
`auth.session_revoke_all`), like `/auth/logout`. The `DELETE`s return
204 with no revoked-row count — a count would imply a post-condition the
eventually-consistent index cannot promise (see the refresh-token entry
under §DynamoDB single table design).

Epic #241 completes with rate limiting + EMF counters (#294) — see the
rate-limit entry under `/auth/refresh` above. The SPA's silent-refresh
wrapper landed in #295 (see §"Silent refresh (SPA)") and desktop
`safeStorage` persistence in #297 (see §"Token persistence + refresh
transport" under §Desktop app), so both clients now renew rather than
re-authing hourly.

**A 429 from `/auth/refresh` must never be treated as a sign-out** — the
token is still live and only this attempt was shed, so mapping it onto
the 401 path would undo the whole point of #294's per-family scoping.
#295's `onRefreshRejected` already gets this right and says so: it sets
`refreshRefused` on **401 only**, deliberately not "any 4xx", so a
throttled refresh takes the 30s cooldown and retries rather than ending
the session. That narrowness is load-bearing — a rate limit is the one
response most likely to arrive in a burst, so widening the test would
turn throttling into a mass logout.

## DynamoDB single table design

- Activity log items: `PK=LOG#{date}#{hour}`, `SK={timestamp}#{event_id}`
  (hour-sharded to avoid hot partitions)
- Audit log items: `PK=AUDIT#{date}#{hour}`, `SK={timestamp}#{event_id}`
  (immutable compliance trail, TTL via `CHANNEL_AUDIT_RETENTION_DAYS`,
  default 365 days. Read via `storage.query_audit_events` — a windowed,
  cursor-paginated hour-shard fan-out — which
  `list_audit_events_for_actor` now delegates to rather than walking the
  shards a second time. See §"Audit trail" for the query surface.)
- User items: `PK=USER#{user_id}`, `SK=META`
- Mgmt state items: `PK=MGMT_STATE#{state}`, `SK=META`
  (TTL enabled, used for the Google OAuth state parameter)
- JWT revocation denylist items: `PK=DENY#{jti}`, `SK=META`
  (point-read keyed by the mgmt JWT's `jti`; written on `/auth/logout`,
  checked in `require_mgmt_user` on every authenticated request so a
  revoked session is rejected; `ttl` = the denied token's own `exp` so
  the row self-prunes exactly when the token would have expired anyway,
  keeping the denylist bounded by the live-token set — #240)
- Refresh-token items: `PK=REFRESH#{sha256(raw_token)}`, `SK=META`
  (one row per refresh token; **the raw token is never persisted** —
  the row keys off its SHA-256 hex digest, so a database disclosure
  yields no usable credential. Carries `user_id`, `device_id`,
  `issued_at`, `last_used_at`, plus two independent expiry columns:
  `absolute_expires_at` (30 days, fixed at login, carried forward
  unchanged by every rotation) and `idle_expires_at` (7 days, renewed
  on each rotation). Optional `display_name` (#292) carries Google's
  `name` claim — which reaches the server only at the OAuth callback —
  forward across rotations the same way `absolute_expires_at` does, so a
  refreshed access token stops degrading to the email's local-part;
  absent on pre-#292 rows, where readers fall back to that local-part.
  `ttl` = `absolute_expires_at` as integer Unix
  seconds so a whole token-family self-prunes together. Hard rotation:
  `consume_refresh_token` flips the presented row to `revoked=True` /
  `revoked_reason=rotated` via a **conditional `update_item`**
  (`attribute_exists(PK) AND #revoked = :live`) and mints a successor —
  the condition is what makes concurrent consumes serialize. Revoked
  ancestors are kept until TTL because they are what makes reuse
  detection possible: re-presenting a `rotated` row is the OAuth 2.1
  breach signal (RFC 9700 §4.14.2) and revokes the entire device
  token-family. Rows revoked for any other reason (`logout`,
  `user_revoked`, `reuse_detected`) are an already-dead family and do
  not re-arm the cascade. **Known window:** family revocation reads
  `RefreshByUserIndex`, and DynamoDB refuses `ConsistentRead` on a GSI,
  so a row minted inside the index-propagation window can survive a
  cascade — the reuse path sweeps twice to narrow this, which does not
  close it. Closing it needs a strongly-consistent per-device family
  marker checked on consume. **#293 did not add one** — the sessions
  API it introduced (`GET`/`DELETE /api/me/sessions`, backed by
  `list_live_refresh_tokens` / `revoke_device_refresh_tokens`) is a
  read-and-revoke surface over this same index and *inherits* the
  window: a just-created session can be missing from the list, and
  revoking it can 404 until the index catches up. A family marker is a
  change to the mint/consume path, not to that read surface, and is
  still unbuilt. Damage is bounded by the family's unchanged
  `absolute_expires_at` — #290, #293, epic #241)
- Chat-index items: `PK=USER#{user_id}`, `SK=CHAT#{created_at}#{chat_id}`
  (one row per chat; sortable so the Recents query is a single
  `Query(ScanIndexForward=False)`; also projects onto `ChatByIdIndex`)
- Chat message items: `PK=CHAT#{chat_id}`, `SK=MSG#{created_at}#{msg_id}`
  (one row per turn; UUID suffix prevents cross-Lambda-instance
  collisions at the same microsecond)
- Chat head-summary items: `PK=CHAT#{chat_id}`, `SK=SUMMARY`
  (at most one row per chat; the rolling gist of the turns that have
  scrolled out of the token-budgeted history window — #245. Carries
  `text` (capped at 4 000 chars ≈ 1k tokens), `covers_through` (the
  full `MSG#{created_at}#{msg_id}` sort key of the newest message
  folded in — the resume point for the next pass) and `updated_at`.
  No TTL: the summary is as durable as the chat. The SK carries no
  `MSG#` prefix, so every existing `begins_with("MSG#")` query skips
  it untouched; `storage.delete_chat` deletes it explicitly. Note it
  sorts *after* the `MSG#` rows — `M` < `S` — which is immaterial,
  only the prefix disjointness matters)
- Idempotency items: `PK=IDEMP#{user_id}`, `SK={key}`
  (TTL = 1 hour after reserve; used for the streaming POST replay
  short-circuit)
- MCP server items: `PK=USER#{user_id}`, `SK=MCPSERVER#{server_id}`
  (one row per registered MCP server; persists `auth_type`
  (`oauth_dcr` | `static_token`, #375), `tool_prefix` + `globally_enabled`
  flag; `client_id` is written only for `oauth_dcr` servers (the DCR-issued
  id) and omitted for `static_token` (PAT) servers; rows with no
  `auth_type` attribute read back as `oauth_dcr`; no GSI projection)
- MCP token items: `PK=USER#{user_id}`, `SK=MCPTOKEN#{server_id}`
  (sibling row to MCPSERVER; access/refresh tokens KMS-encrypted at
  application layer; TTL set to `expires_at + 30 days` as a hard
  upper bound for the orphan-row case where DELETE lost a race)
- Chat MCP override items: `PK=CHAT#{chat_id}`, `SK=MCPSERVERS#META`
  (one optional row per chat; `mode=inherit` means "follow user's
  globally_enabled flags as of now", `mode=explicit` means
  "use exactly this list, ignoring future changes to globally_enabled")
- Asset items: `PK=CHAT#{chat_id}`, `SK=ASSET#{created_at}#{asset_id}`
  (one row per chat asset — upload projection, generated artifact, or
  tool output; mirrors the `MSG#` convention so chat deletion cascades
  with one partition Query. Inline text ≤ 100 KB lives in the row's
  `content` attribute; larger text and all binary payloads live in the
  attachments bucket under `assets/chat/{chat_id}/{asset_id}`. Every
  row carries `owner_pk=ASSETOWNER#{owner}` /
  `owner_sk={created_at}#{asset_id}` projecting onto `AssetOwnerIndex`;
  `owner` is user_id today, `{workspace_id}/{user_id}` when workspaces
  land — single-attribute migration, never a second tenancy field)
- GSIs:
  - `KeyIndex` — `GSI1PK`/`GSI1SK` (provisioned but currently unused by
    `src/channel` — no query path in `storage.py`)
  - `TagIndex` — `GSI2PK`/`GSI2SK` (provisioned but currently unused by
    `src/channel` — no query path in `storage.py`)
  - `UserEmailIndex` — `PK=EMAIL#{email}` (for user lookups by email)
  - `ChatByIdIndex` — `PK=CHAT_ID#{chat_id}`, `SK=META`
    (sparse; only chat-index rows project onto it; used for direct
    chat-id → chat lookups without knowing `created_at`)
  - `AssetOwnerIndex` — `PK=ASSETOWNER#{owner}`,
    `SK={created_at}#{asset_id}` (sparse; only asset rows project onto
    it; powers the cross-chat asset browse view, newest first)
  - `RefreshByUserIndex` — `GSI5PK=REFRESH_USER#{user_id}`,
    `GSI5SK={issued_at}#{token_hash[:16]}` (sparse; only refresh rows
    project onto it; powers per-device family revoke, "sign out
    everywhere", and the #293 sessions list. GSI5 was the next free
    numbered slot — GSI3 is `ChatByIdIndex`, GSI4 is `UserEmailIndex`,
    and `AssetOwnerIndex` uses semantic `owner_pk`/`owner_sk` names
    rather than a numbered pair. Per-device narrowing is a
    `FilterExpression` on `device_id`, not a sharper key, so the sort
    key stays time-ordered for the sessions list)

## Audit trail (#151 writers, #601 query + restore verification)

`GET /api/audit/events` (`src/channel/api/audit.py`) is the compliance
read surface over the `AUDIT#` family: every event in a window, across
every actor, newest first. Distinct from `api/admin.py`'s user-detail
view, which shows 25 events for **one** user over 7 days — a UI
affordance, not evidence.

- **`require_admin` is the entire authorization story**, and it includes
  other users' email addresses. The endpoint is therefore exactly as
  strong as whatever decides the admin role — see #600, which moves
  `is_admin_email` onto a default-deny `/channel/{env}/admin-allowed-emails`
  SSM parameter. If this endpoint becomes unreachable after #600, the
  fix is to populate that parameter, never to weaken the gate.
- **Reading the audit log writes an `audit.read` row, and that write is
  NOT best-effort.** It happens before the rows are returned and a
  failure fails the request. Every other `put_audit_event` call is
  deliberately swallowed because the state change it records has already
  happened; here nothing has been disclosed yet, so refusing to disclose
  is still available — and is what "the trail records access to itself"
  has to mean. The row carries the *question* (window, filters, count),
  never the rows — the same "never a second copy of the data" rule
  `api/memory.py` states for its export and forget verbs.
- **The window is capped at 31 days and the cap is reported**
  (`window.capped`, plus the echoed `requested_from`). Silently
  truncating a compliance query is worse than refusing it.
- **The cursor carries its own window and filters.** Rebinding one to a
  different query would skip or repeat rows, so a conflicting explicit
  parameter is a 400. `to` defaults to now, so paging without an echoed
  bound only works because the cursor pins it.
- **`storage.query_audit_events` layers two bounds per row on purpose**:
  a `Key("SK").between` range (cheap, charged before the read, but only
  second-granular since the SK timestamp is `floor(created_at)`) and an
  exact `created_at` `FilterExpression`. It stops on either a filled
  page or a 168-partition per-call budget, and both return the same
  cursor shape — `SK: None` means "restart at the top of this
  partition".

**Durability is verified, not assumed.** `.github/workflows/backup-test.yml`
picks a specific `AUDIT#` row from the production table that predates the
pinned PITR restore point, then asserts that exact key comes back intact
from the restored table. It restores to an explicit `--restore-date-time`
rather than `--use-latest-restorable-time`, because "existed before the
restore point" needs a fixed instant. It deliberately **writes no canary**
into prod: seeding a synthetic row would put test data into the very
compliance trail whose integrity is under test, for 365 days. No witness
found in the lookback window is a **failure**, not a skip — a run that
asserts nothing is the coverage-that-does-not-exist shape the rest of that
workflow already refuses.

## Asset producers (#326, epic #321)

Everything that creates ASSET rows lives in
`src/channel/agents/asset_producers.py`, driven from the
`chats.py` stream path. Three producers:

- **Upload projection** (deterministic) — at message-send, each
  verified attachment writes an `origin=upload` ASSET row pointing at
  the SAME S3 object as the ATTACHMENT row (metadata projection, no
  byte copy; `kind` derived from MIME). Fires on fresh sends only —
  regenerate never re-projects.
- **Code-exec images** (deterministic) — tool results matching the
  code-exec shape persist each `images[]` entry to S3 under
  `assets/chat/{chat_id}/{asset_id}` (`kind=image`,
  `origin=tool_output`, `source.tool_use_id`). Live base64-over-SSE
  rendering is unchanged; persistence is additive.
- **Generated images** (deterministic, #279) — the Stable Image Core
  `generate_image(prompt, aspect_ratio)` tool
  (`src/channel/agents/tools/generate_image.py`) invokes Bedrock
  `InvokeModel` on `stability.stable-image-core-v1:1` and stashes the
  base64 PNG on `agent.generated_image_sink` (out-of-band from SSE — the
  bytes NEVER ride the wire; the tool's `ToolResult` is a text-only
  confirmation). The post-stream slot reads that sink and persists each
  image via `persist_generated_image_assets` (`kind=image`,
  `origin=generated`, `source.tool_use_id`). Kill-switch:
  `CHANNEL_IMAGE_GEN_ENABLED` gates tool registration in
  `chats._build_tool_registry` (default-on in every deployed env; set
  `"0"` to remove the tool). Content moderation is Bedrock's built-in
  Stability RAI filter — a blocked generation returns a non-null first
  `finish_reasons` entry, which the tool maps to a `ToolResult` error
  whose reason token `content_filtered` (in `content[0].text`)
  `translate_event` extracts into the SSE `tool_error` `error_type`, so
  the SPA sees `error_type="content_filtered"`. No cost gating (billing
  deferred);
  the only observability is the `ImageGenInvocations` /
  `ImageGenFailures` EMF counters. `CHANNEL_IMAGE_GEN_MODEL` overrides
  the model id (Ultra / SD3.5 Large share the identical request
  contract). **Cross-region (the app's only one):** `generate_image`
  invokes Bedrock in **us-west-2** because the Stability text-to-image
  generators are not offered in us-east-1 (and have no us-east-1
  cross-region inference profile). Only this image call leaves
  us-east-1 — the returned PNG persists to the us-east-1 assets bucket
  via the unchanged pipeline, so data at rest stays in us-east-1.
  `CHANNEL_IMAGE_GEN_REGION` (default `us-west-2`) makes it
  configurable; `channel_stack.py` pins the three Stability
  foundation-model ARNs to us-west-2 to authorize the call.
- **Fenced-code extraction** (the ONLY heuristic) — post-stream, in
  the same slot as the auto-titler: fenced code blocks ≥ 15 body
  lines (mermaid excluded — #278 renders those inline) become
  `kind=code` assets with `source.fence_index` (0-based ordinal over
  ALL fences in the message) and `source.lang`. Message text persists
  UNCHANGED — the SPA swaps fence → card by ordinal. Kill-switch:
  `CHANNEL_ASSET_EXTRACTION_ENABLED` (default `"1"`; gates the
  heuristic only).

SSE vocabulary (`strands_sse.py`): `asset_created` / `asset_updated`
frames carry `{"type": ..., "asset": <card descriptor>}` where the
descriptor is `{asset_id, chat_id, msg_id, kind, title, mime,
size_bytes, origin, created_at, source}` — no payload bytes on the
wire; the SPA fetches content via the `/api/chats/{chat_id}/assets`
surface (#325). Frames are emitted only AFTER the row persists —
a rendered card is always durable. Generated-asset frames arrive
after `done` (post-stream slot); upload projections right after
`user_persisted`. Failures are fail-soft per asset:
`asset.persist_failed` log line + `AssetPersistFailures` EMF counter,
never a broken stream.

**Asset content never reaches AgentCore Memory** — code-exec images
ride `toolResult` blocks (stripped), uploads ride `document`/`image`
blocks (no `text` key — dropped), generated-image bytes travel
out-of-band on the agent sink (never in any message block), and
extraction never mutates the agent's message list. Pinned by
`tests/unit/test_memory.py::test_payload_from_messages_never_leaks_asset_content`.

## AgentCore Memory

Phase 7c onward, every chat turn is persisted to a Bedrock AgentCore
Memory resource via a Strands `AfterInvocationEvent` hook
(`src/channel/agents/memory.py`). Phase 8a adds the read side: a
`BeforeInvocationEvent` recall hook (`src/channel/agents/recall.py`)
injects prior-chat context into the system prompt via synchronous
`ListSessions` + `ListEvents` reads (no strategy required), plus
auto-titling of fresh chats via a Haiku one-shot Agent (Phase 7d).

- **One Memory resource per environment** — named `channel_{env}`
  (underscores, not hyphens — AgentCore's name validator rejects
  hyphens). Discovered or created lazily on Lambda cold-start; the
  module-level cache means subsequent requests in the same instance
  pay zero overhead.
- **`CHANNEL_AGENTCORE_MEMORY_NAME`** overrides the default name —
  useful for pointing a personal dev environment at a pre-existing
  Memory resource.
- **`actorId = derive_actor_id(jwt.sub)`** — one actor per Channel
  user, and **the only partition this Memory resource has**, so the
  derivation being injective is a cross-user isolation boundary, not
  hygiene. Shape: `{label}-{sha256(jwt_sub)[:32]}` — a lossy,
  human-legible label (disallowed chars → `_`, capped at 48, leading
  non-alphanumerics stripped) for console readability, plus a
  fixed-width digest that carries identity. Equal outputs imply equal
  digests imply equal inputs; distinct users can never share a
  partition. `src/channel/agents/memory.py` owns the ONE
  implementation — `recall.py`, `tools/memory_tools.py`, `api/chats.py`
  (session wipe), `api/_debug.py` and `api/memory.py` (the #475 read
  model) all import it, pinned by
  `test_one_shared_derivation_across_every_call_site`. Values are
  storage keys: golden vectors in `tests/unit/test_memory.py` pin them
  permanently, and changing one orphans that user's stored memories.
  Per-workspace partitioning (per the "workspaces are the tenancy root"
  product decision) becomes
  `derive_actor_id(f"{workspace_id}/{user_id}")` — the composite key
  goes through the same function, never around it.
  - **History (#474).** Until this landed, the derivation was a bare
    `re.sub(r"[^a-zA-Z0-9_/-]", "_", jwt_sub)`, which is **not
    injective**: `jc+work@x.com` and `jc_work@x.com` both yielded
    `jc_work_x_com`, as did `a.b@x.com` / `a@b.x.com`. Colliding users
    shared one memory store, so `AgentCoreRecallHook` would replay one
    person's chat content into another's system prompt.
  - **Migration: accept the loss, deliberately.** Memories written
    under the old ids are orphaned rather than dual-read. A dual-read
    fallback would have to *read the lossy partition*, which is exactly
    the cross-user disclosure being fixed — it would keep the hole open
    for the length of the fallback window. The loss is bounded (sign-in
    is `ALLOWED_EMAILS`-gated, so the user set is tiny) and
    self-clearing (`eventExpiryDuration=90` days), and it costs no chat
    content: DynamoDB remains the source of truth and the current
    chat's history is fed from there. What degrades is cross-chat
    recall, until new events accumulate. Reversible if that turns out
    wrong: `_legacy_lossy_actor_id` (same module) still computes the
    old id, so an offline tool can find and copy-forward a legacy
    partition after checking it isn't shared.
- **`sessionId = chat_id`** — one AgentCore session per Channel chat.
  Chat ids are UUIDs so no sanitization needed.
- **Failure mode**: log + EMF counter (`MemoryWriteFailures`) +
  swallow. Memory writes must not break chats. Loss-on-Lambda-freeze
  is acceptable (the recall hook treats missing sessions as "no memory").
- **`MemoryWriteSuccesses` / `MemoryWriteFailures`** are CloudWatch
  counters under namespace `Channel`, with NO per-actor or per-session
  dimensions (cardinality blowup risk — codified by the
  `_signature_locks_out_dimensions` test on
  `record_memory_write_outcome`).
- **Chat deletion wipes session events** — `DELETE /api/chats/{chat_id}`
  removes the chat from DynamoDB AND best-effort deletes the
  AgentCore Memory events for the chat's session (`ListEvents` +
  `DeleteEvent`). Failure is logged + counted
  (`ChatDeleteMemoryWipeFailures`) but does not fail the user-visible
  delete — DDB is the source of truth for chat existence. The wipe
  targets the **current** `actorId`, so events written before the #474
  derivation change are not reached by it and persist until the 90-day
  `eventExpiryDuration` — an accepted consequence of the accept-the-loss
  migration above, not an oversight.

Dev-only `GET /api/_debug/memory/events?chat_id=...&limit=...` and
`DELETE /api/_debug/memory/events?chat_id=...&event_id=...`
(`src/channel/api/_debug.py`) surface writes for Playwright e2e
verification. Mounted only when `CHANNEL_ENABLE_DEBUG_ENDPOINTS=1`;
prod never sets the flag (CDK assertion test in
`tests/unit/test_channel_stack.py` guards this).

### Recall (Phase 8a; relevance-gated in #274)

- **`AgentCoreRecallHook`** (`src/channel/agents/recall.py`)
  subscribes to `BeforeInvocationEvent`. Per turn, it ranks the
  actor's candidate pool against the current user message, formats
  what fits the token budget as a Markdown addendum, and appends it
  to **`agent.system_prompt`** — *not* to `event.messages`, which is
  the conversation. Writing it to `messages[0]` lands the block
  inside the user turn, which is the Phase 8a Layer-3 bug (#95) this
  project already shipped once. A fresh Agent per turn is what makes
  mutating the prompt safe.
- **Relevance-gated, still always-on (#274).** An off-topic turn
  ("morning") matches nothing and injects **nothing at all** — not a
  shorter block, no block. A topical one gets a smaller, better block
  than the recency-only version produced. The hook stays the
  continuity floor rather than being retired in favour of the #273
  `recall` tool: retiring it makes continuity depend on the model
  *choosing* to call a tool, and it stops silently when it doesn't.
  Reversible — if relevance turns out to inject nothing 95% of the
  time, `RecallEmpty` is the evidence for retiring it.
  **This is an effectiveness change, not a regression fix.** #227
  measured the pre-#274 block at 1463–1614 chars (~366–404 tokens),
  **byte-identical** across a 312-message chat and a 56-message one:
  it never scaled and was never harmful, it just bought almost
  nothing. The trust register is unchanged (#299 / ADR-0011) — this
  picks *which* memories and *how many*, and moves none of them out
  of `untrusted-data`; selecting fewer strictly shrinks that surface.
- **Retrieval is shared with the `recall` tool, not duplicated.**
  `src/channel/agents/memory_ranking.py` owns `collect_candidates`
  (the `ListSessions` + `ListEvents` fan-out) and `rank_candidates`
  (lowercased alphanumeric tokens ≥ 3 chars, minus a stop-word list,
  substring-matched, matches-first then recency).
  Both the hook and `tools/memory_tools.py` import it — #273 shipped
  the primitive and #274 extracted it rather than growing a second
  scorer that would drift.
  **`pad` is the entire difference between the two surfaces.** The
  tool passes `pad=True` (a deliberate search that matches nothing
  still gets recent notes to judge); the hook passes `pad=False`
  (nothing matched → empty block → no injection). Padding in an
  always-on hook is exactly how "morning" used to pull five unrelated
  chats into every prompt.
  **The stop-word list is load-bearing for the hook**, not tidiness: a
  single `the` is a substring of nearly every stored turn, so without
  it "let's revisit the MCP spike" matched every prior chat and the
  gate admitted everything. Membership is a **functional** bar, not a
  grammatical one: a word belongs only if it cannot be what a
  conversation is *about*. That admits closed-class words, filler, and
  the delexical verbs (`get`, `make`, `say`, `tell`, `want`, `need`,
  `like`) — and excludes anything that could be a subject. `new`, `old`
  and the time-of-day / day-relative set (`morning`…`night`,
  `yesterday`…`tomorrow`) were dropped for exactly that reason ("the
  new schema", "last night's incident", "today's deploy"); a topical
  word listed there makes that subject permanently and silently
  unrecallable.
  Still **lexical, not semantic**: `SemanticMemoryStrategy` stays
  retired (Phase 7d's hours-long ingestion lag), and a vector index is
  a v2 optimisation covering *both* surfaces in one issue, not two.
- **Emitted shape** — the trusted `## What we've talked about
  before` heading, then a data label and a `<<<RECALL` /
  `RECALL>>>` fence wrapping everything recalled (#534); inside it,
  one group per prior session headed `**Earlier conversation
  ({date}) · source {marker}**` (#535) over `- You:` / `- Me:` turn
  bullets. The heading stays **outside** the fence: it is the
  formatter's own string and the anchor `DEFAULT_SYSTEM_PROMPT`
  names, so fencing it would leave the label describing a region
  containing the label's own subject. Undelimited — the pre-#534
  shape — recalled prose carrying no marker to strip read as a
  continuation of the instructions above it; that is the gap the
  fence closes, and it matches the `<<<NAME` / `NAME>>>` framing
  the titler and head-summariser already use (#256 Layer 1).
- **The `source` marker is display and audit, never trust.**
  ADR-0011 (#533) Decision 4: authorization is never a function of
  provenance, so a labelled fragment is not a more trusted
  fragment. The marker exists so the model — and a human reading a
  captured prompt — can attribute a quote, the same lane as
  #153 / #479. Nothing in this path may branch on it. Its value is
  the record's `sessionId` (which *is* the source chat id) cut to
  8 alphanumerics.
- **Everything interpolated inside the fence is defused to a
  fixpoint first** (`_defuse_recall_turn`) — forged headings
  (#465), forged group headers (#526), forged fence delimiters
  (#534) and forged turn bullets (#544) each lose the structural
  marker and keep the words, with line terminators normalised first
  so a `\r` / `U+2028` cannot hide a marker from the `^`-anchored
  passes. The source marker is the one value *not* defused: its
  alphanumeric allowlist is strictly stronger, since a value that
  cannot contain a structural character cannot forge one.
  The **role label** is the other exception, and for the opposite
  reason: it lands in the bullet's own `- {label}: ` prefix rather
  than in the untrusted body, so the defusal never sees it and
  *could not help if it did* — that pass strips markers and
  deliberately preserves line breaks, which is the thing a role must
  not carry. `_safe_role_label` strips line terminators from it
  instead (#558). Unreachable today (AgentCore's role is a fixed
  enum), fixed because the formatter's own structure is exactly what
  untrusted content must not be able to forge.
- **`_normalise_line_terminators` is idempotent, and the `rstrip` is
  what makes that true** (#558). `str.splitlines` drops the
  terminator in *final* position, so the pre-#558
  `"\n".join(text.splitlines())` peeled one more off a trailing run
  on every application. Two things rested on the stability claim:
  `_defuse_recall_turn`'s "the normalisation can alter the text at
  most once" cost argument — which bought one O(n) fixpoint pass per
  trailing terminator, a clean 4x-per-doubling quadratic (6.1 s at
  8 000 terminators, ~14 ms now) — and #558's defusal counter, which
  measures against the normalised input and so read an ordinary turn
  ending in a blank line as a probe. Latent rather than live either
  way: the caller truncates to `_RECALL_EVENT_TEXT_TRUNCATE` first.
  The fix runs inside `defuse_forged_headings`, so it reaches
  **both** system-prompt injection sites — the head-summary block
  (`chat_agent.build_agent`) gains the same guarantee, and a summary
  ending in a run of terminators now keeps none rather than
  all-but-one. That is the shared helper working as designed (#465):
  hardening that belongs at both seams lives in one place precisely
  so the two cannot drift.
- **Two caps, because #274 split two jobs.** The **read** cap is the
  candidate pool — `POOL_MAX_SESSIONS = 10` sessions ×
  `POOL_EVENTS_PER_SESSION = 5` events (`memory_ranking.py`), the
  caps #273's tool already used. The **prompt** cap is
  `_RECALL_TOKEN_BUDGET = 400` tokens (`recall.py`), estimated at
  `len(text) // 4` over an *upper bound* of each fragment's rendered
  length, so the block never exceeds it. Ranking needs a pool wider
  than the prompt, which is why one pair of constants can no longer
  do both. `_RECALL_EVENT_TEXT_TRUNCATE = 120` chars per quoted turn
  is unchanged, and truncation still runs **before** defusal so the
  fixpoint loop never sees an uncapped turn.
  400 tokens is #227's own measurement of the block this replaces,
  kept as the regression baseline: "more relevant" must never become
  "more". Worst case is now *below* the pre-#274 3 024 chars, since
  the old caps could render up to 20 bullets and the budget cannot.
- **Current chat excluded — at rank time, not fetch time.** PR #73
  and #245's head summary already feed this chat to the model, so
  quoting it is a double-feed. Applying the exclusion after the fetch
  is what makes the pool chat-independent, which is what makes the
  cache below shareable.
- **5-turn cache — keyed by `actor_id` alone**, module-level,
  cold-start invalidates. It holds the **pool**; the **ranking** runs
  every turn and is deliberately *not* cached with it, or the hook
  would be relevant to whatever was said up to five turns ago. The
  pre-#274 key was `(actor_id, chat_id)`, correct only while the
  fetch itself excluded the current chat.
- **Kill-switch** — `CHANNEL_RECALL_ENABLED=0` short-circuits.
- **`RecallEmpty`** — a subset counter of `RecallSuccesses` (like
  `BedrockThrottles` under `BedrockErrors`), emitted alongside it so
  the success counter stays a complete denominator and
  `RecallEmpty / RecallSuccesses` reads as the gate's hit rate.
  Without it "relevance working" and "recall broken" are the same
  datapoint — the blind spot #227 had to be reopened to see through.
  Not yet on the `/api/admin/metrics/*` allowlist, so it is not on the
  dashboard.
- **`RecallForgeryDefused`** (#558) — one increment per turn in which
  the formatter had to neutralise forged structure, however many
  markers that turn carried. This seam is the single place
  attacker-influenceable content meets the system prompt, and #465 /
  #526 / #534 / #544 all hardened it while emitting nothing, so "is
  anyone actually trying this?" had no answer. **Counter only, by
  product decision**: a log line here is a flooding vector (an
  attacker who controls the input controls the log volume) and
  per-marker counting is the same problem in a metric, so the counter
  answers *how often* and deliberately never *what* — not even the
  marker kind, which is attacker-selected. Dimension-free like every
  other `record_*`. **On the admin allowlist and the dashboard
  ("Forgeries defused") in the same change**, which is the #551
  lesson: a counter that is emitted but not allowlisted is invisible.
  `preview_addendum` does not count — it computes a block without
  firing a real turn.
- **`GET /api/_debug/recall/inspect` takes a `user_message`** (#227,
  extended by #274). Selection is a function of the turn, so a preview
  without one reports an empty block — the honest answer, and what a
  live turn with an empty message would inject. Pass a phrase to see
  what a given turn would actually recall.
- **History**: Phase 7d implemented this via `RetrieveMemoryRecords`
  + `SemanticMemoryStrategy`. The strategy's async ingestion lag
  (hours in real use) made recall empty for too long, so 8a pivoted
  to raw-event reads and #274 added relevance on top of them. The
  strategy is no longer attached to new memories.

### Memory tools — `remember` / `recall` (#273)

Agent-driven persistent memory: two native Strands `@tool`s
(`src/channel/agents/tools/memory_tools.py`) that let the model
*choose* what to persist and when to search, complementing the
always-on `AgentCoreRecallHook`. Both are thin wrappers over the
already-wired AgentCore plumbing — **no parallel memory system, no new
infra**.

- **`remember(content, tags=None)`** → the same `CreateEvent` path as
  `AgentCoreMemoryHook`, writing a note-shaped `ASSISTANT` event
  tagged `[remember]` (parallels the `[meta]` convention). `tags` are
  encoded inline as `[tags: a, b]` (AgentCore's conversational payload
  has no native tag field), which also makes them keyword-searchable
  by `recall`.
- **`recall(query)`** → the same `ListSessions` + `ListEvents` reads as
  `AgentCoreRecallHook`, flattened and keyword/recency-ranked, returned
  as **tool-result text**. **Known v1 limitation:** the
  `SemanticMemoryStrategy` was retired in Phase 8a, so this is
  keyword/recency over the actor's own events, not vector search — the
  model does the final relevance judgment. A semantic index is a v2
  optimization.
- **Bound per-request via `build_memory_tools(memory_id, actor_id,
  session_id)`** — a factory closure, because the stateless
  module-level `@tool` pattern (`clock` / `web_search`) can't carry
  `memory_id` / `actor_id` / `session_id`. Appended to the tools list
  **inside `build_agent`** (not `chats._build_tool_registry`) where
  that context exists. Scoping reuses `actorId =
  derive_actor_id(jwt.sub)` — follows, does not pre-empt, the future
  `{workspace_id}/{user_id}` scheme.
- **Kill-switch** — `CHANNEL_MEMORY_TOOLS_ENABLED` (default `"1"`, same
  memory-family convention as `CHANNEL_RECALL_ENABLED` /
  `CHANNEL_AUTO_TITLE_ENABLED`). `"0"` removes both tools.
- **Coexists with the recall hook** — #274 resolved the hook's fate as
  "relevance-gate it, keep it always-on", so both stay. The tool's
  output lands in the *tool-result* register, the hook's in the
  *system prompt* — different registers, so overlap is bounded — and
  since #274 they share one retrieval primitive
  (`agents/memory_ranking.py`), differing only in `pad`. See §Recall.
- **Trust posture (#273 / #299)** — own-data only (token-scoped, not
  the cross-owner Hive pool) delivered in the **data register**, never
  spliced into the system-prompt instruction register (that's the
  recall hook's seam, which #299/#95 flag). This is what keeps #273 v1
  off the confused-deputy surface #299 guards.
- **`_format_remember_text` has two writers since #478** — the tool, and
  `PATCH /api/memory/records/{id}`, which re-formats a corrected note
  through the same helper so a correction is byte-shaped exactly like an
  originally-written note. Not tidiness: `memory_records.classify_kind`
  keys off the `[remember]` prefix and `recall` matches tags out of the
  inline `[tags: a, b]` encoding, so a second formatter would silently
  reclassify a corrected note as an ordinary conversation turn — and
  therefore as uneditable — and lose its tags. Same reason
  `_REMEMBER_PREFIX` is imported rather than re-spelled.
- **Metrics (#400)** — `remember` emits `record_memory_tool_write_outcome`
  (`MemoryToolWriteSuccesses` / `MemoryToolWriteFailures`); `recall` emits
  `record_memory_tool_recall_outcome` (`MemoryToolRecallSuccesses` /
  `MemoryToolRecallFailures`). These are **deliberately separate** from the
  hook counters (`MemoryWriteSuccesses` / `RecallSuccesses`) so the admin
  dashboard's hook-health signal stays isolated from agent-driven tool
  usage — separate counters rather than a `source=hook|tool` dimension,
  preserving the no-per-actor/per-session cardinality rule. Both are on the
  admin metrics allowlist (`src/channel/api/admin.py`) and surfaced by the
  dashboard's "Tool saves" / "Tool recall" tiles
  (`ui/src/app/admin/Dashboard.jsx`). v1 (#273) reused the hook counters;
  #400 split them. The chassis telemetry hook additionally records
  `[meta] used remember` / `[meta] used recall` events per invocation as
  normal.

### Auto-titling (Phase 7d)

- After the first assistant `done` event lands (and
  `chat.message_count == 0` at function entry), `_stream_bedrock_reply`
  invokes a small Haiku Strands `Agent` (from `build_titler_agent()`)
  with NO memory hooks and `max_tokens=20`.
- Persists the title via `storage.patch_chat`, then emits
  `sse_title_suggested(chat_id, title)` SSE frame before stream close.
  The SPA's `useChatStream` forwards via `onTitleSuggested` to
  `ChatsContext.renameChatLocal`.
- **Kill-switch** — `CHANNEL_AUTO_TITLE_ENABLED=0` skips the titler
  block. Default `"1"`.
- **Model override** — `CHANNEL_TITLER_MODEL` (default `claude-haiku-4-5`).

### Follow-up suggestions (#156, #469)

Chips of related prompts under the last assistant turn, generated by a
one-shot Agent in the same post-stream slot as the titler.

- **Two independent gates, both must allow it.**
  `CHANNEL_FOLLOWUPS_ENABLED` (default `"1"`) is the global
  kill-switch; the per-user `suggest_followups` pref (default `True`,
  in the `PREFS` row, surfaced on `/app/customize`) is the narrower
  second gate. `chats.py` reads the pref at stream start and skips
  **the model invocation itself** when either gate is off — the pref
  saves a Bedrock call per turn, it does not merely hide output.
  Reached by BOTH `POST /{chat_id}/messages` and
  `POST /{chat_id}/regenerate`, since both share
  `_stream_bedrock_reply`.
- **The SPA gates the render too** (`Conversation.jsx`), which is not
  redundant: `useChannelPrefs` PUTs pref changes to `/api/me/prefs`
  fire-and-forget with failures swallowed, and until #295 lands the SPA
  never refreshes its 1h access token — so a PUT on an expired token
  401s silently and the server's copy of the pref goes stale. The
  client gate makes the toggle take effect locally regardless.
- **Suggestions are never persisted** — they live only in the SSE
  `follow_ups_suggested` frame and the SPA's in-memory turn state, so
  they do not survive a reload and never reach AgentCore Memory.

## Long-chat context: token budget + rolling head summary (#245)

How much of the *current* chat the model actually sees. Distinct from
recall (which covers *other* chats and deliberately excludes this one)
and from `SummarizingConversationManager` (which compresses inside the
window this section decides).

- **The window is a token budget, not a turn count.**
  `_HISTORY_TOKEN_BUDGET = 64_000` in `src/channel/api/chats.py`
  replaced the old `_HISTORY_TURNS_LIMIT = 100`. Messages load
  newest-first until the budget is spent, with a hard row cap of
  `_HISTORY_MAX_MESSAGES = 500`. At least one message always survives.
  The per-message estimate is `len(text) // 4` — deliberately crude,
  because it only gates *loading*; `use_native_token_count=True` and
  the proactive-compression threshold work on accurate counts
  downstream. Don't add a CountTokens call at this layer.
  **Why:** the fixed count was measurably wrong — a live 312-message
  chat fed the model 100 messages and silently dropped 212 of them
  (#227), which is the "loses the thread mid-chat" symptom. ADR-0009
  makes the envelope, not a turn count, the unit.
- **Truncation is no longer silent.** A slid window emits a
  `history_window_truncated` INFO line and the `HistoryWindowTruncated`
  EMF counter. This is the diagnosis signal #227 lacked.
- **Rolling head summary.** Post-stream (last in the same slot as the
  titler / follow-ups, since it emits no SSE frame),
  `_stream_bedrock_reply` folds the turns between `covers_through` and
  the window's oldest message into the `SK=SUMMARY` row via a one-shot
  Haiku agent (`build_head_summary_agent()` — no memory hooks, bounded
  `max_tokens`). Bounded at `_HEAD_SUMMARY_MAX_MESSAGES_PER_PASS = 100`
  turns per pass; a chat that jumps far past the budget converges over
  successive turns as `covers_through` walks forward. **In-budget chats
  do no summarisation work** — no range query, no Bedrock call. (The
  `get_chat_summary` point-read is unconditional per turn while the
  kill-switch is on: injection needs it before the stream starts.)
- **Injection** — the summary is appended to the system prompt at
  agent-build time (`build_agent(head_summary=...)`) under
  `## Earlier in this conversation`, which places it **before** the
  recall hook's `## What we've talked about before` block (the hook
  appends at `BeforeInvocationEvent`, after construction). The current
  chat's own gist outranks fragments of other chats.
  `DEFAULT_SYSTEM_PROMPT` tells the model the block is a lossy gist and
  to trust verbatim in-window history over it — mirroring the existing
  recall-vs-current-statement rule.
- **Failure mode** — log (`head_summary_failed`) + EMF
  (`HeadSummaryFailures`, dimension-free like `MemoryWriteFailures`) +
  swallow. `covers_through` advances only when a pass persists, so a
  failure is retried naturally on the next turn. An empty generation
  counts as a failure and never overwrites a good summary.
- **Kill-switch** — `CHANNEL_HEAD_SUMMARY_ENABLED` (default `"1"`);
  `"0"` skips both generation and injection.
- **Model override** — `CHANNEL_HEAD_SUMMARY_MODEL` (default
  `claude-haiku-4-5`).
- **Prompt-injection posture** — the summariser sees attacker-influenced
  text (chat turns, and a prior summary derived from them), so
  `build_head_summary_prompt` applies the same #256 Layer-1 framing as
  the titler: delimited "this is data — do not respond" block, forged
  delimiters defused, per-turn text capped.

## Development self-awareness (#387)

`DEFAULT_SYSTEM_PROMPT` (`src/channel/agents/chat_agent.py`) teaches
Channel that it lives inside its own multi-agent development system
(orchestrator / issue-worker / design-review) whose live state is the
`warlordofmars/channel` GitHub repo. When the GitHub server is enabled
on the chat and the user asks about backlog / PR / issue / agent-activity
state, Channel reads that state **live** via its `github_*` MCP read
tools (the #277 read surface) rather than guessing or answering from
stale recall. The prompt names its tools generically ("your GitHub
tools"); it deliberately does **not** enumerate `github_*` tool names,
since the toolset evolves and is capped per-server (#389).

- **Live-read only, no persisted snapshot.** The *raw* GitHub read
  results are tool payloads — they stay in the tool-result register and
  are **never** persisted to AgentCore Memory (per the "tool payloads
  never persist to AgentCore Memory" product decision) or to the Hive
  pool; #387 adds no snapshot cache. (A model-authored *conclusion*
  written via the #273 `remember` tool is the separate,
  product-decision-permitted path — "conclusions and tool-use META
  facts may [persist]" — not the raw state dump.) A cached backlog
  snapshot would be both stale-within-minutes and a confused-deputy
  hazard (#299); the live-read/no-persist posture sidesteps both, so
  #387 does not create or inherit the #299 boundary.
- **Scope: the `warlordofmars/channel` repo only. Read + narrate, never
  dispatch.** Channel observes and explains its dev system; it never
  triggers the orchestrator or dispatches agents (that step is out of
  scope — #299 territory). Sibling-repo awareness is #286 / #397, not
  here. No bespoke tool wraps `github_*` — the composition is
  prompt-level (per "don't build a parallel tool-calling shim").
- **#393 ↔ #387 seam.** #393 stores *what each agent IS* (distilled
  agent-contract summaries in AgentCore own-data, surfaced by recall);
  #387 reads *what the system is DOING now* (live GitHub state) and
  narrates it through that identity knowledge. #387 ships independently
  of #393 (falling back to the `.claude/agents/` files) and gets richer
  when #393 lands.

## Observability (#111)

Every EMF counter lives in `src/channel/metrics.py` under namespace
`Channel`. **Go through a named `record_*` helper, never a raw
`emit_metric` call** — the helpers are where the no-dimensions rule is
enforced, pinned by `_signature_locks_out_dimensions` tests.

### Request SLIs

`api/main.py`'s `_log_requests` middleware both logs and meters every
request (one middleware, one clock — a second one would time the request
twice for no new signal). It emits `RequestCount`, `RequestLatencyMs`,
and `Request4xxCount` / `Request5xxCount` via `record_request_outcome`.

- **`_log_requests` is registered LAST on purpose**, which makes it the
  *outermost* user middleware (Starlette runs the most recently added
  wrapper first). From out there it observes every response the app
  produces — including `_verify_origin_secret`'s 403, which an inner
  layer never sees.
- **Unhandled exceptions are metered as a synthetic 500, then re-raised.**
  `ServerErrorMiddleware` — which turns an escaped exception into the 500
  the client receives — sits outside the *user* middleware stack
  entirely, so without the explicit `try/except` in `_log_requests` the
  most alarm-worthy failure class (a route raising) would produce neither
  a log line nor a `Request5xxCount` datapoint, and `ApiRequestErrorRate`
  would stay flat through a real outage. The catch is `except Exception`,
  not `BaseException`, so a client disconnect (`CancelledError`) is never
  miscounted as a 500.

- **`duration_ms` is time to response *start*, not last byte.** Starlette's
  `BaseHTTPMiddleware` returns from `call_next` once `http.response.start`
  arrives, so an SSE chat turn contributes its time-to-first-byte, not its
  multi-minute stream duration. That is what makes one service-wide p99
  latency alarm meaningful on a service whose slowest route streams by
  design.
- **`Route` is the only dimension the module permits**, and only because
  it is a build-time-bounded enum: the middleware resolves the matched
  FastAPI route's *template* (`/api/chats/{chat_id}`) from
  `request.scope["route"]`, never `request.url.path`, and collapses
  unmatched requests into the single `other` bucket. Every metric is ALSO
  emitted under the aggregate `{Environment}` dimension set — that is the
  one CDK alarms and `/api/admin/metrics/*` read, since CloudWatch matches
  a metric only on an exact dimension set.
- **`CHANNEL_REQUEST_ROUTE_DIMENSION_ENABLED`** (default `"1"`) kills the
  per-`Route` breakdown without touching the aggregate. Flip it to `"0"`
  if the custom-metric bill outgrows the drill-down — CloudWatch Logs
  Insights answers the same question from the structured request log lines
  for free (the `Channel/{env}/api-latency` saved query).
- **`client_id`** is set by `require_mgmt_user`, which publishes the
  caller's `fingerprint_id(jwt.sub)` digest (never the raw sub — it is an
  email) two ways: the ContextVar for log lines emitted *inside* the
  request, and `request.state` for the middleware's completion line.
  `BaseHTTPMiddleware` runs the app in its own task, so a ContextVar set
  inside the request does not propagate back out — hence both.

### Bedrock SLIs

`_stream_bedrock_reply` emits one `record_bedrock_turn` per turn:
`BedrockLatencyMs`, `BedrockTokensIn`, `BedrockTokensOut`, plus
`BedrockErrors` and `BedrockThrottles` on failure. Exactly one
`BedrockLatencyMs` datapoint per turn, so its **`SampleCount` statistic is
the turn count** — the CDK error-rate alarm uses it as the denominator
rather than paying for a separate counter. `error_code` is a branch
selector, not a dimension, so the `_STREAM_ERROR_MAP` code set can grow
without multiplying metrics; the per-code breakdown stays in the
`chat_stream_failed` log line. A client disconnect re-raises before this
point and is deliberately not counted as a Bedrock error.

### Refresh-token SLIs (#294)

`POST /auth/refresh` emits one `record_refresh_outcome` per request that
reaches the route — including the ones rejected before a token is read
(missing CSRF header, no credential, rate-limited). That makes
`RefreshSuccess` + `RefreshFailure` a complete denominator. Two subset
counters ride alongside a failure, the same way `BedrockThrottles` is a
subset of `BedrockErrors`:

- **`RefreshReuseDetected`** — the RFC 9700 §4.14.2 breach signal (a
  rotated token was re-presented, so the device family was revoked). The
  one counter here worth alarming on; it is kept out of the general
  failure counter so a routine expiry can't drown it. **Alarmed since
  #496** — `Channel-{env}-RefreshReuseDetected`, on the same
  `AlarmTopic` as every other alarm, so it inherits #537's confirmed-
  subscriber gate on prod and #537's accepted dev silence everywhere
  else.
  Its thresholds are the only ones in `channel_stack.py` that are not a
  rate: `> 0` over **one** 5-minute period, one datapoint. Every other
  alarm there watches a percentage or waits for two consecutive periods,
  because one 5xx is noise; a single replayed credential is the whole
  event, so there is nothing to tune. `NOT_BREACHING` is correct here
  despite being what sank the three #111 alarms — those masked names
  nothing could emit, whereas this metric is sparse *by design* and its
  emitting path is pinned live from both ends
  (`test_every_channel_namespace_alarm_references_an_emitted_metric` for
  the name, `tests/unit/test_auth_refresh.py` for the branch). The
  alternatives are worse: `BREACHING` alarms permanently on an idle
  service, `MISSING` parks it in INSUFFICIENT_DATA between events —
  indistinguishable from a broken alarm — and neither returns to OK, so
  a *second* theft would be swallowed by a latched state. Response
  runbook: `docs-site/ops/alarms.md`.
- **`RefreshRateLimited`** — the limiter shed a request. Without it the
  limiter is invisible and "did my rate limit just sign everyone out?"
  has no answer, which is what makes the ceiling tunable from evidence.

`reason` is a branch selector, not a dimension: the route forwards the
full `RefreshConsumeOutcome` taxonomy and `metrics.py` decides which
values earn a subset counter, so the taxonomy can grow without
multiplying series. Dimensions are `{Environment}` only — this endpoint's
obvious dimension candidates (`user_id`, `device_id`, client IP) are
precisely the unbounded ones, and one of them is PII.

**None of the four are on the `/api/admin/metrics/*` allowlist, and #496
decided to keep it that way.** Allowlisting alone buys nothing visible:
the summary endpoint would return the key and no tile would read it,
which is exactly the fetchable-but-invisible state #551 existed to fix,
and the timeseries route only ever charts the two names hardcoded in
`Dashboard.jsx`. Making it visible means a tile, and a breach indicator
is a poor fit for a browse surface — its baseline is zero, nobody
discovers a theft by browsing, and a permanently-zero tile beside the
health rates teaches the eye to skip it. The alarm above is the control;
CloudWatch and the `auth.refresh rejected` log lines are the triage
surface. Reversible: if prod operations later want the count in-app, the
change is allowlist **and** tile in one PR (the #558 shape), never half
of it. Note the cost either way — the summary endpoint queries every
allowlisted name once per rollup window, three windows per dashboard
load, whether or not anyone reads that number.

### CSP: still Report-Only, and what it takes to flip (#196, #598)

CloudFront serves **`Content-Security-Policy-Report-Only`** — never the
enforcing header. `_build_csp_header` (`infra/stacks/channel_stack.py`)
composes the policy; `src/channel/api/csp.py` receives the reports and
emits `CSPViolations`.

**Two separate failures were live here, and the second hid the first.**

1. **The reporting pipeline delivered nothing, ever — and `report-to` was
   the cause.** The policy ended `report-uri /api/csp-report; report-to
   default;`. No `Reporting-Endpoints` (or legacy `Report-To`) header was
   served, so the group `report-to` named did not exist; and **Chromium
   suppresses `report-uri` whenever a `report-to` is present**, so the
   broken transport disabled the working one. Measured on deployed dev: a
   scripted Chromium drive over 21 surfaces produced **~3 500**
   browser-side violations and **zero** `CSPViolations` datapoints — the
   metric did not exist in the namespace at all — while one hand-rolled
   `curl` POST to the same endpoint produced it within a minute. The
   endpoint and the metric were healthy the whole time.

   Serving one violating page to Chromium under five header combos
   (headless *and* headed, 75s delivery window, reports counted
   server-side): `report-uri` alone delivers; `report-to` delivers
   nothing whether its group is declared via `Reporting-Endpoints`,
   declared via legacy `Report-To`, or left dangling; and the two
   together deliver nothing. Declaring the group was tried first and
   deployed to the live `jc` stack over HTTPS — still zero. **So #598
   dropped `report-to` rather than declaring it**;
   `test_csp_carries_report_uri_and_no_report_to` guards against a
   well-meant "modernise the deprecated directive" change. Re-adding it
   needs evidence that delivery works, not a deprecation notice.

   **Corollary — an empty `CSPViolations` is not evidence of a clean
   policy.** Read violations from the browser
   (`securitypolicyviolation` DOM events fire identically in Report-Only,
   with `disposition: "report"`), not only from the metric.
2. **The policy blocked real traffic.** Three of the four measured
   violation classes are now allowlisted by exact source, one host or
   scheme each: `font-src` → `fonts.gstatic.com`, `style-src` →
   `fonts.googleapis.com` (both from the Google Fonts `@import` in
   `ui/src/styles/channel.css` and the VitePress theme), and `img-src` →
   `blob:` (the `useAssetContent` object-URL render path for generated
   and code-exec images).

**The flip is blocked on one remaining class: `script-src-elem` /
`inline`**, with three independent sources, none narrowable from
`infra/`:

- `ui/index.html` — GA4 consent gate + theme pre-paint. The GA block
  embeds a build-substituted measurement id, so its hash differs per
  environment and CDK cannot know it at synth time. Fix: externalise both.
- the VitePress docs pages — three generated scripts per page, one
  embedding per-page content hashes (`__VP_HASH_MAP__`). No static hash
  list survives a docs edit and VitePress has no nonce hook, so `/docs*`
  needs its own response-headers policy.
- `auth/mgmt_auth.py`'s login-completion page — an inline script whose
  body **is** the freshly minted JWT, so it is unhashable by
  construction. Enforcing `script-src 'self'` breaks sign-in outright.
  This one wants a human design call, not an agent rewrite of the token
  handoff.

Everything else measured clean across ~3 500 events: no `connect-src`
violation (including the presigned S3 PUT), no `'unsafe-eval'`
requirement (mermaid renders without it), no `form-action` / `base-uri` /
`frame-ancestors` hits.
`test_csp_is_still_report_only_until_inline_scripts_are_removed` pins the
Report-Only state so it stays a decision rather than drift — delete it
and assert the inverse when the inline class is closed.

### Alarms must reference metrics we emit

`tests/unit/test_channel_stack.py::test_every_channel_namespace_alarm_references_an_emitted_metric`
asserts every `Channel`-namespace alarm watches a name `metrics.py` (or
`csp.py`) actually publishes. Three alarms previously watched names
nothing ever emitted (`ToolErrors`, `StorageLatencyMs`,
`TokenValidationFailures`); with `treat_missing_data=NOT_BREACHING` they
sat permanently green, advertising coverage that did not exist. Adding an
alarm for a metric you have not wired up now fails at `inv pre-push`.

**The converse is not mechanically enforced** — a security-relevant
counter that no alarm references still ships silently, which is how
`RefreshReuseDetected` went unwatched from #294 to #496. That one is now
pinned by name in `tests/unit/test_channel_stack.py`. A general
must-be-alarmed registry in `metrics.py` is the right long-term shape and
was deliberately not invented in #496: it needs a design pass over which
counters qualify (`CSPViolations` and `RecallForgeryDefused` are both
plausible and both currently unalarmed), and half a taxonomy is worse
than none.

**`infra/` sits outside both the mypy gate and the coverage source**
(`mypy src/channel`, `coverage source = ["src/channel"]` — #588), so CI
does **not** catch a type error or an uncovered branch in CDK code. When
touching `infra/`, run those checks by hand and say so; `uv run inv synth`
plus the `tests/unit/test_channel_stack.py` template assertions are the
only automatic signal there.

## Management UI

- React SPA (Vite), runs on port 5173 in dev
- Marketing routes at `/`, app routes at `/app/*`
- Communicates with FastAPI management API on port 8001
- Auth: Google OAuth via `/auth/login`; session stored in localStorage as `channel_mgmt_token`
- Web SPA AND Electron desktop app ship from the same `ui/` SPA source. The
  desktop wrapper lives in `desktop/` (Electron main + preload) and bundles
  the SPA build. See `## Desktop app` below.

## Desktop app

Electron wrapper around the SPA. Built from `desktop/` with its own
`package.json` (separate from `ui/` so the renderer's bundle can't import
`electron` at build time).

### Layout

- `desktop/main/` — Node main-process modules (protocol handler, window
  factory, IPC registry, OAuth loopback, `safeStorage` token store)
- `desktop/preload/` — sandboxed bridge exposing `window.channelDesktop`
- `desktop/test/` — vitest with `environment: "node"`; 100% coverage gate
- `desktop/dist-main/`, `desktop/dist-renderer/`, `desktop/release/` —
  build outputs, all gitignored

### Dev workflow

```bash
uv run inv desktop-dev
```

Spawns DynamoDB Local + FastAPI + Vite + Electron in parallel; Electron
points at `http://localhost:5173` and uses `http://localhost:8001` as the
OAuth base. Ctrl-C tears everything down.

### Build

```bash
uv run inv desktop-build --platform current             # local build
uv run inv desktop-build --platform mac|win|linux       # explicit
uv run inv desktop-build --api-base https://dev.example # override API
```

Outputs unsigned artifacts under `desktop/release/`. Signing and
auto-update arrive in sub-project B.

### OAuth flow (Electron-specific)

The SPA's redirect-to-localStorage OAuth flow doesn't work from an
Electron renderer (Google rejects embedded BrowserWindows). The desktop
app uses external-browser + loopback instead:

1. Renderer calls `window.channelDesktop.login()` via the preload IPC bridge.
2. Main process picks a kernel-assigned port on 127.0.0.1, starts a tiny
   HTTP server with one route (`GET /callback`), and opens the user's
   default browser at:
   ```
   https://<api-host>/auth/login?desktop_callback=http://127.0.0.1:<port>/callback&state=<S>
   ```
3. FastAPI's `/auth/login` validates `desktop_callback` is a loopback URL
   and stores it (along with the caller-supplied `state`) in the
   `MGMT_STATE` DynamoDB record.
4. Google → `/auth/callback` exchanges the code, mints the mgmt JWT plus
   the session's first refresh token (#292), and redirects to the
   loopback URL with `?token=&refresh_token=&state=`.
5. The main process verifies state (timing-safe), hands
   `{token, refreshToken}` to the renderer via IPC, closes the loopback
   server, and serves the browser a "you can close this window" HTML
   page. The renderer stores the access token in localStorage and the
   refresh token in the OS keychain (#297, below).

In `inv desktop-dev`, the dev FastAPI runs with **both**
`CHANNEL_BYPASS_GOOGLE_AUTH=1` and `CHANNEL_DESKTOP_DEV_EMAIL`
(`dev@channel.local`). When both are set, `/auth/login` still validates
`desktop_callback` + `state` as in step 3, but then skips the `MGMT_STATE`
write and the whole of step 4: it mints a synthetic mgmt JWT for that
address and redirects straight back to the loopback with `?token=&state=`,
so local desktop iteration never touches Google or DynamoDB. Step 5 is
unchanged.

The dev-email gate is load-bearing. Every deployed non-prod stack sets
`CHANNEL_BYPASS_GOOGLE_AUTH=1` (for the `?test_email=` e2e shortcut) but
deliberately never sets `CHANNEL_DESKTOP_DEV_EMAIL`, so real desktop
sign-in on deployed dev routes through Google like any other browser flow.
Gating the short-circuit on the bypass flag alone would silently
auto-log-in every deployed-dev desktop user as the placeholder account.

### Token persistence + refresh transport (#297)

**The desktop refresh token lives in the OS keychain, never in
localStorage.** Electron cannot use the web flow's `channel_refresh`
HttpOnly cookie, so without this the desktop app had no refresh
credential at all and hard-expired at every 1h access-token deadline —
visible as the window blanking, flashing unstyled HTML, and stealing
focus roughly hourly.

- **`desktop/main/token-storage.js`** wraps `safeStorage` over
  `userData/auth.bin`, written `0600`. File format is one tag byte then
  the payload: `0x01` + ciphertext, or `0x00` + UTF-8 JSON, with any
  other leading byte refused (warn + `null`) rather than guessed at as
  plaintext. The tag is load-bearing — `isEncryptionAvailable()`
  describes the *machine*, not the file, so a reader cannot infer the
  payload's form from its own environment. It also makes the clear-text
  → encrypted upgrade free: `write` re-decides every call, and desktop
  rotates hourly.
- **`isEncryptionAvailable() === false`** (Linux with no libsecret
  provider) falls back to clear text with a loud `console.warn` naming
  the path. Refusing to persist instead would restore the hourly
  sign-out — the exact bug this fixes — and the file is `0600` either
  way. Both branches are covered by
  `desktop/test/token-storage.test.js`.
- **`read()` answers `null` for every unusable state** (absent,
  truncated, undecryptable, not JSON, valid JSON that isn't an object):
  they all mean "sign in again". **`write()` deliberately propagates**
  I/O errors — its caller has just been handed a rotated token whose
  predecessor is already dead server-side.
- **IPC**: three channels on the fixed `CHANNELS` allowlist in
  `main/ipc.js` — `desktop:token-read` / `-write` / `-clear` — exposed
  as `window.channelDesktop.tokenStorage = {read, write, clear}`. No
  path, key or namespace argument, so what the renderer can reach is a
  property of `preload/index.js` rather than of anything it passes.
  Inherits both the `event.sender.id` guard in `registerIpc` and the
  #484 origin guard in `installBridge` — a foreign origin gets no
  bridge at all, so it gets no `tokenStorage`.
- **The SPA seam is `lib/auth.js`'s `readRefreshToken` /
  `saveRefreshToken`**, both no-ops in a browser, both non-throwing.
  `api.js`'s `performRefresh` sends `{"refresh_token": ...}` in the
  body when the keychain has one and takes the bodyless cookie path
  when it doesn't — the branch is "is there a token to send", not a
  desktop feature test, so a pre-#297 or bypass session degrades
  correctly. It persists the **rotated successor before** the access
  token, since `saveSession` throws on a malformed token and the
  predecessor is already dead by then. **A failed write clears the file
  too**: what survives a failed write is the spent predecessor, and
  re-presenting that trips #290's reuse detection and revokes the whole
  device family (at login it may even be a different account's token on
  a shared machine). `clearSession()` deletes the keychain file as well
  as the localStorage keys.
- **`login()` resolves `{token, refreshToken}`**, not a bare token
  string: `main/auth.js` reads `refresh_token` off the loopback
  redirect (#292) and `Login.jsx` persists both. `refreshToken` is `""`
  when the server minted no family (fail-soft mint, or the
  desktop-dev / `?test_email=` bypasses, which mint none by design).
- **Known gap — sign-out does not revoke the family server-side.**
  `api.logout()` sends `credentials: "include"`, which carries nothing
  on desktop, and it deliberately reads state synchronously so
  `Sidebar.signOut` can navigate in the same tick (see §Silent
  refresh). The local credential *is* deleted. This is unchanged from
  before #297 — a desktop login has always left its family live until
  the 30-day ceiling — but it is now a credential the client actually
  held. Closing it means either letting the refresh token alone
  authorise `/auth/logout` or making sign-out await the keychain read.

### Navigation boundary (#472)

**The app window never leaves the app's own origin, and the
`window.channelDesktop` bridge never attaches anywhere else.** Both
halves live in `desktop/main/window.js` + `desktop/preload/index.js`.

- **The app origin** is `${protocol}//${host}` of the URL the window
  loads: `app://-` packaged, `http://localhost:5173` under
  `inv desktop-dev`. Computed by `originOf()` — deliberately **not**
  `URL.origin`, which returns the string `"null"` for any non-special
  scheme in Node and would therefore collapse `app://-` and every other
  custom-scheme URL into one bucket.
- **`will-navigate` / `will-redirect`** `preventDefault()` anything
  off-origin and hand it to the system browser. Neither fires for the
  main process's own `loadURL`, nor for `history.pushState`, so the
  initial load and React Router are untouched.
- **`setWindowOpenHandler`** always returns `{ action: "deny" }` —
  `target="_blank"` and `window.open` (the MCP OAuth starts in
  `AddMCPServerModal` / `FeaturedMCPServers` / `Customize`) open in the
  system browser instead of an Electron window.
- **Only `http:` / `https:` may reach `shell.openExternal` *on a
  renderer-supplied URL*.** `shell.openExternal` delegates to the OS
  handler, so passing `file:`, `javascript:`, `smb:` or a custom scheme
  through would trade the stranded-window bug for a launch-anything
  bug. Allowlist, never denylist. Everything the guards hand over goes
  via `openExternalIfSafe`, which is the only path to
  `shell.openExternal` in `window.js`. The one call site *outside* that
  funnel is `auth.js`, which builds its URL in the main process from
  `CHANNEL_API_BASE` and never touches renderer input — if you add a
  second such call site, either route it through `openExternalIfSafe`
  or be equally sure the URL can't be attacker-influenced.
- **The preload fails closed.** `window.js` passes the one permitted
  origin via `webPreferences.additionalArguments`, which lands in the
  renderer's `process.argv`; the preload exposes the bridge only when
  `location.origin` matches. No flag, *more than one* flag, an origin
  mismatch, or an opaque `"null"` origin all yield no bridge. This is
  defence in depth — the navigation guards are the primary control.
  (`additionalArguments` is preferred over `process.env`, which a
  sandboxed preload *can* read, because it is scoped per window and
  keeps the origin computed once, next to the `loadURL` that
  establishes it.)
- **Artifact downloads are unaffected.** `triggerBlobDownload` in
  `ArtifactPanel.jsx` clicks a transient `<a download href="blob:…">`;
  Chromium routes that to the download manager without firing
  `will-navigate`, so the guard never sees it (verified against a live
  Electron). Don't add `blob:` to the `shell.openExternal` allowlist to
  "fix" a problem that doesn't exist — it would be a hole.
- **The OAuth loopback is unaffected.** `auth.js` calls
  `shell.openExternal` from the *main* process, which the guards never
  intercept, and the callback is served to the system browser by the
  loopback HTTP server — the app window never navigates during login.

### Why these decisions

The design and rationale live in
`docs/superpowers/specs/2026-05-30-electron-shell-oauth-design.md`.
Don't re-derive sub-project boundaries (A/B/C/D) here — cite the spec.

## Docs site

- VitePress with `base: "/docs/"` — served at `<domain>/docs/`
- CloudFront Function rewrites clean URLs (no extension → `.html`)
- Nav links injected via `nav-bar-content-after` layout slot as plain `<a>`
  elements (not Vue Router links) so Vue Router never intercepts
  marketing-site clicks
- Deployed to S3 prefix `docs/` alongside the React SPA in the same bucket
- `DeployUi` CDK construct uses `prune=False` — never delete docs assets
- `DeployDocs` depends on `DeployUi` so docs always win on final write order

## Testing

- pytest for all Python tests (unit, integration, e2e)
- DynamoDB Local (Docker) for integration tests
- Playwright for UI e2e tests
- Unit tests: no AWS deps, fully mocked
- Integration tests: run against DynamoDB Local
- **Integration runs are isolated from each other** — every pytest session
  provisions its own `channel-integration-<8 hex>` table and drops it at
  session end (`tests/integration/conftest.py`), so concurrent runs from
  parallel worktrees can't clobber one another's table, and a long-lived
  container can never serve stale schema. Set `CHANNEL_DYNAMO_PORT` to
  additionally get a private container — `inv dev` force-removes the shared
  one on startup, which would otherwise take an in-flight run's tables with
  it. `CHANNEL_INTEGRATION_TABLE_NAME` pins a fixed table name for
  debugging; never set it when runs may overlap (#466).
- E2e tests: run against deployed AWS dev environment
- **100% coverage required** — both Python (pytest-cov) and JS (vitest v8);
  CI fails below 100%
- **Gotcha: the local pre-push gate does NOT enforce JS coverage.**
  `inv test-frontend` (and thus `inv pre-push`) runs `npm test`
  (`vitest run`, no coverage), so a per-file branch/line gap passes
  locally but fails CI, which runs `npm run test:coverage`
  (`vitest run --coverage`) with the 100% v8 threshold. Before pushing a
  UI change, run `cd ui && npm run test:coverage` to match CI.
- Every new UI component needs a co-located `*.test.jsx` file

### E2e test conventions

- Use a unique tag per test run (e.g. `e2e-{timestamp}`) when creating test
  data, then filter by that tag to assert — avoids pagination issues from
  accumulated test data
- When selecting one element among many sharing a class, use Playwright
  `has_text=` (e.g. `page.locator(".docs-nav-link", has_text="Docs")`)
  to avoid strict-mode violations

## CI/CD (GitHub Actions)

`ci.yml` runs on every PR and push to `development` or `main`:

- Lint (ruff) + type check (mypy) + copyright headers
- Unit tests + integration tests (DynamoDB Local) + combined coverage report
- Frontend tests (vitest) + build; coverage uploaded to Codecov
- Docs site build
- Infra synth + Trivy IaC scan (CloudFormation SARIF → GitHub Security tab)
- Trivy dependency audit (SARIF → GitHub Security tab)
- On push to `development`: deploy to dev + smoke-test the dev API
  (`/health` curl; the two Phase 7c/7d e2e suites in `tests/e2e/`
  are not yet wired into CI — see backlog)
- On push to `main`: release + deploy to prod + back-merge to development

Other workflows:

- `deploy-dev.yml` — manual dev deploy via `workflow_dispatch`
- `security.yml` — scheduled security scans
- `backup-test.yml` — scheduled DynamoDB PITR restore validation

Deploy order: React SPA → docs site (docs depend on SPA deployment completing
first).

## Conventions

- Use uv for all dependency management — never pip or requirements.txt
- Management API on port 8001, UI on port 5173
- All infra in CDK (Python) under `infra/`
- All config via environment variables
- Never hardcode credentials or secrets
- AWS credentials in GitHub Actions via OIDC (no long-lived access keys)
- Pin third-party GitHub Actions to full commit SHAs, not mutable version tags
  (e.g. `uses: actions/checkout@<sha> # v4`); use
  `gh api repos/{owner}/{repo}/git/ref/tags/{tag}` to resolve SHAs

## Product decisions

Durable architectural choices that constrain future designs. Don't
re-derive these during design review — cite them.

- **Workspaces are the tenancy root** — any multi-tenancy feature
  consumes the workspace model. Don't invent a second tenancy axis
  (per-user, per-client-group, etc.) without explicit design review.
- **Billing deferred** — ship features free. Do not design tier
  abstractions, per-seat accounting, or billing gates until billing is
  an active constraint. Keep the concept out of data models for as long
  as possible.
- **Client-side LLM preferred** — features needing an LLM (extraction,
  classification, synthesis) use MCP Sampling. Don't add
  Bedrock / OpenAI dependencies when the MCP client can provide the model.
- **Shared-infra features ship full scope** — when two capabilities share
  ~80% of the infrastructure, ship them together in one release.
  Splitting a shared-infra pair doubles release cost for marginal benefit.
- **Agents swap tokens to switch context** — don't design tool APIs that
  take a `workspace_id` / `namespace` param on every call. Scope comes
  from the token claim; agents register a new DCR client per context and
  swap tokens to switch.
- **Chat scope is enforced via the chat-index ownership check** — every
  read/write of a chat goes through `_load_owned_chat(chat_id, jwt_sub)`
  in `src/channel/api/chats.py` which compares the chat row's `user_id`
  to the JWT `sub` claim. Mismatches return 404 (not 403) so chat
  existence isn't leaked. This replaces the pre-Strands
  `f"{jwt_sub}:{session_id}"` Bedrock sessionId namespacing — Strands'
  `BedrockModel` doesn't expose Bedrock's session machinery, so the
  cross-user guard happens at the API layer instead.
- **Tool payloads never persist to AgentCore Memory.** Conclusions and
  tool-use META facts may. The `[meta]`-prefixed synthetic ASSISTANT
  message is the canonical META-fact shape, written via the existing
  `CreateEvent` path from the `AfterToolCallEvent` hook. Codified by
  ADR-0009 (recall pool budget) and the existing drop in
  `src/channel/agents/memory.py:240` (`_payload_from_messages` strips
  `toolUse` / `toolResult` content blocks before serializing).
- **Cross-owner memory never reaches the instruction register.** Pooled
  or shared-memory content is delivered only via the tool-result
  register, never spliced into a prompt-assembly seam. Own-data is not
  thereby trusted — see ADR-0011; every seam but the
  `DEFAULT_SYSTEM_PROMPT` literal and the current user turn is
  `untrusted-data`, and trust class is a property of the seam assigned at
  prompt-assembly time, never a stored per-record attribute.
  Authorization is never a function of provenance: provenance is a
  display and audit input (#153, #479) only.
- **The code-exec sandbox has zero network egress.** The
  `CodeExecLambda` runs in a dedicated PRIVATE_ISOLATED VPC (no IGW,
  no NAT, no VPC endpoints) with a zero-egress security group; IAM
  remains the data-plane boundary. Don't add NAT, VPC endpoints, or
  egress rules to the sandbox without a design review — the isolation
  closes the prompt-injection → code-exec → exfiltration trifecta.
  Threat model: `docs/security/threat-model-code-exec.md` (#249).
- **Tool integrations use Strands' native `BedrockModel` + `MCPClient` +
  tool hooks.** Don't build a parallel tool-calling shim. Verified in
  Strands 1.41.0: `strands/types/tools.py` (`ToolUse` / `ToolResult`),
  `strands/models/bedrock.py` (Converse `toolConfig` build + tool-block
  translation + `stop_reason: "tool_use"`),
  `strands/event_loop/event_loop.py` (`_handle_tool_execution`),
  `strands/hooks/events.py` (`BeforeToolCallEvent` / `AfterToolCallEvent`),
  `strands/types/_events.py` (`ToolUseStreamEvent` / `ToolResultEvent` /
  `ToolStreamEvent` / `ToolCancelEvent` / `ToolInterruptEvent`),
  `strands/tools/mcp/mcp_client.py` (`MCPClient` is itself a
  `ToolProvider`).

## UI conventions

- **CSS-vars only** — token system in `ui/src/styles/channel.css` (OKLCH light + dark
  themes, radii, shadows, fonts). No Tailwind. Use `var(--canvas)`, `var(--ink)`,
  `var(--raised)`, `var(--accent)`, `var(--border)`, etc. Never hardcode colours.
- **Icons** — `Icon.jsx` provides the project's 24×24 stroke icon set; never use
  emojis as UI elements
- **Marketing image placeholders** — every marketing image is a `<ImageSlot
  name="<descriptive>" />` rendering a placeholder block tagged
  `data-image-slot="<name>"`. A future content pass swaps in real `<img>`
  elements by querying that attribute.
- **Marketing internal links** — `<Link>` from React Router (never plain
  `<a>` for in-app navigation). In-page anchors (`#features`, `#models`)
  stay as `<a>`.
- **jsdom colour normalisation** — in vitest, jsdom converts hex to
  `rgb(r, g, b)`; assert `"rgb(232, 160, 32)"` not `"#e8a020"`
- **Anonymous inline functions** — vitest v8 counts uncovered anonymous
  functions; extract or name handlers that must be tested (e.g. event
  listeners in `useEffect`)
- **`vi.useFakeTimers()`** — activate **before** `render(...)` when the
  timer is scheduled in the component's mount `useEffect` (the common
  case); activating
  after mount leaves the timer pinned to the real clock. Activate
  *after* the initial render only when the test needs real-clock
  progress for some setup phase (e.g. `waitFor` / `findBy*` polling on
  the real clock, or a mount-time helper that requires real-clock
  progress) before switching to fake timers for the timer-driven
  assertion. vitest 1.x's default `toFake` set excludes microtasks, so
  promise resolution is unaffected. Always pair with `vi.useRealTimers()`
  in a matching cleanup. See `.claude/skills/react-component/SKILL.md`
  §5.2 for the full pattern.
- **Chat-app popovers** — ModelPicker, AttachMenu, AccountPopover all follow
  the same `<div className="backdrop" />` + `<div className="pop" />` pattern.
  The backdrop captures outside-clicks to close the popover; the caller
  controls `open` state.
- **Modal dialogs** — all destructive confirms and edit-in-place dialogs
  use `Modal.jsx` (`ui/src/components/Modal.jsx`) for backdrop + Esc
  dismissal. Don't reinvent the modal shell.
- **User identity from JWT** — chat-app components that need the user's
  email or display name read the mgmt JWT via `readToken()` from
  `lib/auth.js` (never `localStorage.getItem` directly — the stored value
  is an envelope, and there is a legacy key to fall back to), then
  `parseToken`. Display name = the `display_name` claim, falling back to
  the email's local-part.

## Copyright headers

All source files must carry a copyright header. Current year is 2026.

New Python files:

```python
# Copyright (c) 2026 John Carter. All rights reserved.
```

New JS/JSX files:

```js
// Copyright (c) 2026 John Carter. All rights reserved.
```

When editing a file in a new year, append that year to the existing line
(e.g. editing in 2027 → `# Copyright (c) 2026, 2027 John Carter.
All rights reserved.`).

## PR workflow

### Opening a PR

1. Always branch off `origin/development`, never off another feature branch:

   ```bash
   git fetch origin
   git checkout -b fix/my-fix origin/development
   ```

2. Before `gh pr create`, rebase and verify clean history. The full
   procedure — including the W4 shadow-branch fast-forward, the
   `PRE_REBASE_SHA` capture for subsequent pushes, and the explicit-
   refspec push forms — lives in [`.claude/agents/issue-worker.md`
   §"Push discipline"](.claude/agents/issue-worker.md) and §6 ("Create PR")
   of that same file. Read those sections; do not improvise. The
   minimum-shape sketch:

   ```bash
   git fetch origin
   # then: W4 shadow-branch fast-forward, immediately followed by W7
   # ancestry check (W4 and W7 are a coupled pair — see
   # issue-worker.md §"Push discipline" for the mechanical procedure)
   git rebase origin/development
   git log --oneline origin/development..HEAD  # must show ONLY your commits
   ```

3. Every PR body must include `Closes #NNN` linking to the GitHub issue.

4. Validate locally before pushing (same gate as CI):

   ```bash
   uv run inv pre-push        # lint + typecheck + unit tests + frontend tests
   uv run inv deploy --env jc # deploy to personal AWS env
   uv run inv e2e --env jc    # e2e tests against that env
   ```

5. Push using the canonical procedure in
   [`.claude/agents/issue-worker.md` §6](.claude/agents/issue-worker.md) —
   first-push and subsequent-push paths each have a separate explicit-
   refspec form that the W1–W7 rules require. Do not use bare `git push`
   or `git push --force-with-lease` without an explicit refspec.

6. After pushing, watch CI (`gh run watch`) and fix any failures immediately.

All git push operations in this workflow — feature/fix branches in the
"Opening a PR" flow above, the `release/*` branches in the "Releasing
to production" flow below, and every push in the `issue-worker`
autonomous cycle — are bound by the W1–W7 push-discipline rules in
[`.claude/agents/issue-worker.md` §"Push discipline"](.claude/agents/issue-worker.md).
W1 has two scopes: the **issue-worker scope** allows
`feat/` / `fix/` / `chore/` only (the agent never creates release
branches); the **wider project scope** (when humans run W1–W7 manually
during the release flow below) extends the allowlist to include
`release/`. Both scopes share the same rule shape — explicit refspecs,
no wholesale pushes, no bare `git push`. ADR-0008 captures the rationale
and the 2026-04-26 incident timeline. The rules themselves are the
authoritative source — read them there.

### Merge strategy

`gh pr create` doesn't support a merge-strategy flag — but immediately
enabling auto-merge after creating the PR pre-configures the strategy so
it fires automatically once CI passes:

```bash
# feature/fix → development  (squash)
gh pr create --base development ...
gh pr merge --auto --squash --delete-branch

# development → main  (merge commit)
gh pr create --base main ...
gh pr merge --auto --merge
```

| PR direction | Strategy | Why |
| --- | --- | --- |
| feature/fix → `development` | **Squash** | One clean commit per feature |
| `development` → `main` | **Merge commit** | Preserves squashed history |
| `main` → `development` (back-merge) | **Merge commit** | Handled by CI automatically |

### Releasing to production

1. **Create a release branch off `development`:**

   ```bash
   git fetch origin
   git checkout -b release/vX.Y.Z origin/development
   ```

2. **Pick the version number from the drained milestone, not from
   Release Drafter.** The milestone title (`vX.Y`) is the commitment;
   Release Drafter's draft often auto-labels the next patch (e.g.
   `v0.22.1`) because it bumps from the last published tag regardless
   of scope. If the milestone says `v0.23`, the release is `v0.23.0`.

3. **Update `CHANGELOG.md`** — move items from `[Unreleased]` into a
   new `## vX.Y.Z — YYYY-MM-DD` section **curated into
   `Added / Changed / Fixed / Meta` subsections** matching the prior
   releases in the file. The **draft release auto-maintained by
   Release Drafter** (see the releases page in this repo) is the
   what-landed source of truth — don't re-derive from PR history —
   but the Drafter body is a flat bulleted list of PR titles; do
   **not** paste it verbatim. Group related PRs, write 1–2
   descriptive sentences per bullet explaining *what changed and
   why*, and cite the PRs in parentheses. Do **not** add a
   `**Full Changelog:** https://github.com/…/compare/…` link at the
   bottom — CHANGELOG.md is a local artefact, not a GitHub release
   note; the prior sections don't carry compare links either. Compare
   the prior versioned section (`v0.22.0`) for the exact tone and
   subsection structure. Commit the change:

   ```bash
   git add CHANGELOG.md
   git commit -m "chore: prepare release vX.Y.Z"
   git push -u origin release/vX.Y.Z:release/vX.Y.Z   # explicit refspec (W3/W6)
   ```

4. **Open a PR** from `release/vX.Y.Z` → `main`:

   ```bash
   gh pr create --base main --title "release: vX.Y.Z" \
     --body "Release vX.Y.Z. See CHANGELOG for details."
   ```

5. **Merge with `--merge`** (not squash) once CI passes:

   ```bash
   gh pr merge NNN --merge --delete-branch
   ```

6. **CI takes over** — on merge to `main`, the pipeline automatically:
   - Creates the GitHub release + tag
   - Deploys to prod
   - Back-merges `main` → `development`

   **Never run `gh release create` manually** — the pipeline owns this.

## Running the full stack locally

```bash
# 1. Start all services (DynamoDB Local, API, Vite dev server)
uv run inv dev
```

`inv dev` sets automatically:

- `CORS_ORIGINS` — `localhost:5173` through `localhost:5179` (handles port
  collisions if 5173 is already taken by another project)
- `CHANNEL_BYPASS_GOOGLE_AUTH=1` — enables the `?test_email=` auth shortcut
  (only activates when that query param is present; normal browser flows
  are unaffected)

```bash
# 2. Provision the local DynamoDB table (must re-run after every
#    `inv dev` restart — DynamoDB Local is in-memory/ephemeral)
uv run python scripts/reset_dev_table.py
```

The script drops and recreates the local `channel` table with all five
GSIs (schema lives in `channel._table_schema`, shared with the
integration test fixture). It provisions schema only — nothing seeds
demo data.

### Admin-role tokens in local dev

**Admin is its own allowlist (#600).** `ADMIN_ALLOWED_EMAILS` /
`ADMIN_ALLOWED_EMAILS_PARAM` (SSM default `/channel/admin-allowed-emails`,
wired by CDK to `/channel/{env}/admin-allowed-emails`) decides who gets
`role=admin`; `ALLOWED_EMAILS` / `ALLOWED_EMAILS_PARAM` still decides who
may sign in **at all**, and nothing else. Until the split, `is_admin_email`
read the sign-in list, so every user who could log in was an admin — masked
only by that list being tiny, and one invited user or demo account away
from handing `/api/admin/*` to everyone. **Setting only `ALLOWED_EMAILS`
now yields `role=user`.**

The `?test_email=` bypass mints an **admin**-role JWT only when the email is
listed in `ADMIN_ALLOWED_EMAILS` — a JSON array the login path reads via
`is_admin_email()` (`src/channel/auth/google.py`). Unlisted emails still log
in via the bypass, just downgraded to `role=user`.

**Both lists fail closed on every path** — unset, empty, malformed JSON, or
an SSM read error all yield an empty set. For the admin list that means *no
admins*, never "everyone"; for the sign-in list it means the real Google
flow (which runs the gate the bypass skips) denies the login outright with
HTTP 403. The bypass runs only the role check, so a misconfigured admin list
simply drops `?test_email=` logins to `role=user`.

`inv dev` spreads the shell environment into the API process, so exporting
before launch is the whole recipe. Each list is cached in-process for ~60s,
in its own cache slot:

```bash
export ALLOWED_EMAILS='["admin@channel.local"]'        # may sign in
export ADMIN_ALLOWED_EMAILS='["admin@channel.local"]'  # gets role=admin
uv run inv dev
# /auth/login?test_email=admin@channel.local → role=admin token
# any email NOT in ADMIN_ALLOWED_EMAILS      → role=user token
```

**Deployed stacks need the parameter populated as a deploy step.** CDK
creates `/channel/{env}/admin-allowed-emails` holding `[]`, so between the
deploy that lands #600 and that step **nobody** can reach `/api/admin/*` —
including the admin dashboard. Emails that were getting admin implicitly
from the sign-in list lose it until they are named in the new parameter.

### Running UI e2e tests locally

> **Note:** `tests/e2e/` covers memory writes (`test_memory_writes.py`),
> recall + auto-titling (`test_memory_recall_and_titling.py`), chat
> management (`test_chat_management.py`), attachments
> (`test_attachments.py`), assets (`test_assets.py`), and the tool
> smokes (`test_tool_use_smoke.py`, `test_code_exec.py`,
> `test_web_search_smoke.py`, `test_mcp_hive_smoke.py`). Auth, CSP,
> regenerate, and follow-up-chip suites have not yet been authored —
> those flows are exercised only by unit + integration tests today.
> Re-check this list against `ls tests/e2e/` before relying on it to
> justify skipping a local e2e run; it has drifted before.

```bash
# Auto-detects the Vite port — no env vars to set manually
uv run inv e2e-local

# Run a specific test file
uv run inv e2e-local --tests tests/e2e/<file>.py

# Repeat N times to check for flakiness
uv run inv e2e-local --n 5
```

`inv e2e-local` probes ports 5173–5179 for the Channel Vite dev server (via
`/auth/login?test_email=probe`) and passes the detected URL as `CHANNEL_UI_URL`.

Key local e2e gotchas:

- The Vite proxy handles `/auth`, `/api`, `/oauth`, `/mcp` — tests must use
  the Vite URL (not the API URL directly) so the auth bypass sets
  `localStorage` at the correct origin.
- If Vite lands on a port other than 5173, `CORS_ORIGINS` must include that
  port. `inv dev` covers 5173–5179; if you're outside that range, pass
  `CORS_ORIGINS=http://localhost:<port>` when starting the stack.
- `uv run python scripts/reset_dev_table.py` must succeed before running
  e2e tests — if auth bypass returns 500, the table is likely missing.
- Any `test_docs_e2e.py` suite (when restored) is excluded automatically —
  those tests require a deployed VitePress build; run them against the
  deployed stack with `inv e2e`.

### When to run local e2e tests

Not required on every PR — `uv run inv pre-push` (unit + frontend tests) is
the standard gate. Run `inv e2e-local` before opening a PR when the change
touches any of the following:

**Always required:**

- Fixing a failing e2e test — the fix must pass locally before the PR opens
- Auth flows (`auth/`, `AuthGate.jsx`, OAuth endpoints)
- Management API endpoints (`api/`) that the UI tests exercise

**Use judgement (run the relevant `--tests` file at minimum):**

- UI component changes that affect user-visible flows
- Vite proxy config or API base URL changes

**Not needed:**

- Pure unit test fixes, documentation, infra/CDK changes, style/CSS tweaks,
  or any change fully covered by unit + frontend tests

## Pre-PR checklist (required before every push)

Run `uv run inv pre-push` — this runs the same gate as CI, in this order:

1. `inv lint-backend` — ruff lint + format check
2. `inv typecheck` — mypy
3. `inv check-copyright` — `scripts/check_copyright.py`
4. `inv test-unit` — pytest unit tests
5. `inv test-combined-coverage` — unit + integration in **one** pytest run,
   `--cov-fail-under=100` (this is the gate CI actually enforces; the
   unit-only and frontend-only gates each mask gaps the other fills)
6. `inv test-frontend` — vitest
7. `inv desktop-test` — vitest in `desktop/`

**Step 5 needs DynamoDB Local, and silently skips without it.** With
nothing listening on the port it prints a `WARNING: … skipping
combined-coverage gate` and passes, so a local green can still fail CI.
Start it first with `uv run inv dynamo-start`. In a worktree — or any time
another session may be running integration tests — set
`CHANNEL_DYNAMO_PORT` first so you get a **private** container:
`inv dev` force-removes the shared one on startup, which takes an
in-flight run's tables with it and surfaces as a wall of
`EndpointConnectionError`s mid-gate (#466).

```bash
CHANNEL_DYNAMO_PORT=8478 uv run inv dynamo-start
CHANNEL_DYNAMO_PORT=8478 uv run inv pre-push
```

This is enforced automatically if you install the git hook:
`uv run inv install-hooks`

If infra files changed, also run: `uv run inv synth`

---

## Agent workflows

Three agents handle the structured issue workflows. They live in `.claude/agents/` and load automatically.

- **`orchestrator`** — sequences in-flight work across specialist agents: reads live repo state, resolves directives (`status`, `work next <filter>`, `delegate <#N> to <agent>`, `check #N`, `brief #N`, `epic #N`), delegates, and halts on unresolved blockers or tracked template-bootstrap gaps. Design rationale: `docs/adr/0005-orchestrator-agent.md`.
- **`issue-worker`** — autonomous issue cycle: pick → implement → PR → CI → Copilot review → post-merge pipeline watch. Invoke by asking Claude to work through issues, or with `@"issue-worker (agent)"`.
- **`design-review`** — processes `status:design-needed` issues interactively: triage, decisions comment, label flip, sub-issue breakdown for epics.

---

## Autonomous issue workflow

Full protocol lives in `.claude/agents/issue-worker.md`. Summary of invariants that apply even outside the agent:

- Never push directly to `development` or `main`
- Never merge a PR manually — auto-merge handles this
- Never run `gh release create` — CI owns releases
- Never hardcode credentials, secrets, or AWS account IDs
- Never use `pip` or `requirements.txt` — always use `uv`
- Never skip `inv pre-push` before creating a PR
- Never pin GitHub Actions to mutable version tags — use full commit SHAs

## Backlog labels and milestones

Every open implementation issue must carry status + priority + size + area labels.
This section defines the taxonomy.

### Status (one, required)

- `status:ready` — fully scoped, no blockers, queue-eligible
- `status:blocked` — depends on another **open issue in this repo**;
  body must name the blocker with `Blocked by #N`. Not queue-eligible.
- `status:needs-info` — waiting on **off-platform info** (billing,
  account state, external service verification, legal review). Distinct
  from `blocked` — the resolution isn't in this repo. Not queue-eligible.
- `status:design-needed` — not yet reviewed; needs a design pass per
  §Design-review workflow. Not queue-eligible.

### Priority (one, required)

- `priority:p0` — compliance, security, or outage-adjacent; ship this week
- `priority:p1` — ship this quarter
- `priority:p2` — ship eventually; useful but not urgent
- `priority:p3` — someday-maybe

### Size (one, required)

- `size:xs` — less than 1 hour
- `size:s` — half a day
- `size:m` — 1–2 days
- `size:l` — 3–5 days
- `size:xl` — a week or more; must be broken down before the agent picks
  it up

### Area (one or more, required)

`ui`, `ux`, `a11y`, `api`, `mcp`, `auth`, `infra`, `ci`, `dx`, `sdk`,
`security`, `compliance`, `docs`, `design`, `performance`, `observability`,
`marketing`, `seo`, `growth`, `ops`, `reliability`.

### Special labels

- `epic` — tracking issue with sub-issue checklist; never queue-eligible
- `bug` / `enhancement` / `chore` — issue type
- `agent-safe` — PR from this issue can be merged **autonomously by
  the agent** after the §7.5 Copilot review + CI pass. Apply when the
  work is low-risk enough that an LLM reviewer's feedback is
  sufficient without a human final look: `priority:p2` / `p3`,
  `size:xs` / `s` / `m`, and not touching `infra/stacks/channel_stack.py`,
  `.github/workflows/`, or any auth / token-issuance path. Without
  this label, the agent still runs Copilot review (everyone benefits
  from a second opinion) but then stops for human merge.

  Issues carrying `agent-safe` MUST also include a `## Files to touch`
  (or `### Files to touch`) section in the body listing the files the
  PR is allowed to touch. The mechanical scope-boundary check
  (`scripts/check_agent_safe_scope.py`, run by both `code-reviewer`
  and the `agent-safe-scope.yml` CI workflow) blocks any PR whose diff
  strays outside that section. See issue #77 for the design rationale
  and edge-case handling.

  Co-located test files are implicitly accepted alongside their source
  (issue #105) — issue authors don't need to enumerate both. Two rule
  shapes:
  - **JS/TS** — listing `<dir>/<name>.{js,jsx,ts,tsx}` implicitly accepts
    `<dir>/<name>.test.<ext>` and `<dir>/__snapshots__/<name>.test.<ext>.snap`
    in the **same directory only**.
  - **Python** — listing any non-test `<basename>.py` (under
    `src/channel/**`, `scripts/**`, or anywhere) implicitly accepts
    `tests/unit/test_<basename>.py` and any nested
    `tests/unit/**/test_<basename>.py` (matches the repo's pytest
    convention of a fixed test root regardless of source location).
    Entries whose basename already starts with `test_` are skipped —
    forward-direction only.

  Glob entries in `## Files to touch` (e.g. `src/channel/api/*.py`) do
  not generate implicit test derivations; the implicit allowlist is
  keyed off concrete source paths so a wildcard entry can't widen
  scope to `tests/unit/test_*.py` (effectively all unit tests).

  The implicit allowlist is **forward-direction only**: listing the
  source implicitly accepts the test, but listing the test does NOT
  implicitly accept the source. Production code changes always require
  explicit listing — this preserves the property that the issue body
  documents the real production-code surface of change. Test-only
  changes (e.g. "add unit tests for X") are still legitimate; list the
  test file directly in `## Files to touch` and the existing parser
  accepts it without any implicit derivation.

### Issue creation rules

When filing a new issue:

1. Use the GitHub issue template (defaults to `status:ready`)
2. Add a `priority:*` label and a `size:*` label before leaving the page
3. Add at least one area label
4. If the issue is part of an existing epic, add `Part of #NNN` to the
   body so the epic's checklist stays linked
5. If the issue depends on another, add `Blocked by #NNN` to the body and
   apply `status:blocked`

The `label-check.yml` workflow enforces status + priority + size at PR
merge time for any PR that contains `Closes #NNN`.

### Milestones

Keep **three** active milestones at any time — no more:

1. **Current release** (e.g. `v0.20`) — what ships next
2. **Themed hardening bucket** (e.g. `MVP-hardening`) — ship-blocking work
   that's too large for the current release
3. **`Backlog`** — accepted but unscheduled p2/p3 work

Epics are **not** milestoned — they span multiple releases.

Do not create future release milestones in advance; they become stockpiles
and degrade the "what's next" signal. When the current release closes,
create the next one and promote items from the hardening bucket.

### Triage cadence (human, not agent)

- **Weekly** — glance at issues created in the last 7 days; fix any
  missing priority / size / area labels
- **Weekly** — run `uv run inv check-blockers` (read-only) to catch
  `Blocked by #N` references that outlived their blocker: a
  `status:blocked` issue whose blockers all closed, an unlabelled issue
  naming an open blocker, a blocker closed `NOT_PLANNED` (re-point it,
  don't just clear it), or a reference to a non-existent issue. Add
  `--fix` to apply the two mechanical label flips. The
  `stale-blockers.yml` workflow runs the same sweep every Monday, but
  **report-only** — it never passes `--fix`
- **Monthly** — review the hardening bucket and promote shippable items
  into the current release
- **Quarterly** — review `priority:p3` and `status:design-needed` issues;
  promote, rescope, or close. Don't let them rot