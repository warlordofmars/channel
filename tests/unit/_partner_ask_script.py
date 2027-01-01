# Copyright (c) 2026 John Carter. All rights reserved.
"""Test helpers for the ask agent (#662): a scripted model and a small partner.

- :class:`ScriptedModel` is a Strands ``Model`` that plays back a script of
  turns, so the real agent loop, tools, recorder and check run with no
  Bedrock. It records what the model was shown on every call.
- :class:`Partner` answers ``/mcp/ask`` through an ``httpx.MockTransport``,
  so the real :class:`~channel.partner_ask.read_client.ReadClient` runs end
  to end. It is deliberately small; the full stand-in partner is #662 item 9.

Every station, table, project and value here is made up.
"""

from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import httpx
from strands.models import Model

MCP_URL = "https://partner.example.test/mcp/ask"
PASS2 = "made.up.pass-two"

CLOCK: dict[str, Any] = {
    "now": "2027-01-04T09:30:00-05:00",
    "today": "2027-01-04",
    "weekday": "Monday",
    "time_zone": "Etc/GMT+5",
}


def map_answer(**extra: Any) -> dict[str, Any]:
    return {
        "v": 1,
        **CLOCK,
        "stations": [
            {
                "station": "station-a",
                "name": "Station A",
                "label": "A",
                "datasets": {"table-a": "Reviews"},
            }
        ],
        **extra,
    }


ROW_1: dict[str, Any] = {
    "ref": "station-a/table-a/1",
    "status": "open",
    "due": "Mon 2027-01-11",
    "checked": "Mon 2027-01-04",
}
ROW_4: dict[str, Any] = {
    "ref": "station-a/table-a/4",
    "status": "open",
    "due": "Fri 2027-01-15",
    "checked": "Tue 2027-01-05",
}


def rows_answer(**extra: Any) -> dict[str, Any]:
    """A §4.2 answer for ``station-a/table-a``: two open reviews of project-a."""
    answer: dict[str, Any] = {
        "v": 1,
        **CLOCK,
        "station": "station-a",
        "id": "table-a",
        "title": "Table A",
        "updated_at": "Mon 2027-01-04T09:00:00-05:00",
        "row_is": {"one": "review", "many": "reviews"},
        "about": {"scope": "one", "project": "project-a"},
        "as_of_column": "checked",
        "searched": 5,
        "total": 2,
        "complete": True,
        "rows": [dict(ROW_1), dict(ROW_4)],
    }
    answer.update(extra)
    return answer


def counts_answer(**extra: Any) -> dict[str, Any]:
    answer = rows_answer(**extra)
    answer.pop("rows")
    answer["counts"] = [{"value": "open", "rows": 2}, {"value": "closed", "rows": 3}]
    answer["total"] = 5
    answer.update(extra)
    return answer


def tools_list() -> list[dict[str, Any]]:
    """``tools/list`` as §4 shapes it, with the partner's own descriptions."""
    rows_inputs = {
        "station": {"type": "string"},
        "id": {"type": "string"},
        "where": {"type": "array"},
        "text": {"type": "string"},
        "columns": {"type": "array"},
        "sort": {"type": "array"},
        "limit": {"type": "integer"},
        "count_by": {"type": "string"},
    }
    return [
        {
            "name": "station_map",
            "description": "PARTNER-DESCRIPTION-MAP",
            "inputSchema": {"type": "object", "properties": {"station": {"type": "string"}}},
        },
        {
            "name": "dataset_rows",
            "description": "PARTNER-DESCRIPTION-ROWS",
            "inputSchema": {
                "type": "object",
                "properties": rows_inputs,
                "required": ["station", "id"],
            },
        },
    ]


@dataclass(frozen=True)
class ToolErr:
    """A §4.5 tool error for :class:`Partner` to answer with."""

    code: str
    faults: tuple[tuple[str, str], ...] = ()
    message: str = "PARTNER-MESSAGE"
    fix: str = "PARTNER-FIX"


Handler = Callable[[dict[str, Any]], Any]


def _rpc(request_id: Any, result: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": request_id, "result": result})


class Partner:
    """Answers ``tools/list`` and ``tools/call`` like the partner's read address.

    ``handlers`` maps a tool to a function of the arguments. It returns a
    ``structuredContent`` dict, a :class:`ToolErr`, an ``httpx.Response``
    (sent as is, for refusals) or an awaitable of one of those. ``queue``
    holds one-off handlers used first, in order.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.listed = 0
        self.list_answer: httpx.Response | None = None
        self.handlers: dict[str, Handler] = {
            "station_map": lambda args: map_answer(),
            "dataset_rows": lambda args: rows_answer(),
        }
        self.queue: list[Handler] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["method"] == "tools/list":
            self.listed += 1
            if self.list_answer is not None:
                return self.list_answer
            return _rpc(body["id"], {"tools": tools_list()})
        name = body["params"]["name"]
        args = body["params"]["arguments"]
        self.calls.append((name, args))
        handler = self.queue.pop(0) if self.queue else self.handlers[name]
        answer = handler(args)
        if asyncio.iscoroutine(answer):
            answer = await answer
        if isinstance(answer, httpx.Response):
            return answer
        if isinstance(answer, ToolErr):
            error = {
                "code": answer.code,
                "message": answer.message,
                "fix": answer.fix,
                "faults": [{"path": p, "problem": q} for p, q in answer.faults],
            }
            structured: dict[str, Any] = {"error": error}
            return _rpc(
                body["id"],
                {"isError": True, "structuredContent": structured, "content": []},
            )
        text = json.dumps(answer)
        return _rpc(
            body["id"],
            {"structuredContent": answer, "content": [{"type": "text", "text": text}]},
        )


def refusal(status: int, code: str, retryable: bool) -> httpx.Response:
    return httpx.Response(status, json={"v": 1, "code": code, "retryable": retryable})


# --- the scripted model ----------------------------------------------------------


@dataclass(frozen=True)
class Call:
    """One tool call in a scripted turn."""

    name: str
    input: dict[str, Any]


def call(name: str, **tool_input: Any) -> Call:
    return Call(name, tool_input)


@dataclass(frozen=True)
class Stop:
    """Ends a scripted turn with this stop reason instead of the usual one."""

    reason: str


# The model hit its output cap: Strands raises MaxTokensReachedException.
MAX_TOKENS = Stop("max_tokens")


@dataclass(frozen=True)
class Seen:
    """What the model was shown on one call."""

    system_prompt: str | None
    messages: list[dict[str, Any]]
    tool_specs: list[dict[str, Any]]

    def text(self) -> str:
        """Every text the model was shown, as one string."""
        return json.dumps([self.system_prompt, self.messages, self.tool_specs], ensure_ascii=False)

    def tool_results(self) -> list[str]:
        out = []
        for message in self.messages:
            for block in message.get("content", []):
                if "toolResult" in block:
                    out.extend(c.get("text", "") for c in block["toolResult"]["content"])
        return out


# A turn: a list of text strings, Calls, exceptions to raise, events to wait
# on and a Stop; or a function of the model that returns such a list.
Turn = list[Any] | Callable[["ScriptedModel"], list[Any]]


class ScriptedModel(Model):
    """Plays back ``turns``, one per model call. With none left, it ends its turn."""

    def __init__(self, *turns: Turn, tokens_in: int = 100, tokens_out: int = 20) -> None:
        self.turns = list(turns)
        self.seen: list[Seen] = []
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out
        self._next_id = 0

    def update_config(self, **model_config: Any) -> None:  # pragma: no cover - unused
        pass

    def get_config(self) -> Any:
        return {}

    async def structured_output(  # pragma: no cover - unused
        self, output_model: Any, prompt: Any, system_prompt: Any = None, **kwargs: Any
    ) -> AsyncIterator[dict[str, Any]]:
        raise NotImplementedError
        yield {}

    async def stream(  # type: ignore[override]
        self,
        messages: Any,
        tool_specs: Any = None,
        system_prompt: str | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        self.seen.append(
            Seen(
                system_prompt=system_prompt,
                messages=copy.deepcopy(list(messages)),
                tool_specs=copy.deepcopy(list(tool_specs or [])),
            )
        )
        turn = self.turns.pop(0) if self.turns else []
        items = turn(self) if callable(turn) else turn
        for item in items:
            if isinstance(item, BaseException):
                raise item
            if isinstance(item, asyncio.Event):
                await item.wait()
        yield {"messageStart": {"role": "assistant"}}
        used_tool = False
        for item in items:
            if isinstance(item, str):
                yield {"contentBlockStart": {"start": {}}}
                yield {"contentBlockDelta": {"delta": {"text": item}}}
                yield {"contentBlockStop": {}}
            elif isinstance(item, Call):
                used_tool = True
                self._next_id += 1
                start = {"toolUse": {"name": item.name, "toolUseId": f"tool-{self._next_id}"}}
                yield {"contentBlockStart": {"start": start}}
                delta = {"toolUse": {"input": json.dumps(item.input)}}
                yield {"contentBlockDelta": {"delta": delta}}
                yield {"contentBlockStop": {}}
        stop = next((item.reason for item in items if isinstance(item, Stop)), None)
        yield {"messageStop": {"stopReason": stop or ("tool_use" if used_tool else "end_turn")}}
        usage = {
            "inputTokens": self.tokens_in,
            "outputTokens": self.tokens_out,
            "totalTokens": self.tokens_in + self.tokens_out,
        }
        yield {"metadata": {"usage": usage, "metrics": {"latencyMs": 1}}}


# --- submissions for the #656 check against the answers above -----------------------
# Kept plainly inside or plainly outside the check's rules, since its rule set is
# still being tightened: a count statement, which code words from the read (#694),
# a lower-case cell value, and a total cited in text (refused since #694).

TOTAL_STATEMENT: dict[str, Any] = {"count": {"read": "r2"}, "project": "project-a"}
# What code writes for TOTAL_STATEMENT over r2 read with ROWS (no filter, total 2).
COUNT_TEXT = "There are 2 reviews."
CELL_STATEMENT: dict[str, Any] = {
    "text": "A review is open.",
    "project": "project-a",
    "facts": [
        {
            "read": "r2",
            "kind": "cell",
            "row": "station-a/table-a/1",
            "column": "status",
            "value": "open",
        }
    ],
}
UNSUPPORTED_STATEMENT: dict[str, Any] = {
    "text": "99 reviews are open.",
    "project": "project-a",
    "facts": [{"read": "r2", "kind": "total", "value": 2}],
}
