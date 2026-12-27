"""
The audit trail: what was refused, and what Ticktix staff did under bypass.

The authoritative log is ``Ticktix Entitlement Log`` on our ERP, kept for at least three years
(BR-12.3). It is **not** a doctype on the client's site, because a client's System Manager
could delete rows from one.

So the site keeps a rollup and ships it with the usage report. A rollup, not a row per event,
for two reasons: a client hitting a gated screen in a loop must not be able to fill our
database, and the report carries counts only, never names or other personal data (§11 privacy).

Two things are recorded:

* **refusals** — a feature refused, a cap refused, a write refused in read-only. These drive
  alert A2, "a client keeps trying a feature that is not in their plan", which is a sales
  signal as much as an audit record (BR-11.1).
* **staff bypass** — every create or edit Ticktix staff make while bypassing a limit
  (BR-12.1). Counted by key and by staff member, so an action is always attributable.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

import frappe

#: Rollups live in Redis for speed and are flushed to a file so a restart does not lose them.
REDIS_REFUSALS = "ticktix:entitlements:refusals"
REDIS_BYPASS = "ticktix:entitlements:bypass"
#: Who was refused, by day and key, so the report can say how many people (``users``) without
#: ever sending who (WP3 §9.1, alert A2). Kept on this site only.
REDIS_REFUSED_USERS = "ticktix:entitlements:refused_users"

SPOOL_DIRNAME = "ticktix"
SPOOL_FILENAME = "audit-spool.json"

#: Kinds of refusal, so our ERP can tell a sales signal from an unpaid-account one.
REFUSAL_FEATURE = "feature_not_in_plan"
REFUSAL_LIMIT = "limit_reached"
REFUSAL_READ_ONLY = "read_only"
REFUSAL_SUSPENDED = "suspended"
REFUSAL_FROZEN = "record_frozen"
REFUSAL_STAFF_ONLY = "staff_only"


def _spool_path() -> str:
    directory = frappe.get_site_path(SPOOL_DIRNAME)
    os.makedirs(directory, exist_ok=True)
    return os.path.join(directory, SPOOL_FILENAME)


def _bump(bucket: str, field: str, by: int = 1) -> None:
    """Add to a counter, in Redis if it is there and on disk if it is not.

    Never raises. An audit write must not be able to fail the action it is recording, in
    either direction: a refusal still refuses, and an allowed action still goes through.
    """
    now = datetime.now(timezone.utc).isoformat()
    try:
        cache = frappe.cache()
        rollup = cache.get_value(bucket) or {}
        entry = rollup.get(field) or {"count": 0, "first_at": now}
        entry["count"] += by
        entry["last_at"] = now
        rollup[field] = entry
        # No expiry: the usage reporter clears it once our ERP has the figures.
        cache.set_value(bucket, rollup)
    except Exception:
        try:
            _bump_on_disk(bucket, field, now, by)
        except Exception:
            pass


def _bump_on_disk(bucket: str, field: str, now: str, by: int = 1) -> None:
    path = _spool_path()
    spool: dict[str, Any] = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as handle:
                spool = json.load(handle)
        except Exception:
            spool = {}

    rollup = spool.setdefault(bucket, {})
    entry = rollup.get(field) or {"count": 0, "first_at": now}
    entry["count"] += by
    entry["last_at"] = now
    rollup[field] = entry

    temporary = f"{path}.{os.getpid()}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(spool, handle)
    os.replace(temporary, path)


def record_refusal(kind: str, key: str, *, doctype: str | None = None) -> None:
    """Record that something was refused.

    ``key`` is the feature or limit key. ``doctype`` is what was being reached for, which
    helps us place an unassigned feature later (BRL-14). Neither carries personal data.
    """
    day = datetime.now(timezone.utc).date().isoformat()
    field = f"{day}|{kind}|{key}|{doctype or ''}"
    _bump(REDIS_REFUSALS, field)
    _remember_user(f"{day}|{key}", frappe.session.user)


def _remember_user(field: str, user: str) -> None:
    """Note a user against a day and key. Never raises, like :func:`_bump`."""
    try:
        cache = frappe.cache()
        seen = cache.get_value(REDIS_REFUSED_USERS) or {}
        users = set(seen.get(field) or ())
        if user in users:
            return
        users.add(user)
        seen[field] = sorted(users)
        cache.set_value(REDIS_REFUSED_USERS, seen)
    except Exception:
        pass


def record_bypass(key: str, *, doctype: str | None = None, action: str = "write") -> None:
    """Record that Ticktix staff did something under bypass (BR-12.1).

    The staff member is named by their user id, which is one of ours, not a client's person,
    so it is not client personal data.
    """
    field = f"{frappe.session.user}|{key}|{doctype or ''}|{action}"
    _bump(REDIS_BYPASS, field)


def drain() -> dict[str, list[dict[str, Any]]]:
    """Take the rollups for sending, and clear them.

    Called by the usage reporter. Clearing here and sending afterwards risks losing a rollup
    if the send fails, so the reporter puts anything it could not send back with
    :func:`restore`.
    """
    refusals = []
    for field, entry in _take(REDIS_REFUSALS).items():
        parts = field.split("|")
        if len(parts) == 3:
            # Recorded before refusals were kept by day: date it by its first refusal.
            parts = [str(entry.get("first_at") or "")[:10], *parts]
        day, kind, key, doctype = (parts + ["", "", "", ""])[:4]
        refusals.append(
            {
                "day": day,
                "kind": kind,
                "key": key,
                "doctype": doctype or None,
                "count": entry.get("count", 0),
                "first_at": entry.get("first_at"),
                "last_at": entry.get("last_at"),
            }
        )

    bypass = []
    for field, entry in _take(REDIS_BYPASS).items():
        user, key, doctype, action = (field.split("|") + ["", "", "", ""])[:4]
        bypass.append(
            {
                "user": user,
                "key": key,
                "doctype": doctype or None,
                "action": action or "write",
                "count": entry.get("count", 0),
                "first_at": entry.get("first_at"),
                "last_at": entry.get("last_at"),
            }
        )

    users = _take_users()
    return {
        "refusals": refusals,
        "refused_actions": refused_actions(refusals, users),
        "refused_users": users,
        "staff_bypass": bypass,
    }


def refused_actions(
    refusals: list[dict[str, Any]], users: dict[str, list[str]]
) -> list[dict[str, Any]]:
    """The contract's ``refused_actions``: ``{day, key, count, users}`` per day and key
    (WP3 §9.1, alert A2). ``users`` is how many different people, never who."""
    totals: dict[tuple[str, str], int] = {}
    for row in refusals:
        group = (row.get("day") or "", row.get("key") or "")
        totals[group] = totals.get(group, 0) + int(row.get("count") or 0)

    return [
        {
            "day": day,
            "key": key,
            "count": count,
            "users": len(users.get(f"{day}|{key}") or ()),
        }
        for (day, key), count in sorted(totals.items())
        if day and key
    ]


def _take_users() -> dict[str, list[str]]:
    try:
        cache = frappe.cache()
        seen = cache.get_value(REDIS_REFUSED_USERS) or {}
        cache.delete_value(REDIS_REFUSED_USERS)
        return seen
    except Exception:
        return {}


def _take(bucket: str) -> dict[str, Any]:
    """Read a rollup and clear it, merging in anything that went to disk."""
    merged: dict[str, Any] = {}

    try:
        cache = frappe.cache()
        merged.update(cache.get_value(bucket) or {})
        cache.delete_value(bucket)
    except Exception:
        pass

    path = _spool_path()
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as handle:
                spool = json.load(handle)
            for field, entry in (spool.get(bucket) or {}).items():
                if field in merged:
                    merged[field]["count"] += entry.get("count", 0)
                else:
                    merged[field] = entry
            spool[bucket] = {}
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(spool, handle)
        except Exception:
            pass

    return merged


def restore(drained: dict[str, list[dict[str, Any]]]) -> None:
    """Put drained rollups back after a failed send, so nothing is lost."""
    for row in drained.get("refusals") or []:
        field = f"{row.get('day')}|{row.get('kind')}|{row.get('key')}|{row.get('doctype') or ''}"
        _bump(REDIS_REFUSALS, field, by=int(row.get("count") or 0))

    for field, users in (drained.get("refused_users") or {}).items():
        for user in users:
            _remember_user(field, user)

    for row in drained.get("staff_bypass") or []:
        field = (
            f"{row.get('user')}|{row.get('key')}|{row.get('doctype') or ''}|"
            f"{row.get('action') or 'write'}"
        )
        _bump(REDIS_BYPASS, field, by=int(row.get("count") or 0))
