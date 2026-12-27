"""
The contract between ``frappe_ticktix`` (every site) and ``ticktix_control`` (our ERP).

This module is the single definition of the two payloads that cross between them, and of the
signing scheme that authenticates both. ``ticktix_control`` imports this module rather than
keeping its own copy, so the two apps can never disagree.

Both payloads carry ``schema_version``. A receiver that does not know the version treats the
message as unreadable (BR-15.3) rather than guessing at it.

Technical notes §2.1 (plan payload) and §7.4 (usage report and signing).
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone
from typing import Any

SCHEMA_VERSION = 1

#: Versions a site or our ERP will still accept. Add to this when the schema moves, and only
#: drop a version once every site has been seen reporting a newer one.
SUPPORTED_SCHEMA_VERSIONS = frozenset({1})

# --------------------------------------------------------------------------------------
# Signing
# --------------------------------------------------------------------------------------

HEADER_SITE = "X-Ticktix-Site"
HEADER_TIMESTAMP = "X-Ticktix-Timestamp"
HEADER_SIGNATURE = "X-Ticktix-Signature"

#: A request whose clock is further out than this is refused, so a captured request cannot be
#: replayed later (TN §7.4).
MAX_CLOCK_SKEW = timedelta(minutes=10)


class SignatureError(Exception):
    """The signature, the site id or the timestamp on a request did not hold up."""


def canonical_body(payload: Any) -> bytes:
    """Render a payload to the exact bytes that get signed and sent.

    Signing has to happen over the bytes on the wire, so both ends must serialise
    identically: sorted keys, no incidental whitespace, UTF-8.
    """
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """Return the hex HMAC-SHA256 of ``timestamp + "." + body``, keyed with the site secret."""
    if not secret:
        raise SignatureError("No site secret is configured")
    message = timestamp.encode("utf-8") + b"." + body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def signed_headers(site_id: str, secret: str, payload: Any) -> tuple[dict[str, str], bytes]:
    """Build the headers and body for an outgoing signed call.

    Returns the headers and the exact body bytes to send. Send those bytes, not a re-dump of
    the payload, or the signature will not match.
    """
    body = canonical_body(payload)
    timestamp = datetime.now(timezone.utc).isoformat()
    headers = {
        "Content-Type": "application/json",
        HEADER_SITE: site_id,
        HEADER_TIMESTAMP: timestamp,
        HEADER_SIGNATURE: sign(secret, timestamp, body),
    }
    return headers, body


def verify(
    secret: str,
    timestamp: str,
    signature: str,
    body: bytes,
    *,
    now: datetime | None = None,
    accept_also: str | None = None,
) -> str:
    """Raise :class:`SignatureError` unless the signature and the clock both hold up.

    ``accept_also`` is the previous secret during a rotation. Both are accepted for 24 hours
    so a site is never locked out mid-rotation (TN §7.4).

    Returns the secret that matched, so a reply can be signed with the secret the caller
    holds: during a rotation that may still be the previous one (WP4 §5.1).
    """
    if not timestamp or not signature:
        raise SignatureError("The request is not signed")

    try:
        sent_at = datetime.fromisoformat(timestamp)
    except ValueError:
        raise SignatureError("The timestamp is not a valid ISO time")

    if sent_at.tzinfo is None:
        sent_at = sent_at.replace(tzinfo=timezone.utc)

    now = now or datetime.now(timezone.utc)
    if abs(now - sent_at) > MAX_CLOCK_SKEW:
        raise SignatureError("The request clock is more than 10 minutes out")

    candidates = [secret] + ([accept_also] if accept_also else [])
    for candidate in candidates:
        if not candidate:
            continue
        # compare_digest, so a wrong signature cannot be narrowed down by timing
        if hmac.compare_digest(sign(candidate, timestamp, body), signature):
            return candidate

    raise SignatureError("The signature does not match")


def signed_reply(site_id: str, secret: str, message: Any) -> tuple[dict[str, str], bytes]:
    """Headers and body for our ERP's signed reply: ``{"message": ...}``, signed like a request.

    The site refuses a reply that is not signed with its own secret (WP1 §4.2, code review
    CS-3), so a wrong URL, a DNS fault or a man-in-the-middle cannot serve it a plan.
    """
    return signed_headers(site_id, secret, {"message": message})


def verify_reply(
    site_id: str,
    secret: str,
    headers: Any,
    body: bytes,
    *,
    accept_also: str | None = None,
    now: datetime | None = None,
) -> Any:
    """Check a signed reply from our ERP and return its ``message``, or raise.

    Raises :class:`SignatureError` if the reply is unsigned, signed for another site, signed
    with the wrong secret or more than 10 minutes old, and :class:`PayloadError` if the body
    is not JSON with a ``message``.
    """
    if (headers.get(HEADER_SITE) or "") != site_id:
        raise SignatureError("The reply is not for this site")

    verify(
        secret,
        headers.get(HEADER_TIMESTAMP) or "",
        headers.get(HEADER_SIGNATURE) or "",
        body,
        now=now,
        accept_also=accept_also,
    )

    try:
        parsed = json.loads(body)
    except ValueError:
        raise PayloadError("The reply is not JSON")

    if not isinstance(parsed, dict) or "message" not in parsed:
        raise PayloadError("The reply carries no message")

    return parsed["message"]


# --------------------------------------------------------------------------------------
# The plan payload: our ERP -> site
# --------------------------------------------------------------------------------------

#: Subscription states, in the order of BR-8. ``trial`` is not a state here: a trial is an
#: active subscription whose plan our ERP has already swapped (TN §2.1).
STATES = ("active", "grace", "read_only", "suspended", "closed")

#: How a limit behaves when it is reached (BR-6). The plan carries the behaviour, so the
#: BR-6 table is a default held in ``ticktix_control``, never an ``if`` in a guard.
BEHAVIOURS = ("unlimited", "soft", "metered", "hard")

#: Hosting kinds. Server-side code needs ``dedicated``, whatever a contract says (D15).
HOSTING = ("shared", "dedicated")


#: Trial statuses (TN §2.1, D32).
TRIAL_STATUSES = ("active", "converted", "ended")

#: Why a site is paused, when it is (WP1 §4.1, WP4 §4.5). Absent or null otherwise.
PAUSE_REASONS = ("unpaid", "inactive")


def empty_plan() -> dict[str, Any]:
    """The payload shape for a site that has never been given a plan.

    Nothing is on, so banner B8 shows and no feature resolves. It is deliberately not
    "everything off" as a failure mode either: a site only lands here before its first
    successful fetch, never because a fetch failed (BR-15.3).
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "plan_ref": None,
        "issued_at": None,
        "products": {},
        "features": [],
        "limits": {},
        "overrides": [],
        "trials": [],
        "pending_changes": [],
        "payroll_finish_until": None,
        "subscription": {
            "state": "active",
            "billing": None,
            "due_date": None,
            "grace_end": None,
            "readonly_end": None,
            "clock_paused_until": None,
            "reason": None,
            "paid_until": None,
            "invoice": None,
        },
        "staff_org_id": None,
        "staff": [],
        "contacts": {},
        "brand": {"name": "Ticktix"},
        "hosting": "shared",
        "provisioned": False,
    }


#: Every top-level key the plan payload may carry, with the type expected (TN §2.1, WP1
#: §4.1). Used to validate an incoming payload before it is cached, so a malformed response
#: never replaces a good plan. Unknown extra keys are ignored, for forward compatibility.
PLAN_FIELDS: dict[str, type | tuple[type, ...]] = {
    "schema_version": int,
    "plan_ref": (str, type(None)),
    "issued_at": (str, type(None)),
    "products": dict,
    "features": list,
    "limits": dict,
    "overrides": list,
    "trials": list,
    "pending_changes": list,
    "payroll_finish_until": (str, type(None)),
    "subscription": dict,
    "staff_org_id": (str, type(None)),
    "staff": list,
    "contacts": dict,
    "brand": dict,
    "hosting": str,
}

_OPTIONAL_STR = (str, type(None))


class PayloadError(Exception):
    """A payload arrived that cannot be trusted, so the previous cache stays in force."""


def limit_rows(value: Any) -> list[dict[str, Any]]:
    """A limit's value as a list of rows.

    ``limits`` is an object keyed by limit key. The value is one object, or a list of objects
    when a key has a site-wide row and per-company rows (D34, agreed WP1/WP4 6 Dec 2026).
    """
    if isinstance(value, list):
        return value
    return [value]


def validate_plan_payload(payload: Any) -> dict[str, Any]:
    """Check an incoming plan payload and return it, or raise :class:`PayloadError`.

    Deliberately strict. A plan we cannot read is better treated as a failed fetch, which
    falls back to the cached plan, than applied half-understood (WP1 §4.1).
    """
    if not isinstance(payload, dict):
        raise PayloadError("The plan is not an object")

    version = payload.get("schema_version")
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        raise PayloadError(f"Unknown plan schema version {version!r}")

    payload = _upgrade_older_fields(payload)

    for field, expected in PLAN_FIELDS.items():
        if field not in payload:
            # A field we did not get keeps its empty default rather than failing the whole
            # plan, except schema_version, which is checked above.
            continue
        if not isinstance(payload[field], expected):
            raise PayloadError(f"Field {field!r} has the wrong type")

    hosting = payload.get("hosting", "shared")
    if hosting not in HOSTING:
        raise PayloadError(f"Unknown hosting kind {hosting!r}")

    _validate_limits(payload.get("limits") or {})
    _validate_trials(payload.get("trials") or [])
    _validate_pending_changes(payload.get("pending_changes") or [])
    _validate_subscription(payload.get("subscription") or {})
    _validate_staff(payload.get("staff") or [])

    merged = empty_plan()
    subscription = {**merged["subscription"], **(payload.get("subscription") or {})}
    merged.update(payload)
    merged["subscription"] = subscription
    merged["provisioned"] = True
    return merged


def _upgrade_older_fields(payload: dict[str, Any]) -> dict[str, Any]:
    """Read the shapes an older ``ticktix_control`` sent, so a site and our ERP deployed a few
    minutes apart still understand each other. Still schema_version 1.

    * ``trial`` (one object or null) became ``trials`` (a list, D32);
    * ``staff`` entries were strings: ``"zitadel:<id>"`` becomes a row, and anything else (an
      email) is dropped, because staff are never recognised by email (D27, code review CS-4).
    """
    payload = dict(payload)

    if "trials" not in payload and "trial" in payload:
        old = payload.pop("trial")
        payload["trials"] = [old] if isinstance(old, dict) else []

    staff = payload.get("staff")
    if isinstance(staff, list) and any(isinstance(entry, str) for entry in staff):
        rows = []
        for entry in staff:
            if isinstance(entry, str):
                if entry.startswith("zitadel:") and entry.split(":", 1)[1]:
                    rows.append({"zitadel_id": entry.split(":", 1)[1], "valid_until": None})
                continue
            rows.append(entry)
        payload["staff"] = rows

    return payload


def _validate_limits(limits: dict[str, Any]) -> None:
    for key, value in limits.items():
        if not isinstance(value, dict | list) or (isinstance(value, list) and not value):
            raise PayloadError(f"Limit {key!r} is not an object or a list of objects")

        companies = set()
        for row in limit_rows(value):
            if not isinstance(row, dict):
                raise PayloadError(f"Limit {key!r} has a row that is not an object")
            behaviour = row.get("behaviour", "hard")
            if behaviour not in BEHAVIOURS:
                raise PayloadError(f"Limit {key!r} has unknown behaviour {behaviour!r}")
            company = row.get("company")
            if not isinstance(company, _OPTIONAL_STR):
                raise PayloadError(f"Limit {key!r} has a company that is not text")
            # A whole percentage, 1 to 100 (WP1 §4.1: int), never the old 0.8 fraction.
            warn_at_pct = row.get("warn_at_pct")
            if warn_at_pct is not None and not (
                isinstance(warn_at_pct, int)
                and not isinstance(warn_at_pct, bool)
                and 1 <= warn_at_pct <= 100
            ):
                raise PayloadError(f"Limit {key!r} has warn_at_pct out of range")
            # A key may appear once without a company and once per company (D34).
            if (company or "") in companies:
                raise PayloadError(f"Limit {key!r} has two rows for the same company")
            companies.add(company or "")


def _validate_trials(trials: list[Any]) -> None:
    for trial in trials:
        if not isinstance(trial, dict):
            raise PayloadError("A trial is not an object")
        if not trial.get("product"):
            raise PayloadError("A trial has no product")
        if trial.get("status") not in TRIAL_STATUSES:
            raise PayloadError(f"A trial has unknown status {trial.get('status')!r}")
        for field in ("plan", "ends_on", "previous_plan"):
            if not isinstance(trial.get(field), _OPTIONAL_STR):
                raise PayloadError(f"Trial field {field!r} has the wrong type")


def _validate_pending_changes(changes: list[Any]) -> None:
    for change in changes:
        if not isinstance(change, dict):
            raise PayloadError("A pending change is not an object")
        if not change.get("product") or not change.get("plan") or not change.get("on"):
            raise PayloadError("A pending change needs product, plan and on")


def _validate_subscription(subscription: dict[str, Any]) -> None:
    state = subscription.get("state", "active")
    if state not in STATES:
        raise PayloadError(f"Unknown subscription state {state!r}")

    reason = subscription.get("reason")
    if reason is not None and reason not in PAUSE_REASONS:
        raise PayloadError(f"Unknown pause reason {reason!r}")

    for field in ("billing", "due_date", "grace_end", "readonly_end", "clock_paused_until",
                  "paid_until"):
        if not isinstance(subscription.get(field), _OPTIONAL_STR):
            raise PayloadError(f"Subscription field {field!r} has the wrong type")

    invoice = subscription.get("invoice")
    if invoice is None:
        return
    if not isinstance(invoice, dict):
        raise PayloadError("subscription.invoice is not an object")
    if not invoice.get("number") or not isinstance(invoice.get("number"), str):
        raise PayloadError("subscription.invoice has no number")
    if not isinstance(invoice.get("amount"), int | float) or isinstance(invoice.get("amount"), bool):
        raise PayloadError("subscription.invoice.amount is not a number")
    if not invoice.get("currency") or not isinstance(invoice.get("currency"), str):
        raise PayloadError("subscription.invoice has no currency")
    for field in ("due_date", "pay_url"):
        if not isinstance(invoice.get(field), _OPTIONAL_STR):
            raise PayloadError(f"subscription.invoice.{field} has the wrong type")


def _validate_staff(staff: list[Any]) -> None:
    for row in staff:
        if not isinstance(row, dict):
            raise PayloadError("A staff row is not an object")
        if not row.get("zitadel_id") or not isinstance(row.get("zitadel_id"), str):
            # Staff are recognised by their Zitadel ID only, never email (D27).
            raise PayloadError("A staff row has no zitadel_id")
        for field in ("email", "level", "via", "valid_until"):
            if not isinstance(row.get(field), _OPTIONAL_STR):
                raise PayloadError(f"Staff field {field!r} has the wrong type")


# --------------------------------------------------------------------------------------
# The usage report: site -> our ERP
# --------------------------------------------------------------------------------------


def usage_report(
    *,
    plan_ref: str | None,
    from_date: str,
    to_date: str,
    readings: list[dict[str, Any]],
    events: list[dict[str, Any]] | None = None,
    last_client_login: str | None = None,
    app_version: str | None = None,
    refused_actions: list[dict[str, Any]] | None = None,
    notices: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a usage report body (TN §7.4, WP3 §9.1).

    ``readings`` are daily counts: ``{"date", "key", "company", "value"}``. ``events`` carry
    the peak-at-the-same-moment figures the daily readings cannot express:
    ``{"key", "peak_value", "peak_at"}``. ``refused_actions`` are
    ``{"day", "key", "count", "users"}`` (alert A2) and ``notices`` are threshold crossings
    ``{"key", "company", "kind", "value", "limit", "blocks", "at"}`` (alerts A1, A6).

    Counts only. No names and no other personal data ever go into a report (§11 privacy).
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "plan_ref": plan_ref,
        "from": from_date,
        "to": to_date,
        "readings": readings,
        "events": events or [],
        "last_client_login": last_client_login,
        "app_version": app_version,
        "refused_actions": refused_actions or [],
        "notices": notices or [],
    }


def validate_usage_report(payload: Any) -> dict[str, Any]:
    """Check an incoming usage report on our ERP, or raise :class:`PayloadError`."""
    if not isinstance(payload, dict):
        raise PayloadError("The usage report is not an object")

    if payload.get("schema_version") not in SUPPORTED_SCHEMA_VERSIONS:
        raise PayloadError(f"Unknown usage schema version {payload.get('schema_version')!r}")

    readings = payload.get("readings")
    if not isinstance(readings, list):
        raise PayloadError("readings is not a list")

    for reading in readings:
        if not isinstance(reading, dict):
            raise PayloadError("A reading is not an object")
        if not reading.get("date") or not reading.get("key"):
            raise PayloadError("A reading is missing its date or key")
        if not isinstance(reading.get("value"), int | float):
            raise PayloadError(f"Reading {reading.get('key')!r} has a non-numeric value")

    events = payload.get("events") or []
    if not isinstance(events, list):
        raise PayloadError("events is not a list")

    refused = payload.get("refused_actions") or []
    if not isinstance(refused, list):
        raise PayloadError("refused_actions is not a list")
    for row in refused:
        if not isinstance(row, dict) or not row.get("day") or not row.get("key"):
            raise PayloadError("A refused action is missing its day or key")
        for field in ("count", "users"):
            if not isinstance(row.get(field), int) or isinstance(row.get(field), bool):
                raise PayloadError(f"Refused action {row.get('key')!r} has a non-integer {field}")

    notices = payload.get("notices") or []
    if not isinstance(notices, list):
        raise PayloadError("notices is not a list")
    for row in notices:
        if not isinstance(row, dict) or not row.get("key") or not row.get("kind"):
            raise PayloadError("A notice is missing its key or kind")
        if not isinstance(row.get("value"), int | float):
            raise PayloadError(f"Notice {row.get('key')!r} has a non-numeric value")

    return payload
