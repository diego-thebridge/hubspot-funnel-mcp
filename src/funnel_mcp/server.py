"""MCP server entry point.

Local (stdio), demo data, no secrets:
    hubspot-funnel-mcp
    claude mcp add funnel -- uv run hubspot-funnel-mcp

Remote (streamable HTTP, e.g. Cloud Run): MCP_TRANSPORT=http plus the variables
in .env.example. Google login, email-based access control, response cache.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Mapping
from typing import Literal

from dotenv import load_dotenv
from fastmcp import FastMCP

from funnel_mcp import __version__, config, tools
from funnel_mcp.cache import ResponseCache, with_freshness

log = logging.getLogger("funnel_mcp")

INSTRUCTIONS = (
    "Read-only analytical tools over a HubSpot deal pipeline. Each tool answers "
    "one business question with fixed definitions; you cannot query the CRM "
    "directly. Rates are measured on mature cohorts (see `maturity_days`), so "
    "they lag on purpose. Every answer carries `data_as_of` and `data_source`; "
    "mention it if the data is synthetic."
)

REMOTE_ENV = ("BASE_URL", "GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET",
              "JWT_SIGNING_KEY")


def _logs_to_stdout() -> None:
    """Audit log to stdout (Cloud Run collects it). Remote only: in stdio
    mode stdout IS the MCP channel and must stay clean."""
    logger = logging.getLogger("funnel_mcp")
    if not logger.handlers:
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        logger.addHandler(h)
        logger.setLevel(logging.INFO)


def _session_storage(env: Mapping[str, str]):
    """Where OAuth client registrations and sessions live.

    Default: FastMCP's own storage, which is per instance. On a host that runs
    several instances or scales to zero (Cloud Run), set FIRESTORE_PROJECT so
    logins survive; sessions are then encrypted with OAUTH_STORAGE_KEY.
    """
    project = env.get("FIRESTORE_PROJECT")
    if not project:
        log.warning("OAuth sessions are per-instance; set FIRESTORE_PROJECT for multi-instance hosts")
        return None
    if not env.get("OAUTH_STORAGE_KEY"):
        raise SystemExit("FIRESTORE_PROJECT needs OAUTH_STORAGE_KEY (a Fernet key) to encrypt sessions")
    from cryptography.fernet import Fernet
    from key_value.aio.stores.firestore import FirestoreStore
    from key_value.aio.stores.firestore.store import (
        FirestoreV1CollectionSanitizationStrategy,
        FirestoreV1KeySanitizationStrategy,
    )
    from key_value.aio.wrappers.encryption import FernetEncryptionWrapper

    # Claude registers with a client_id that is a URL; unsanitised, its "/"
    # split the Firestore document path and login answered 500.
    store = FirestoreStore(
        project=project,
        default_collection=env.get("FIRESTORE_COLLECTION", "mcp-oauth"),
        key_sanitization_strategy=FirestoreV1KeySanitizationStrategy(),
        collection_sanitization_strategy=FirestoreV1CollectionSanitizationStrategy(),
    )
    return FernetEncryptionWrapper(store, fernet=Fernet(env["OAUTH_STORAGE_KEY"]))


def _remote(env: Mapping[str, str]) -> FastMCP:
    from fastmcp.server.auth.providers.google import GoogleProvider

    from funnel_mcp.access import AccessControl, read_lists

    if not env.get("HUBSPOT_TOKEN"):
        # A public endpoint serving synthetic numbers to real users is worse
        # than no endpoint.
        raise SystemExit("Remote mode without HUBSPOT_TOKEN: refusing to serve demo data.")
    missing = [v for v in REMOTE_ENV if not env.get(v)]
    if missing:
        raise SystemExit("Remote mode: missing environment variables: " + ", ".join(missing))
    try:
        lists = read_lists(env)
    except RuntimeError as e:
        raise SystemExit(f"Remote mode: {e}") from e

    _logs_to_stdout()
    cfg = config.load_config()["remote"]
    auth = GoogleProvider(
        client_id=env["GOOGLE_OAUTH_CLIENT_ID"],
        client_secret=env["GOOGLE_OAUTH_CLIENT_SECRET"],
        base_url=env["BASE_URL"],
        required_scopes=["openid", "https://www.googleapis.com/auth/userinfo.email"],
        jwt_signing_key=env["JWT_SIGNING_KEY"],
        client_storage=_session_storage(env),
        # Only the documented callbacks of Claude's connectors. Patterns like
        # http://localhost:* would open registration to any local process.
        allowed_client_redirect_uris=cfg["redirect_uris"],
        # "consent" keeps the refresh token coming; without it the session
        # dies when the access token expires (~1h).
        extra_authorize_params={"prompt": "consent select_account"},
    )
    mcp = FastMCP("hubspot-funnel", version=__version__, instructions=INSTRUCTIONS, auth=auth)
    mcp.add_middleware(AccessControl(lists, cfg["allowed_domains"], cfg["restricted_tools"]))
    cache = ResponseCache(int(cfg["cache_minutes"]))
    for fn in tools.TOOLS:
        mcp.tool()(with_freshness(fn, cache))
    return mcp


def build_server(mode: Literal["local", "remote"], env: Mapping[str, str] = os.environ) -> FastMCP:
    """local: stdio, no login, no cache. remote: Google login + access + cache."""
    if mode == "remote":
        return _remote(env)
    mcp = FastMCP("hubspot-funnel", version=__version__, instructions=INSTRUCTIONS)
    for fn in tools.TOOLS:
        mcp.tool()(with_freshness(fn))
    return mcp


def main(env: Mapping[str, str] | None = None) -> None:
    load_dotenv()
    env = os.environ if env is None else env
    if env.get("MCP_TRANSPORT", "stdio") == "http":
        server = build_server("remote", env)
        # Stateless: streamable-HTTP sessions live in each instance's memory,
        # and Cloud Run spreads (and stops) instances between requests.
        server.run(transport="http", host="0.0.0.0", port=int(env.get("PORT", 8080)),
                   stateless_http=True)
    else:
        build_server("local", env).run()


if __name__ == "__main__":
    main()
