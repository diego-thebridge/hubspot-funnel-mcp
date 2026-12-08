"""Who can use the remote server, and who can see tools that name people.

Identity comes from Google OAuth (verified email). Three gates:
1. the email domain must be one of `remote.allowed_domains` (exact match);
2. if ALLOWED_EMAILS is non-empty, only those people get in (a pilot);
3. tools in `remote.restricted_tools` are hidden from everyone except
   PRIVILEGED_EMAILS — hidden, not just refused, so the model doesn't keep
   offering them.

Fails closed: no token, unverified email or anything odd means no access.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext

logger = logging.getLogger("funnel_mcp.access")

Level = Literal["outside_domain", "outside_pilot", "member", "privileged"]

MESSAGES = {
    "outside_domain": "This connector is only available to accounts of the organisation.",
    "outside_pilot": "This connector is in a pilot and your account doesn't have access yet.",
    "restricted": "This tool shows data about individual people and is restricted.",
}


@dataclass(frozen=True)
class Lists:
    pilot: frozenset[str] | None  # None = no pilot: the whole domain gets in
    privileged: frozenset[str]


def _parse(value: str) -> frozenset[str]:
    return frozenset(p.strip().lower() for p in value.split(",") if p.strip())


def read_lists(env: Mapping[str, str]) -> Lists:
    """ALLOWED_EMAILS and PRIVILEGED_EMAILS must both be *defined* (they may be
    empty). A forgotten secret must not silently open the pilot to everyone."""
    for var in ("ALLOWED_EMAILS", "PRIVILEGED_EMAILS"):
        if var not in env:
            raise RuntimeError(f"missing environment variable {var}")
    pilot = _parse(env["ALLOWED_EMAILS"])
    return Lists(pilot=pilot or None, privileged=_parse(env["PRIVILEGED_EMAILS"]))


def _email(claims: dict | None) -> str:
    e = (claims or {}).get("email")
    return e.strip().lower() if isinstance(e, str) else ""


def _verified(value: object) -> bool:
    """Google's tokeninfo sends email_verified as the STRING "true"; sometimes
    it's a bool. Only True and "true" count — not 1, not "yes"."""
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def level(claims: dict | None, lists: Lists, domains: list[str]) -> Level:
    email = _email(claims)
    if not claims or not _verified(claims.get("email_verified")) or "@" not in email:
        return "outside_domain"
    # Exact domain match, never endswith: x@evil-example.com is not example.com.
    if email.rsplit("@", 1)[1] not in {d.lower() for d in domains}:
        return "outside_domain"
    if email in lists.privileged:
        return "privileged"
    if lists.pilot is not None and email not in lists.pilot:
        return "outside_pilot"
    return "member"


class AccessControl(Middleware):
    def __init__(self, lists: Lists, domains: list[str], restricted: list[str],
                 messages: Mapping[str, str] | None = None):
        self.lists = lists
        self.domains = list(domains)
        self.restricted = frozenset(restricted)
        self.messages = {**MESSAGES, **(messages or {})}

    def _who(self) -> tuple[str, Level]:
        token = get_access_token()
        claims = token.claims if token else None
        return _email(claims), level(claims, self.lists, self.domains)

    async def on_list_tools(self, context: MiddlewareContext, call_next: CallNext):
        _, lvl = self._who()
        if lvl == "outside_domain":
            return []
        tools = await call_next(context)
        if lvl == "privileged":
            return tools
        # outside_pilot still sees the public tools: with an empty list the model
        # would never call anything and the pilot message would never be shown.
        return [t for t in tools if t.name not in self.restricted]

    async def on_call_tool(self, context: MiddlewareContext, call_next: CallNext):
        email, lvl = self._who()
        tool = context.message.name
        logger.info("%s · %s · %s · %s", email or "-", tool, context.message.arguments, lvl)
        if lvl in ("outside_domain", "outside_pilot"):
            raise ToolError(self.messages[lvl])
        if lvl != "privileged" and tool in self.restricted:
            raise ToolError(self.messages["restricted"])
        return await call_next(context)
