# Partner ask contract, v2

The interface between Channel and a partner app whose signed-in user asks
questions about the partner's own data. v1 was agreed on 2026-12-30 and v2
on 2027-01-01. Both sides build to it, and any change is a new version
agreed by both sides. Why it is shaped this way, and what Channel trusts
from it, is in ADR-0012 (`docs/adr/0012-partner-app-ask.md`); the work is
tracked in #653.

**Changes from v1** (#705). "v2" names this document only: every message's
`v` stays 1, no field is added and none changes type.
- §4.2 `where`: `!=` and the order comparisons on a row with nothing in
  the column.
- §7 `partial`: a source from which a statement takes only an exact count,
  or a true maximum or minimum, no longer makes it partial.

Every other section is as in v1 and keeps its number.

The partner app's own copy of this contract was agreed in two steps, and
numbers the §4.2 `!=` line apart as a third version. This document holds
both steps: its v2 is that copy's second and third versions together.

Every value in this document is made up. Real addresses, the issuer, the
shared secret and the browser origin live only in each side's private
settings. "Home" means the partner's home time zone.

## 1. Common rules

1. **Versioning.** Every JSON message, both passes and both tools'
   answers carry `v: 1`. An unknown or missing `v` is refused.
2. **Private settings.** Addresses, the issuer and the audiences come from
   each side's private settings, one set per environment. Prod trusts only
   prod, and dev only dev. None is ever taken from a request.
3. **Refusals** are JSON: `{"v":1,"code":"<code>","retryable":true|false}`,
   plus only the extra fields named below. `retryable: true` means a person
   may ask again, with a new pass. Neither side resends by itself, with
   one exception: after `pass_invalid`, which never counts, the app may get
   a new pass and send once more.
4. **Fields.** Unknown extra fields are ignored. A missing field, or one of
   another type, breaks the contract: stop with `unavailable`. (Channel
   answers the app's own faulty request with `question_invalid`: section
   6.)
5. **Unexpected answers.** Any answer that is not JSON of the expected
   shape (an HTML page from a firewall, a redirect, an empty body) counts
   as `unavailable`. Redirects are never followed.
6. **Logging.** Neither side logs a pass, the secret, a question, an
   answer, a tool's arguments or a tool's answer. Logs may hold `jti`,
   times, counts and codes.

## 2. The two passes (partner)

Both are JWTs signed ES256 with the partner's key. Header: `alg: ES256`,
`typ: JWT`, `kid`. The public key is at `<issuer>/oauth/jwks`, found by
`kid`.

| Claim | Pass 1 | Pass 2 |
|---|---|---|
| `v` | 1 | 1 |
| `iss` | the partner's origin, with no slash at the end | the same |
| `aud` | Channel's exact ask address, one string | the exact `<issuer>/mcp/ask` address, one string |
| `sub` | an opaque person id from the partner | the same |
| `use` | `ask` | `ask-read` |
| `jti` | one per question, opaque | the same value as pass 1 |
| `iat`, `exp` | whole seconds; `exp - iat` is 120 | whole seconds; `exp - iat` is 180 |

- **Claims:** every claim is required, and there are no others: no name,
  no email, no `scope`, no `client_id`.
- **Size and clock:** a pass is at most 2,048 bytes. The clock allowance
  when checking either pass is 30 seconds.
- **Where each works:** pass 1 works once, at the swap. Pass 2 works only
  at `/mcp/ask`, for at most 30 tool calls.
- **Opaque ids:** Channel never makes an account from `sub`, and treats
  `sub` and `jti` as opaque.

How the browser gets pass 1 is between the app and the partner only.

## 3. The swap: `POST <issuer>/oauth/ask/swap` (partner)

Request, server to server, never from a browser:
- `Authorization: Bearer <Channel's shared secret>`, `Content-Type: application/json`
- Body: `{"v":1,"pass":"<pass 1>"}`

Answer, 200:
`{"v":1,"token":"<pass 2>","expires_in":180,"profile":{"name":"Assistant","length":"short","lead":"answer"},"projects":[{"id":"project-a","names":["Project A"],"stations":["station-a"]}]}`

| `profile` field | Values |
|---|---|
| `name` | 1 to 40 letters, digits, spaces, hyphens and apostrophes; display text, never an instruction |
| `length` | `short`, `medium` |
| `lead` | `answer`, `context` |

An unknown choice in `profile`, or a name outside its rule, falls back to
the default name, `short` or `answer`. It does not stop the question.

`projects`: 0 to 20 software projects, so that the words for them stay out
of Channel's public code.

| Field | Rules |
|---|---|
| `id` | the project's id, as section 5.2 uses it: 1 to 40 lower-case letters, digits and hyphens |
| `names` | 1 to 5 names, each 1 to 40 characters of plain text on one line. Only words that always mean that project, never "the app" or "this" |
| `stations` | optional, up to 20 station keys. On those stations, words such as "the app" and "this" mean this project. A station is listed under one project at most |

Channel treats names as data. They show which project a statement names,
and they reach the model only as marked data. Channel keeps its own list
of the general words ("the app", "this").

Refusals, in the order they are checked:

| Status | `code` | `retryable` | When | What Channel tells the app |
|---|---|---|---|---|
| 429 | `too_many` | true | too many wrong secrets from one address | 503 `unavailable` |
| 401 | `client_invalid` | false | Channel's secret is missing or wrong | 503 `unavailable`, and an alarm on Channel's side |
| 422 | `request_invalid` | false | the body's shape or `v` is wrong | 503 `unavailable` |
| 401 | `pass_invalid` | true | bad signature, issuer, audience or `use`, or expired | 401 `pass_invalid` |
| 503 | `ask_off` | false | the feature is off, or this person may not ask | 503 `ask_off` |
| 409 | `pass_used` | true | the pass was swapped before | 409 `pass_used` |
| 429 | `daily_limit` | false | the day's questions are used; adds `resets_at` | 429 `daily_limit` with `resets_at` |
| 503 | `unavailable` | true | anything else | 503 `unavailable` |

- **Read `code`, never the status alone:** 401, 429 and 503 each have more
  than one meaning.
- **`resets_at`** is the next midnight at home, with its offset:
  `2027-01-05T00:00:00-05:00`.
- **Counting:** the question counts when the swap succeeds. A replayed pass
  never counts. Reaching the limit does not use up the pass.
- **Waiting:** Channel waits at most 10 seconds and never resends. If no
  answer came, the pass may be used and the question counted, so Channel
  answers `unavailable`.

## 4. The read-only address: `<issuer>/mcp/ask` (partner)

The address speaks MCP over streamable HTTP. It is stateless, with plain
JSON answers, no event stream and no session id. Every request carries
`Authorization: Bearer <pass 2>`. `initialize` is not needed: `tools/list`
and `tools/call` work alone.

Refused before any MCP handling, with a refusal body from 1.3:

| Status | `code` | `retryable` | When |
|---|---|---|---|
| 401 | `pass_invalid` | true | not a valid pass 2, including any other kind of key or token the partner issues |
| 503 | `ask_off` | false | turned off, or the person may no longer ask; checked on every request |
| 429 | `too_many` | false | over 30 tool calls on this pass; only `tools/call` counts |
| 503 | `unavailable` | true | the check could not run |

There is no sign-in here. The 401 has `WWW-Authenticate: Bearer
error="invalid_token"` and names no metadata document. Channel must not
start an OAuth flow from it.

`tools/list` gives exactly `station_map` and `dataset_rows`, both marked
read-only.
- **What Channel checks:** each tool's name, and its inputs' names and
  types. It stops if one is missing or of another type. An added optional
  input is fine.
- **What may change freely:** descriptions, `maxItems` and `maxLength`.
  Channel shows the model its own wording, never the partner's.

### 4.1 `station_map`

Input: `station`, string, optional: one station's key.

Answer:
- `v` and the clock (4.3).
- `stations`: a list of `{station, name, label, holds?, datasets, elsewhere?}`.
  - `station` is the key used everywhere else. `name` and `label` are
    display text, and `holds` is one line.
  - Without `station` in the call, `datasets` maps each table's id to one
    line of text.
  - With it, `datasets` maps each id to `{title, description?, columns,
    updated_at, row_is, about, as_of_column}`.
  - `elsewhere` maps a table's id to `<station>/<id>`, where it is kept.
- `shortened: true` when words were left out to fit.

It is a guide to where to look. Only its clock may be cited.

### 4.2 `dataset_rows`

Inputs:

| Input | Type | Rules |
|---|---|---|
| `station` | string, required | a key `station_map` gives |
| `id` | string, required | a table's id |
| `where` | list of `{field, op, value}`, all three required | up to 10, all must match. `op`: `=`, `!=`, `<`, `<=`, `>`, `>=`, `in`, `contains`. `value`: a string up to 200 characters, a number, true, false or null; for `in`, a list of 1 to 50 of those; for `contains`, a string or a number; null only with `=`, `!=` or inside `in`. `!=` is the exact opposite of `=`: a row with nothing in the column matches `!=` any value but null. The order comparisons never match a row with nothing there, and do not count it in `not_compared` |
| `text` | string | up to 200 characters; every word must be in the row |
| `columns` | list of strings | at least 1; all when not given |
| `sort` | list of strings | up to 3 columns, a leading `-` for largest or latest first; not with `count_by` |
| `limit` | integer | 1 to 200; 25 when not given, 200 with `count_by` |
| `count_by` | string | a column |

Answer:

| Field | Type | Present |
|---|---|---|
| `v` and the clock (4.3) | | always |
| `station`, `id`, `title` | string | always |
| `updated_at` | string: when the table was last published | always |
| `row_is` | `{"one":"review","many":"reviews"}` | always (5.1) |
| `about` | object | always (5.2) |
| `as_of_column` | string or null | always (5.3) |
| `searched` | integer: rows in the table | always |
| `total` | integer: rows that match | always |
| `complete` | boolean: every matching row, or every counted value, is given | always |
| `rows` | list of rows | without `count_by` |
| `counts` | list of `{"value": string, number, boolean or null, "rows": integer}` | with `count_by` |
| `not_compared` | integer over 0: more rows hold something a filter could not compare | only when it applies |
| `not_ordered` | integer over 0: matching rows holding another kind of value than the sorted column mostly does; they come later | only when it applies |
| `empty_columns` | list of strings: columns filtered, sorted or counted by that no row holds anything in | only when it applies |
| `blank_columns` | list of strings: columns only given, empty in every row | only when it applies |

A row is `{"ref":"<station>/<id>/<number>", ...its columns}`.
- **`number`** is the row's place in the stored table, counting from 1. A
  `ref` names the same row while `updated_at` stays the same.
- **Cells:** a cell is a string, number, boolean or null, or a list or
  object of those. A column with nothing in it may be null, blank or
  absent, and all three mean "nothing there".
- **Dotted columns:** a dotted column (`data.name`) is nested in the row:
  `{"data":{"name":"..."}}`. It may pass through lists, and then has
  several values.
- **Phone numbers:** `[number left out]`, exactly that text, stands for a
  phone number. It is the only marker, and may appear anywhere in a text,
  more than once.
- **Dates and times:**
  - Dates written like `2027-01-04` come with their weekday:
    `Mon 2027-01-04`.
  - Times are in home time: `Mon 2027-01-04T09:30:00-05:00`.
  - `Tue 2027-01-04 (a Monday)` means the record itself has the wrong
    weekday.
  - All of this holds for `updated_at` too.

### 4.3 The clock, in every tool answer

`now` (`2027-01-04T09:30:00-05:00`), `today` (`2027-01-04`), `weekday`
(`Monday`), `time_zone` (an IANA name).

### 4.4 Sizes and forms

- A tool's answer comes twice: as `structuredContent`, and as the same JSON
  in one text block. Channel uses `structuredContent` and ignores the text.
- `structuredContent` is at most 22,528 bytes as compact UTF-8 JSON. The
  whole HTTP body can be several times that, so accept up to 256 KB.

### 4.5 A tool's own errors

HTTP 200, `isError: true`, and `structuredContent`:
`{"error":{"code":"...","message":"...","fix":"...","faults":[{"path":"where[0].field","problem":"..."}]}}`

| `code` | Meaning | Channel |
|---|---|---|
| `validation_failed` | an argument is wrong, and `faults` says which. Also used for a station or table not covered | may be shown to the model as data, so it can correct the call |
| `not_found` | the station has no page, or does not hold that table | the same |
| `scope_missing` | should not happen with a pass 2 | stop: `unavailable` |
| `internal` | the read failed | stop: `unavailable` |

These error bodies carry no `v`; they are read by `isError`.

`message`, `fix` and `problem` are the partner's wording and change
freely. They are never shown to the person, never logged, and never a
source. Channel puts `code`, `path` and `problem` in its own wording for
the model.

## 5. What a table's rows are (partner)

All three facts belong to the whole table and are sent with every read.

### 5.1 `row_is`: what one row is

Lower-case words for one row and for several. `searched`, `total` and
every `rows` in `counts` count these and nothing else. A table of reviews
gives `review` / `reviews`, so its total may never be called problems
found. A number inside a cell is named by its column, not by `row_is`.

### 5.2 `about`: which software project the rows are about

| `about` | Meaning | What a statement citing it may say |
|---|---|---|
| `{"scope":"one","project":"project-a"}` | every row is about that project | may name that project, and no other |
| `{"scope":"column","column":"project"}` | each row names its own project in that column. The column is in every row given, even when `columns` leaves it out | may name only the cited row's project |
| `{"scope":"mixed"}` | rows are about several projects, and no column says which | may name a project only if the cited cell itself holds its id or one of its names |
| `{"scope":"none"}` | not about a software project | may not present it as being about a project or "the app" |

- **Project ids** are the same in every table and in the swap's
  `projects`. A blank one, or `untagged`, means nobody knows, so no
  project may be named.
- **Totals for one project:** with scope `column`, a statement about one
  project that cites `total`, `counts`, "none", "next" or "highest" needs
  a `where` filter `project = <that project>` in the same read, or
  `count_by` on that column and the matching `value`.
- **Declared projects:** Channel has the model name each statement's
  project, an id or none, and plain code checks it by these rules.

### 5.3 `as_of_column`: when a row was true

The column that says when that row's own facts were true or last checked,
or null. When it is not null, the column is in every row given, even when
`columns` leaves it out. Its value is a date or a time as 4.2 writes them,
or nothing.

## 6. The ask route and its request (Channel)

`POST /api/ask` on Channel's own domain. It is served by its own function,
behind Channel's CloudFront and firewall. The exact address is pass 1's
`aud`.

From the browser:
- The app calls `fetch` with `credentials: "omit"`,
  `Content-Type: application/json`, and no other header: no
  `Authorization`, and no partner-specific headers.
- Every answer from this route, the preflight and refusals included,
  carries:
  - exactly one `Access-Control-Allow-Origin`, set to the partner's origin
    for that environment, from Channel's private settings
  - `Vary: Origin` and `Cache-Control: no-store`
  - no `Access-Control-Allow-Credentials`
- Preflight: 204 with `Access-Control-Allow-Methods: POST`,
  `Access-Control-Allow-Headers: content-type` and
  `Access-Control-Max-Age: 600`. Any other origin gets no CORS headers, so
  its browser can't read the answer.

Body, UTF-8 JSON:

| Field | Type | Rules |
|---|---|---|
| `v` | integer | 1 |
| `pass` | string | pass 1 (section 2) |
| `question` | string | 1 to 1,000 characters after trimming |
| `station` | string or null | the station the person was on, as a key `station_map` gives, up to 64 characters. It is a hint only, never a source. A key Channel can't match counts as null |
| `turns` | list | 0 to 6 earlier turns, oldest first, each `{"question":..., "answer":...}`. `question` is 1 to 1,000 characters. `answer` is at most 600 UTF-8 bytes, cut by the app at a character boundary |

- **Size:** the whole body is at most 7,500 bytes. The app drops the
  oldest turns to fit.
- **Firewall:** Channel's firewall blocks bodies over 8,192 bytes before
  Channel sees them, and bodies holding patterns like `<script` or `../`.
  The app then gets an HTML page with a 200, which rule 1.5 makes
  `unavailable`. So the app leaves out any earlier turn that holds such a
  pattern.
- **Bad requests:** a request Channel can't accept gets 422
  `question_invalid` (section 8), not `unavailable`, because the app has
  to fix it. Unknown extra fields are ignored (rule 1.4).
- **Earlier turns:** `turns` reach the model as marked data. They are
  never its own earlier messages, never instructions and never a source,
  so an earlier answer can't be cited.

## 7. The stream, and the shape of a checked answer (Channel)

A 200 is `Content-Type: text/event-stream; charset=utf-8`. Any other 200
counts as `unavailable` (rule 1.5).

Framing:
- Each event is one line, `data: <one JSON object>`, followed by a blank
  line. There are no `event:` or `id:` lines.
- After 15 seconds with nothing sent, Channel sends the comment line
  `: keep-alive`. Lines that start with `:` are ignored.
- Every object carries `v: 1` and `type`.
- Order: zero or more `step` events, then exactly one `answer` or `error`,
  then `done`.
- A stream that ends without `done` has dropped. The app offers to ask
  again and never resends by itself, because the question may already
  have counted.

`step`: a read is starting.
`{"v":1,"type":"step","read":"r1","tool":"map","station":null,"dataset":null}`
`{"v":1,"type":"step","read":"r2","tool":"rows","station":"station-a","dataset":"table-a"}`
- `read` runs r1, r2 and on, in order, and answers cite these ids. `tool`
  is `map` or `rows`.
- `station` and `dataset` are the model's arguments, before the partner
  has checked them. The app links only ids it knows and shows any other as
  plain text.
- For `map`, `station` is the station asked for, or null, and `dataset` is
  null.

`answer`: at most once, and only after the answer check (#656) has passed.
Nothing unchecked is ever streamed.
`{"v":1,"type":"answer","statements":[{"text":"Two items were late this week.","partial":false,"sources":[{"read":"r2","tool":"rows","station":"station-a","dataset":"table-a","title":"Table A","updated_at":"Mon 2027-01-04T09:00:00-05:00","ref":null,"as_of":null,"complete":true,"given":2,"total":2}]}]}`

| Field | Rules |
|---|---|
| `statements` | 1 to 8, in the order to show them |
| `text` | plain text, at most 400 characters, with no web addresses and no markup. The app shows it as text, never as HTML |
| `partial` | set by code. It is true when any of the statement's sources has `complete: false`, except a source from which the statement takes only: (a) the read's total or a count_by entry, in a sentence written by code from that read's own filter, where the read has no `not_compared`; or (b) cells of the first row of a read with no `where`, no `text` and no `not_ordered`, backing an order word on its first sort column in that direction, and citing that first row's cell in that column, where a second row was given and its value in that column differs, or the total is 1 |
| `sources` | 1 or more, no two alike |
| `read`, `tool` | the step the source came from |
| `station`, `dataset`, `title`, `updated_at` | copied by code from the read's answer (4.2), never written by the model |
| `ref` | the cited row's `ref`, or null when the statement rests on `total` or `counts` |
| `as_of` | the cited row's value in the table's `as_of_column` (5.3), copied by code, or null |
| `complete`, `given`, `total` | the read's `complete`; the rows it gave (the length of `rows`, or the sum of `counts[].rows`); and its `total` |

A source with `tool: "map"` cites only the clock. It holds only `read`,
`tool` and `now` (4.3).

**Where Channel stays cautious on (b).** Channel may leave `partial` true
where (b) allows false, never the other way round. It applies (b) only to
an order statement (#711), whose sentence it writes itself from the read,
as it writes a count for (a): the first row's value in the first sort
column, with highest, lowest, latest or earliest. A text statement's words
are the model's, and plain code can't tell which column an order word is
about, or whether the text also says something of the rows not given, so a
text statement is partial whenever one of its sources has
`complete: false`. Channel also treats two dates on the same day as a tie
for (b), and refuses an order statement when a later row it was given is
further along the order than the first.

`error`: instead of an answer.
`{"v":1,"type":"error","code":"not_supported","retryable":false,"read":[{"read":"r2","station":"station-a","dataset":"table-a","title":"Table A"}]}`
- `read` lists, in order, the `rows` reads that returned an answer, so the
  app can link to them. It is `[]` when there are none. The codes are in
  section 8.

`done`: always last, after `answer` or `error`.
`{"v":1,"type":"done"}`

## 8. Errors to the app (Channel)

Before the stream opens, a refusal is an ordinary answer with a body from
rule 1.3. This route never answers 403 or 404, because Channel's CloudFront
replaces both with its home page and a 200.

Checked in this order. The first one that fails answers:

| Status | `code` | `retryable` | When | Extra fields |
|---|---|---|---|---|
| 422 | `question_invalid` | false | not JSON; a missing field or one of another type; `v` not 1; a question empty or too long; too many turns or too long a turn; a body over 7,500 bytes | none |
| 503 | `ask_off` | false | Channel's own switch is off, or its settings are missing or placeholders | none |
| 401 | `pass_invalid` | true | pass 1 fails Channel's own check (#655) | none |
| 429 | `too_many` | true | Channel's backstop: one person over the limit in section 9 | `retry_after`, in seconds |
| as section 3 | as section 3 | as section 3 | the swap's refusal, mapped by the last column of section 3's table | `resets_at` with `daily_limit` |
| 503 | `unavailable` | true | anything else before the stream opens | none |

In the stream, `error` carries one of these:

| `code` | `retryable` | When |
|---|---|---|
| `not_supported` | false | the answer failed the check twice, or the model never submitted one |
| `model_busy` | true | the model was throttled or overloaded |
| `timed_out` | true | no answer within the 100-second deadline |
| `ask_off` | false | `/mcp/ask` answered `ask_off`: the path was turned off, or the person lost access, mid-question |
| `unavailable` | true | any other failure after the stream opened: a read refused with `pass_invalid`, `too_many` or `unavailable`; a tool error `scope_missing` or `internal`; tools that don't match section 4; or anything unexpected |

- Neither a refusal nor an `error` event ever repeats the question, a
  turn, a tool's arguments or the partner's wording.
- Some failures have no contract body: a firewall block, a CloudFront 502
  or 504, or the function being too busy. The app shows them as
  `unavailable` (rule 1.5) and doesn't retry by itself.
- A swap answered with `client_invalid` also raises an alarm on Channel's
  side.

## 9. Limits and time on Channel's side (Channel)

| Limit | Value |
|---|---|
| Request | a body of 7,500 bytes; a question of 1,000 characters; 6 turns; 600 bytes per earlier answer |
| Questions at once | 3 across Channel's ask function. A fourth is turned away by AWS and reaches the app as `unavailable` |
| Backstop | 6 questions a minute per person (`sub`), counted in each running copy of the function, never by address |
| The partner's key | the key set is kept 10 minutes. An unknown `kid` fetches it again at most once a minute, waiting at most 5 seconds |
| Swap | waits at most 10 seconds and is never resent (section 3) |
| First byte | the stream opens within 15 seconds of the request, or the request ends `unavailable` |
| Answer deadline | 100 seconds from the stream opening to `answer` or `error`, then `timed_out` |
| Function ceiling | 150 seconds, a hard stop if everything else fails |
| Calls on a pass 2 | one `tools/list`, then at most 12 reads (`tools/call`), one at a time. Only the reads count, well under section 4's 30 |
| Read size | accepted up to section 4.4's limits. Across one question, reads may total at most 96 KB of `structuredContent`; a read past that is refused to the model in Channel's own wording, so it narrows the next one. 96 KB is a starting figure, set by measuring tokens per question |
| Answer | 1 to 8 statements of at most 400 characters, and at most 2 tries at the check |
| Keep-alive | a comment line after 15 seconds of silence |

How the times fit:
- Pass 1 is good for 120 seconds, so the app asks for it just before
  sending the question.
- Pass 2 is made at the swap and used only inside the 100-second deadline.
  That fits within its 180 seconds, even with 30 seconds of clock
  allowance.
- The first byte comes within 15 seconds, well inside CloudFront's
  30-second wait for the origin.
