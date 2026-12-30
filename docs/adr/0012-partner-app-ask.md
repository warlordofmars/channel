# ADR-0012: Answering a partner app's questions — trust classes for the ask path
Date: 2026-12-30  
Status: Accepted

## Context

A partner app that the same operator runs wants its signed-in user to ask
questions about the partner's own data, with Channel writing the answers.
The two sides agreed an interface contract on 2026-12-30
(`docs/contracts/partner-ask-v1.md`). One question travels like this:

1. The partner gives its browser a short-lived, single-use pass.
2. The browser posts the question, the pass, a page hint and up to six
   earlier turns to Channel's `POST /api/ask`.
3. Channel swaps the pass, server to server, for a read-only pass, and
   receives a voice profile and the partner's project names with it.
4. Channel's agent reads the partner's data through two read-only MCP
   tools and submits an answer, which Channel checks and then streams back.

ADR-0011 (`docs/adr/0011-context-trust-boundary.md`) classified every seam
into the **chat** agent and concluded that exactly two content inputs are
trusted: the `DEFAULT_SYSTEM_PROMPT` literal and the current user turn.
The ask path adds a new agent and new inputs that ADR-0011's table does
not cover:
- a pass signed by another app
- a profile and project names chosen in another app
- earlier turns that arrive from a browser instead of from Channel's own
  storage
- rows of another app's data

The easy implementation choices are each wrong in a way that is hard to
see later:
- **Feeding the earlier turns in as prior messages** makes a forged turn
  read as the model's own words.
- **Registering the partner's address as an ordinary MCP server** shows
  the model tool descriptions the partner can change at will, and puts a
  lasting connection one OAuth flow away.
- **Reusing `build_agent`** attaches the AgentCore memory and recall hooks
  unconditionally, and compresses long chains with a summarising
  conversation manager (`src/channel/agents/chat_agent.py:419`). The
  partner's rows would then persist into Channel's memory, and the
  summariser could rewrite the very rows a check relies on.

Trial runs of this flow, using prompt rules alone, produced three kinds of
fluent and wrong answer:
- a count of reviews presented as a count of problems found
- a real row about one project cited as if it were about another
- an answer that offered to look further instead of looking

Rules in a prompt are advice to the model. The decisions below put the
rules that matter in code.

## Decision

### 1. The ask agent's seam table

This extends ADR-0011 Decision 1 to the ask agent. As there, the table is
the classifier, and there is no runtime classification.

| Seam | Register | Class |
|---|---|---|
| Channel's ask template: a fixed literal, plus literals selected by the profile's fixed choices | system prompt | `system` |
| The current question | messages | `operator-instruction` |
| The page hint (`station`) | messages, in a marked data block | `untrusted-data` |
| Earlier turns sent by the browser | messages, in a marked data block inside the current turn | `untrusted-data` |
| The partner's project names | messages, in a marked data block | `untrusted-data` |
| Read results (`structuredContent`) | tool-result | `untrusted-data` |
| Read errors, reworded by Channel from `code` / `path` / `problem` | tool-result | `untrusted-data` |
| Tool names, descriptions and input wording | tool-definition | `system`: Channel's own wording |

Three consequences of the table are binding:

- **Earlier turns are never conversation messages.** They are not the
  model's own words and can never be cited as a source. Every fact in an
  answer must come from a read made during this question.
- **The partner's tool descriptions never reach the model.** Channel
  defines both tools in its own words and checks only their names, input
  names and input types against the contract. A change to the partner's
  wording cannot change Channel's behaviour.
- **The profile's display name is not given to the model in v1.** The
  partner shows its own name. Only the fixed choices (`length`, `lead`)
  reach the prompt, and they select text Channel wrote. A later profile
  with free text needs an amendment to this ADR before any of it enters
  the prompt.

### 2. The pass authenticates one question and creates nothing

- **Strict check, kept apart from Channel's sign-in.** The pass is
  verified separately from `decode_mgmt_jwt`, with a stricter rule set:
  - ES256 only, with a required `kid`
  - keys only from the configured key set
  - exact `iss`, `aud` and `use`
  - required `v`, `sub`, `jti`, `iat` and `exp`
  - a life of at most 120 seconds
  - at most 2,048 bytes
- **`aud` is compared with a setting**, never with the request's own
  address.
- **Opaque ids.** `sub` and `jti` are opaque. Channel never creates an
  account, a session, a refresh family or any stored row from a pass, and
  never links the partner's user to a Channel Google sign-in.
- **No new authority.** Every read is made with the read-only pass, as
  that person, and the partner re-checks access on every read. The ask
  agent holds no Channel tools, so the path cannot do anything the
  partner would not let that person do.
- **Never logged.** Neither pass and no shared secret is ever logged.

### 3. An answer is accepted only by plain code

- **Answers go through `submit_answer`.** It is the only way the model can
  answer. Each statement lists its facts, and each fact names a read, a
  row and a column. Text the model writes outside the call is discarded.
- **A pure-code check.** The check has no model in it, reads nothing but
  this question's recorded reads, and accepts or refuses the whole answer.
  Its rule set is in #656; it includes counts named for what one row is,
  and project rules driven by each table's `about` scope.
- **Refusals.** A first refusal returns reasons in Channel's own wording,
  and the model may read again and try once more. A second refusal, or no
  `submit_answer` at all, ends the question with `not_supported` and links
  to what was read.
- **Nothing unchecked streams.** Before the answer, the stream carries
  only `step` events: ids of the reads as they start. Channel's chat
  stream is not reused, because it forwards text deltas and tool details
  as they arrive.
- **Code adds what the model must not write:** each source's title,
  published time and as-of time, and whether it rests on an incomplete
  read.

### 4. Isolation: its own agent, its own function, nothing stored

- **Its own builder.** `build_ask_agent` is separate from `build_agent`.
  It has no AgentCore memory hook, no recall hook, no head summary, no
  conversation summariser, and no title or follow-up passes. Its tools are
  exactly the two reads and `submit_answer`.
- **Its own Lambda function**, with only what the path needs:
  - Bedrock invoke on the allowed models
  - a read of its own SSM parameter
  - its own log group
  - reserved concurrency

  It has no DynamoDB table, no JWT secret, no attachments bucket and no
  MCP-token key. A fault or a flood on the ask path cannot reach Channel's
  data or starve its chats.
- **Nothing is stored.** No question, turn, answer or row is written to
  DynamoDB, AgentCore, S3 or a log. Logs hold the pass `jti`, times,
  counts and codes. Channel writes no audit rows for the path; the
  partner's read log is the record.
- **Off by default.** The partner has one switch and Channel's private
  setting is another. Either turns the path off on its next request.

### 5. Partner details stay out of the repository

- **One private setting.** The partner's issuer, Channel's own ask
  address, the browser origin, the shared secret and the limits live in
  one SecureString parameter per environment. Its path comes from the
  stack's usual helper.
- **Fail closed.** A missing, malformed or placeholder value means the
  path is off. Channel still starts.
- **Twinned environments.** Each environment trusts only its own twin:
  prod trusts prod, and dev trusts dev.
- **Made-up values only.** The repository holds the contract with made-up
  values, and code and tests use made-up values too.
- **One partner for now.** A second partner would be a second entry,
  selected by the pass's `iss` *before* any key is fetched or any secret
  is sent, so that one partner's secret can never go to another. That is
  not built until a second partner exists.

### 6. Browser access belongs to the ask function

The ask route answers its partner's browser origin with exactly one
`Access-Control-Allow-Origin` and no `Access-Control-Allow-Credentials`,
and allows only `content-type`. The pass rides in the body, never in
`Authorization`, so no cookie or header credential is involved. This is
set on the ask function and is independent of the chat API's CORS (#651).
Whichever lands second carries a dev test for exactly one allow-origin
header on `/api/ask`.

## Alternatives considered

**(a) Reuse `build_agent` with a different tool list.** Rejected. The
memory and recall hooks attach unconditionally, so the partner's rows
would persist into Channel's AgentCore partition. The summarising
conversation manager could also rewrite rows the answer check depends on. Gating each of those
individually puts the isolation in a set of flags, where a future change
could silently undo it.

**(b) Prompt rules only, with no code check.** Rejected on evidence. The
trial runs broke prompt rules in exactly the ways the check now refuses.

**(c) Serve the route from the existing API function.** Rejected. That
function can read the JWT secret, the whole table and the MCP connector
keys, none of which the ask path needs. Heavy use would also compete with
chats for the same concurrency.

**(d) Register the partner's read address as an ordinary MCP server.**
Rejected. Strands' `MCPClient` tool provider would show the model the
partner's own tool descriptions, which the partner changes freely. The
registry and OAuth machinery would also offer a lasting connection to an
address the contract says must never have one.

## Consequences

- **#655 and #656 can start.** #655 (the pass check and the private
  settings) and #656 (the answer check) are pure code. They can be built
  and fully tested before the route or the agent exists. The route, the
  swap and the function (CH-3), the agent (CH-5) and the test runner
  (CH-6) are filed under #653.
- **CDK gains a second function** behind the existing CloudFront and WAF.
  It needs a `/api/ask` behaviour ordered ahead of `/api/*`, the
  `X-Origin-Verify` header on its origin, and a 15-second keep-alive on
  the stream, as the chat stream has. The route must never answer 403 or
  404, because the distribution-wide error responses turn both into the
  SPA's `index.html` with a 200.
- **The path shares Bedrock's daily token quota with chats.** Two limits
  bound it: the partner's daily question limit, and Channel's per-person
  backstop. Tokens per question are measured early in CH-5, and the
  per-question read budget is tuned from that measurement.
- **The check has limits that the test set must cover.** It cannot see a
  wrong relation between two correct facts, advice phrased as fact, a
  project referred to by a word in no list, or a relevant row the model
  never read. CH-6's made-up test set exists for these.
- **ADR-0011 Decision 5 is not triggered.** The path is read-only and
  every question is human-initiated, so there is no side-effecting tool
  call for untrusted data to authorize.
- Future work — a free-text voice for the profile needs an amendment to
  Decision 1 (a size cap, untrusted-data handling, and a place in the
  prompt that cannot override the hard limits) before it ships.
- Future work — a second partner is a settings change plus the
  issuer-first selection in Decision 5, not a new code path.
