"""
The Ticktix support access log the client sees (WP1 §6.1, D20, BR-12).

A row for every staff sign-in and sign-out, every document a staff member creates, edits or
deletes, and every Administrator sign-in and change made in a signed-in request, marked
"Break-glass". Administrator's scheduled and background work is not a person and is not
logged here. Kept 3 years.

The client can read it (System Manager, shown on Plan and Usage by WP6) and can never
create, change or delete a row: :func:`log_has_permission`, and rows are written only here.
"""

from __future__ import annotations

from typing import Any

import frappe

from frappe_ticktix.plugins.entitlements import checks

LOG = "Ticktix Support Access Log"
ACCESS_REQUEST = "Ticktix Access Request"

#: written on every change anyway, or our own records: logging them would only be noise
SKIP = {
    LOG,
    ACCESS_REQUEST,
    "Version",
    "Error Log",
    "Scheduled Job Log",
    "Access Log",
    "Activity Log",
    "Route History",
    "Deleted Document",
    "Comment",
    "Communication",
    "Notification Log",
    "Ticktix Seat Event",
    "Ticktix Usage Snapshot",
}

EVENT_ACTION = {"after_insert": "Create", "on_update": "Edit", "on_trash": "Delete"}

LEVELS = {"support": "Support", "implementation": "Implementation", "platform": "Platform"}

WRITE_PTYPES = {"create", "write", "delete", "submit", "cancel", "amend", "import"}


def log(
    user: str,
    action: str,
    *,
    row: dict[str, Any] | None = None,
    level: str | None = None,
    ref_doctype: str | None = None,
    ref_name: str | None = None,
    note: str | None = None,
) -> None:
    """Write one row, in the caller's transaction. Never raises into the caller's work."""
    if not frappe.db.exists("DocType", LOG):
        return
    row = row or {}
    try:
        doc = frappe.get_doc(
            {
                "doctype": LOG,
                "staff_user": user,
                "staff_name": frappe.utils.get_fullname(user),
                "via": row.get("via") or "",
                "level": level or LEVELS.get(str(row.get("level") or "").lower(), "Support"),
                "action": action,
                "ref_doctype": ref_doctype,
                "ref_name": ref_name,
                "at": frappe.utils.now_datetime(),
                "ip": getattr(frappe.local, "request_ip", None) or "",
                "note": (note or "")[:140],
            }
        )
        doc.flags.ignore_links = True
        doc.insert(ignore_permissions=True)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: writing the support access log failed")


def log_staff_action(doc, method=None) -> None:
    """``doc_events["*"]`` after_insert, on_update, on_trash. Returns at once for clients."""
    if doc.doctype in SKIP or getattr(doc.meta, "istable", False):
        return
    if any(frappe.flags.get(f) for f in ("in_install", "in_migrate", "in_patch", "in_setup_wizard")):
        return
    if method == "on_update" and doc.flags.get("in_insert"):
        return  # on_update also runs inside insert: one "Create", not "Create" and "Edit"

    actor = _actor()
    if actor is None:
        return
    user, row, level = actor
    log(
        user,
        EVENT_ACTION.get(method, "Edit"),
        row=row,
        level=level,
        ref_doctype=doc.doctype,
        ref_name=str(doc.name),
    )


def _actor() -> tuple[str, dict[str, Any] | None, str | None] | None:
    user = frappe.session.user
    if not user or user == "Guest":
        return None
    if checks.is_staff():
        return user, _staff_row(), None
    if user == "Administrator" and getattr(frappe.local, "request", None) is not None:
        return user, None, "Break-glass"
    return None


def _staff_row() -> dict[str, Any] | None:
    subject = checks.staff_session_subject()
    for row in checks.get_plan().staff_rows:
        if row.get("zitadel_id") == subject:
            return row
    return None


def log_break_glass_sign_in() -> None:
    """Administrator signed in through Zitadel (``login_callback.login_administrator_user``)."""
    log("Administrator", "Sign in", level="Break-glass")


def log_has_permission(doc, ptype=None, user=None, debug=False):
    """Nobody on the client's side creates, changes or deletes these rows (WP1 §6).

    Frappe reads any falsy answer, None included, as a refusal: True means "no objection".
    """
    return ptype not in WRITE_PTYPES
