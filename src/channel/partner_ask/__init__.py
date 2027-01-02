# Copyright (c) 2026, 2027 John Carter. All rights reserved.
"""The partner ask path: answering a partner app's questions from its own data.

A separate, least-privilege path, apart from Channel's chats. The trust
decisions are in ADR-0012 (``docs/adr/0012-partner-app-ask.md``), and the
wire contract with the partner is ``docs/contracts/partner-ask-v2.md``.
Nothing here may name or address a real partner: those details live only
in the private settings entry that :mod:`channel.partner_ask.settings`
reads.
"""
