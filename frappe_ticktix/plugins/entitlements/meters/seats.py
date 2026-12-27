"""
Seats: helpdesk agents and CRM users, billed on the peak at the same moment (WP3 §6, D4, D5).

Every handler calls :func:`recheck`, which compares the user's seat in the database with the
last event stored for them and writes an event only when they differ. Firing twice writes
once, and a missed hook is fixed by the next recheck or the hourly :func:`reconcile`.

The peak is worked out by replaying the events with sets, not from a running total, so a
duplicate or stray event cannot push it wrong, and a swap at the same moment (Deactivate
applied first) does not show as +1.
"""

from __future__ import annotations

from datetime import datetime

import frappe
from frappe.utils import get_datetime, now_datetime

from frappe_ticktix.plugins.entitlements.meters import common, counters

SEAT_EVENT = "Ticktix Seat Event"
SEAT_KEYS = common.SEAT_KEYS
OPEN = ("Activate", "Baseline")

#: Roles whose change can move a seat (§6.2, Role disabled)
SEAT_ROLES = frozenset({"Agent", "Agent Manager", counters.CRM_BILLED_ROLE})


def _off() -> bool:
    from frappe_ticktix.plugins.entitlements.checks import is_control_plane

    flags = frappe.flags
    return bool(
        flags.in_install
        or flags.in_migrate
        or flags.ticktix_meters_off
        or is_control_plane()
        or not common.table_exists(SEAT_EVENT)
    )


def has_seat(key: str, user: str) -> bool:
    return user in counters.SEAT_USERS[key]()


def latest_event(key: str, user: str, before: datetime | None = None) -> str | None:
    filters: dict = {"meter_key": key, "subject": user}
    if before is not None:
        filters["occurred_at"] = ("<", before)
    rows = frappe.get_all(
        SEAT_EVENT,
        filters=filters,
        fields=["action"],
        order_by="occurred_at desc, creation desc",
        limit=1,
    )
    return rows[0].action if rows else None


def open_seat_users(key: str, before: datetime | None = None) -> set[str]:
    """Users whose latest event (before ``before``, if given) is Activate or Baseline."""
    condition = "and occurred_at < %(before)s" if before is not None else ""
    rows = frappe.db.sql(
        f"""
        select e.subject, e.action from `tabTicktix Seat Event` e
        join (
            select subject, max(occurred_at) as at from `tabTicktix Seat Event`
            where meter_key = %(key)s {condition}
            group by subject
        ) last on last.subject = e.subject and last.at = e.occurred_at
        where e.meter_key = %(key)s
        order by e.creation asc
        """,
        {"key": key, "before": before},
        as_dict=True,
    )
    state: dict[str, str] = {}
    for row in rows:
        state[row.subject] = row.action  # the last written wins a tie
    return {user for user, action in state.items() if action in OPEN}


def _write(key: str, user: str, action: str, source: str, at=None, ref_doctype=None, ref_name=None):
    frappe.get_doc(
        {
            "doctype": SEAT_EVENT,
            "meter_key": key,
            "subject": user,
            "action": action,
            "occurred_at": at or now_datetime(),
            "source": source,
            "ref_doctype": ref_doctype,
            "ref_name": ref_name,
        }
    ).insert(ignore_permissions=True)
    if action == "Activate":
        _threshold(key)


def _threshold(key: str) -> None:
    try:
        from frappe_ticktix.plugins.entitlements.meters import thresholds

        thresholds.enqueue(key, None)
    except Exception:
        pass


def recheck(user: str, source: str, ref_doctype: str | None = None, ref_name: str | None = None) -> None:
    """Write an event for each seat key where the user's seat changed (§6.2)."""
    if not user or user in ("Administrator", "Guest"):
        return
    common_cache_clear()
    for key in SEAT_KEYS:
        now_has = has_seat(key, user)
        was_open = latest_event(key, user) in OPEN
        if now_has and not was_open:
            _write(key, user, "Activate", source, ref_doctype=ref_doctype, ref_name=ref_name)
        elif was_open and not now_has:
            _write(key, user, "Deactivate", source, ref_doctype=ref_doctype, ref_name=ref_name)


def common_cache_clear() -> None:
    from frappe_ticktix.plugins.entitlements import cache

    cache.clear("meters:")


def close(user: str, source: str, ref_doctype=None, ref_name=None) -> None:
    """A user deleted or renamed: every open seat closes."""
    for key in SEAT_KEYS:
        if latest_event(key, user) in OPEN:
            _write(key, user, "Deactivate", source, ref_doctype=ref_doctype, ref_name=ref_name)


def reconcile(source: str = "Reconcile") -> int:
    """Bring the events in line with the database, for changes no hook saw (§6.3)."""
    if _off() and source == "Reconcile" and not frappe.flags.ticktix_force_reconcile:
        return 0
    common_cache_clear()
    written = 0
    for key in SEAT_KEYS:
        try:
            actual = counters.SEAT_USERS[key]()
            stored = open_seat_users(key)
            for user in sorted(actual - stored):
                _write(key, user, "Activate", source)
                written += 1
            for user in sorted(stored - actual):
                _write(key, user, "Deactivate", source)
                written += 1
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"Entitlements: seat reconcile {key} failed")
    if written:
        frappe.db.commit()
    return written


def after_migrate() -> None:
    frappe.flags.ticktix_force_reconcile = True
    try:
        reconcile()
    finally:
        frappe.flags.ticktix_force_reconcile = False


def month_start_baseline(month_start: datetime | None = None) -> int:
    """One Baseline event at exactly the 1st 00:00 for every seat open then (§6.4)."""
    month_start = month_start or common.month_bounds()[0]
    written = 0
    for key in SEAT_KEYS:
        for user in sorted(open_seat_users(key, before=month_start)):
            if frappe.db.exists(
                SEAT_EVENT, {"meter_key": key, "subject": user, "action": "Baseline", "occurred_at": month_start}
            ):
                continue
            _write(key, user, "Baseline", "Month start", at=month_start)
            written += 1
    frappe.db.commit()
    return written


def peak(key: str, start: datetime, end: datetime) -> tuple[int, datetime]:
    """The most seats open at the same moment between ``start`` and ``end`` (§6.5)."""
    start, end = get_datetime(start), get_datetime(end)
    open_ = open_seat_users(key, before=start)
    # Baseline rows at exactly ``start`` describe the state at ``start``
    open_ |= set(
        frappe.get_all(
            SEAT_EVENT,
            filters={"meter_key": key, "action": "Baseline", "occurred_at": start},
            pluck="subject",
        )
    )
    best, best_at = len(open_), start
    events = frappe.db.sql(
        """
        select subject, action, occurred_at from `tabTicktix Seat Event`
        where meter_key = %s and occurred_at between %s and %s and action != 'Baseline'
        order by occurred_at asc, (action = 'Activate') asc, creation asc, name asc
        """,
        (key, start, end),
        as_dict=True,
    )
    for event in events:
        if event.action == "Activate":
            open_.add(event.subject)
        else:
            open_.discard(event.subject)
        if len(open_) > best:
            best, best_at = len(open_), event.occurred_at
    return best, best_at


# --------------------------------------------------------------------------------------
# Document hooks (§6.2, §11): thin, never raise into the client's save
# --------------------------------------------------------------------------------------


def _safely(fn, *args, **kwargs) -> None:
    if _off():
        return
    try:
        fn(*args, **kwargs)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: seat event failed")


def user_changed(doc, method=None) -> None:
    _safely(recheck, doc.name, "User", "User", doc.name)


def user_deleted(doc, method=None) -> None:
    _safely(close, doc.name, "User", "User", doc.name)


def user_renamed(doc, method=None, old=None, new=None, merge=False) -> None:
    def run():
        if old:
            close(old, "User", "User", new)
        recheck(new or doc.name, "User", "User", new or doc.name)

    _safely(run)


def agent_changed(doc, method=None) -> None:
    _safely(recheck, doc.get("user") or doc.name, "HD Agent", "HD Agent", doc.name)


def role_changed(doc, method=None) -> None:
    """A seat role disabled: Frappe deletes its Has Role rows directly, so reconcile (§6.2)."""
    if doc.name not in SEAT_ROLES or not doc.has_value_changed("disabled"):
        return
    _safely(reconcile, "Role")
