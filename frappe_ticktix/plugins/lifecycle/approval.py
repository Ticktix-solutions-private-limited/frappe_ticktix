"""Staff approval (WP6 §8, D21, ``platform.staff_approval``).

WP1 creates the ``Ticktix Access Request`` at staff sign-in, logs "Access requested", asks our
ERP to send E12 and holds the session in ``check_staff_request``. This adds the client's
answer, the realtime nudge for B10 and the staff member's waiting page.
"""

from __future__ import annotations

import frappe
from frappe.utils import add_to_date, format_datetime, now_datetime

from frappe_ticktix.plugins.entitlements import access_log, checks, messages, staff

REQUEST = "Ticktix Access Request"
WAIT_MINUTES = 60


def closes_text(requested_at) -> str:
    """When a request closes, as time and date: "00:45 on 16 December" (D82).

    The time alone was unclear for a request made late in the evening."""
    if not requested_at:
        return ""
    closes = add_to_date(requested_at, minutes=WAIT_MINUTES)
    return f"{format_datetime(closes, 'HH:mm')} on {format_datetime(closes, 'd MMMM')}"


def _admins() -> list[str]:
    if not frappe.get_meta("User").has_field("ticktix_company_admin"):
        return []
    staff_ids = checks.staff_user_ids()
    return [u for u in frappe.get_all("User", filters={"enabled": 1, "ticktix_company_admin": 1}, pluck="name")
            if u not in staff_ids]


def _nudge(event: str, name: str, extra_users=()) -> None:
    from frappe_ticktix.plugins.lifecycle import banners

    for user in [*_admins(), *extra_users]:
        banners.clear_cache(user)
        frappe.publish_realtime(event, {"name": name}, user=user, after_commit=True)


def on_request_created(doc, method=None) -> None:
    _nudge("ticktix_access_request", doc.name)


@frappe.whitelist(methods=["POST"])
def answer(request: str, approve: int) -> dict:
    """The Company Admin approves or refuses. Never staff, never anyone else."""
    from frappe_ticktix.plugins.entitlements.company_admin import is_company_admin

    if checks.is_staff() or not is_company_admin():
        frappe.throw(messages.text("answer_admins_only"), frappe.PermissionError)
    doc = frappe.get_doc(REQUEST, request)
    if doc.status != "Waiting" or add_to_date(doc.requested_at, minutes=WAIT_MINUTES) <= now_datetime():
        frappe.throw(messages.text("request_closed"))
    status = "Approved" if int(approve) else "Refused"
    doc.db_set({"status": status, "answered_by": frappe.session.user, "answered_at": now_datetime()})
    access_log.log(doc.staff_user, f"Access {status.lower()}", ref_doctype=REQUEST, ref_name=doc.name,
                   note=frappe.session.user)
    _nudge("ticktix_access_request_answered", doc.name, extra_users=[doc.staff_user])
    return {"status": status}


@frappe.whitelist()
def poll_access_request() -> dict:
    """What the waiting page polls every 10 seconds (§8.3)."""
    name = staff._session_value(staff.AWAITING_KEY)
    if not name:
        return {"status": "Approved", "redirect": "/app"} if checks.is_staff() else {"status": None}
    req = frappe.db.get_value(REQUEST, name, ["status", "requested_at"], as_dict=True) or {}
    if req.get("status") == "Approved":
        staff._set_session_value(staff.AWAITING_KEY, None)
        return {"status": "Approved", "redirect": "/app"}
    if req.get("status") in ("Refused", "Expired"):
        staff._set_session_value(staff.AWAITING_KEY, None)
        staff.end_staff_session(frappe.session.user, reason=f"access request {req['status']}")
        return {"status": req["status"], "message": messages.render("S2")}
    closes = add_to_date(req.get("requested_at"), minutes=WAIT_MINUTES) if req.get("requested_at") else None
    return {"status": "Waiting", "closes_at": str(closes) if closes else None}
