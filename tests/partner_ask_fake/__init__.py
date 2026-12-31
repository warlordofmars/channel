# Copyright (c) 2026 John Carter. All rights reserved.
"""A stand-in partner for the partner-ask path (contract v1, #662 item 9).

Made-up data only. See :mod:`tests.partner_ask_fake.partner` for the fake
itself, :mod:`tests.partner_ask_fake.data` for what it serves and
:mod:`tests.partner_ask_fake.query` for how its two read tools answer.

In-process::

    fake = FakePartner()
    swap = await fake.swap()                      # Channel's real swap_pass
    async with fake.read_client(swap.token) as reads:
        await reads.list_tools()                  # Channel's real ReadClient
        answer = await reads.call("dataset_rows", {"station": "station-a", "id": "table-a"})

    with fake.wired(channel.partner_ask.app):     # Channel's ask app, end to end
        ...

As a local server: ``uv run python -m tests.partner_ask_fake --port 8790``.
"""

from tests.partner_ask_fake.data import (
    PLANTED_ORDERS,
    Clock,
    PartnerData,
    Station,
    Table,
    default_data,
    planted_orders_data,
)
from tests.partner_ask_fake.partner import (
    DEFAULT_ASK_ADDRESS,
    DEFAULT_ISSUER,
    DEFAULT_SUB,
    FAULTS,
    TOOLS,
    Call,
    FakePartner,
)

__all__ = [
    "DEFAULT_ASK_ADDRESS",
    "DEFAULT_ISSUER",
    "DEFAULT_SUB",
    "FAULTS",
    "PLANTED_ORDERS",
    "TOOLS",
    "Call",
    "Clock",
    "FakePartner",
    "PartnerData",
    "Station",
    "Table",
    "default_data",
    "planted_orders_data",
]
