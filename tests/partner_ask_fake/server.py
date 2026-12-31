# Copyright (c) 2026 John Carter. All rights reserved.
"""The fake partner as a tiny ASGI app, for a local server (manual and CH-6 runs).

The same :meth:`FakePartner.handle` serves both this and the in-process
``httpx.MockTransport``, so the two can't drift. Run it with
``python -m tests.partner_ask_fake``, which binds 127.0.0.1 only.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from tests.partner_ask_fake.partner import FakePartner

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

MAX_BODY_BYTES = 1024 * 1024  # read no further; the fake answers 413 past 64 KB anyway


def asgi_app(fake: FakePartner) -> ASGIApp:
    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            while True:
                message = await receive()
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        body = bytearray()
        while True:
            message = await receive()
            body.extend(message.get("body", b""))
            if not message.get("more_body") or len(body) > MAX_BODY_BYTES:
                break
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        client = scope.get("client") or ("unknown", 0)
        reply = await fake.handle(scope["method"], scope["path"], headers, bytes(body), client[0])
        await send(
            {
                "type": "http.response.start",
                "status": reply.status,
                "headers": [
                    (key.encode("latin-1"), value.encode("latin-1"))
                    for key, value in {
                        **reply.headers,
                        "content-length": str(len(reply.body)),
                    }.items()
                ],
            }
        )
        await send({"type": "http.response.body", "body": reply.body})

    return app
