"""
Integrations and the hourly API limit (WP2 §10, D37).

Called from the request guard, so after Frappe has signed the caller in (auth_hooks, F6).

Only calls made by the client's own systems are gated and counted: an API key, a Frappe
OAuth token, or a JWT issued to anything but our mobile app. Screens, portals and the mobile
app are never touched (D30, D37). Frappe's site-wide ``rate_limit`` is not used, because it
would slow the screens too.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import audit, checks, messages

INTEGRATIONS = "platform.integrations"
LIMIT_KEY = "platform.api_calls_per_hour"


def request_kind() -> str:
    """``"session"``, ``"mobile"`` or ``"integration"`` for the current request."""
    request = getattr(frappe.local, "request", None)
    header = (request.headers.get("Authorization") or "") if request is not None else ""
    if not header:
        return "session"

    auth = getattr(frappe.local, "ticktix_auth", None) or {}
    if auth.get("kind") == "jwt":
        return "mobile" if _is_mobile_client(auth.get("client")) else "integration"

    # "token key:secret", "Basic ...", or a Frappe OAuth bearer token
    return "integration"


def _is_mobile_client(client: str | None) -> bool:
    """The mobile app's client ID is ``ticktix_mobile_client_id`` in the auth config (C-14)."""
    if not client:
        return False
    try:
        from frappe_ticktix.config.config_manager import get_auth_config

        mobile = get_auth_config().get("ticktix_mobile_client_id")
    except Exception:
        return False
    return bool(mobile) and str(client) == str(mobile)


def counter_key(now: datetime) -> str:
    """This site's counter for the clock hour ``now`` falls in."""
    return frappe.cache.make_key(f"ticktix:api:{now:%Y%m%d%H}")


def check() -> None:
    """Refuse an integration call the plan does not allow, and count it against the hour."""
    if request_kind() != "integration":
        return

    if not checks.has_feature(INTEGRATIONS):
        audit.record_refusal(audit.REFUSAL_FEATURE, INTEGRATIONS)
        checks.refuse_feature(INTEGRATIONS)

    limit = checks.get_limit(LIMIT_KEY)
    if not limit or limit.get("value") is None:
        return

    now = datetime.now()
    key = counter_key(now)
    count = frappe.cache.incrby(key, 1)
    if count == 1:
        frappe.cache.expire(key, 7200)

    if count > int(limit["value"]):
        next_hour = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        headers = getattr(frappe.local, "response_headers", None)
        if headers is not None:
            headers["Retry-After"] = str(max(1, int((next_hour - now).total_seconds())))
        # One refusal counted per hour, not one per call.
        if count == int(limit["value"]) + 1:
            audit.record_refusal(audit.REFUSAL_LIMIT, LIMIT_KEY)
        raise frappe.TooManyRequestsError(messages.render("M1", feature=_("More API calls this hour")))
