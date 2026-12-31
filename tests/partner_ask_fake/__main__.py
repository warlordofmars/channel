# Copyright (c) 2026 John Carter. All rights reserved.
"""Run the fake partner as a local server: ``python -m tests.partner_ask_fake --port 8790``.

It binds 127.0.0.1 only, serves the key set, the swap and the read address
under ``http://127.0.0.1:<port>``, and adds one dev-only route,
``POST /dev/pass1`` (body ``{"sub": "..."}``, optional), which mints a pass 1
for a made-up person, since there is no partner browser session here.

Channel's settings for it, shared secret included, go to a file readable by
its owner only. The secret itself is never printed.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

from tests.partner_ask_fake.data import DEFAULT_NOW, default_data
from tests.partner_ask_fake.partner import FakePartner
from tests.partner_ask_fake.server import asgi_app

HOST = "127.0.0.1"
DEFAULT_PORT = 8790
DEFAULT_CHANNEL_PORT = 8002


def _write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.partner_ask_fake", description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--ask-address",
        default=f"http://{HOST}:{DEFAULT_CHANNEL_PORT}/api/ask",
        help="Channel's ask address, pass 1's aud (default: %(default)s)",
    )
    parser.add_argument("--app-origin", help="the partner app's browser origin (default: issuer)")
    parser.add_argument(
        "--now", default=DEFAULT_NOW, help="the answers' clock (default: %(default)s)"
    )
    parser.add_argument(
        "--settings-file", type=Path, help="where to write Channel's settings (default: a temp dir)"
    )
    args = parser.parse_args(argv)

    issuer = f"http://{HOST}:{args.port}"
    fake = FakePartner(
        issuer=issuer,
        ask_address=args.ask_address,
        app_origin=args.app_origin or issuer,
        data=default_data(args.now),
        dev_routes=True,
    )
    settings_file = args.settings_file or (
        Path(tempfile.mkdtemp(prefix="partner-ask-fake-")) / "settings.json"
    )
    _write_private(settings_file, fake.settings_json())

    print(
        f"Fake partner (contract v1, made-up data) on {issuer}\n"
        f"  issuer        {issuer}\n"
        f"  key set       {fake.jwks_url}\n"
        f"  swap          {fake.swap_url}\n"
        f"  read address  {fake.mcp_url}\n"
        f'  dev pass 1    POST {issuer}/dev/pass1  (body: {{"sub": "person-a"}})\n'
        f"  ask address   {fake.ask_address}  (pass 1's aud)\n"
        f"\n"
        f"Channel's settings, with the shared secret, are in {settings_file} (mode 0600).\n"
        f"Point Channel's ask app at this fake with:\n"
        f'  export CHANNEL_PARTNER_ASK_SETTINGS="$(cat {settings_file})"\n'
        f"  uv run uvicorn channel.partner_ask.app:app --host {HOST} "
        f"--port {DEFAULT_CHANNEL_PORT}\n",
        flush=True,
    )

    import uvicorn

    uvicorn.run(asgi_app(fake), host=HOST, port=args.port, log_level="warning", access_log=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
