"""Who was on duty at a ticket's site, and the "Complaint about" tag (WP7 §5, D40, D50).

Agents only, never the portal. Employee and shift data are read with ``ignore_permissions``
after the agent check, because agents are not HR users; only names, shift times and check-in
times leave this module (§10).
"""

from __future__ import annotations

from datetime import datetime, timedelta

import frappe
from frappe.utils import escape_html, format_datetime, get_datetime

from frappe_ticktix.plugins.work_site import has_feature
from frappe_ticktix.plugins.work_site import ticket
from frappe_ticktix.plugins.work_site.ticket import _refuse

MAX_ROWS = 50
FALLBACK_HOURS = 4


def staff_panel_allowed() -> bool:
    return has_feature("helpdesk.staff_on_ticket") and has_feature("hr.core")


def _agent_only() -> None:
    """Customers must not learn the feature exists: a bare PermissionError, no plan message."""
    if frappe.session.user == "Guest" or not ticket.is_agent():
        raise frappe.PermissionError


def _ticket_time(ticket) -> datetime:
    # Helpdesk sets opening_date on every ticket, but opening_time only on tickets split from another
    if ticket.get("opening_date") and ticket.get("opening_time") is not None:
        return get_datetime(f"{ticket.opening_date} {ticket.opening_time}")
    return get_datetime(ticket.creation)


def _shift_rows(shift_location: str, at: datetime) -> list[dict]:
    from hrms.hr.doctype.shift_assignment.shift_assignment import get_shift_details

    day = at.date()
    assignments = frappe.get_all(
        "Shift Assignment",
        filters={"shift_location": shift_location, "docstatus": 1, "start_date": ("<=", day + timedelta(days=1))},
        or_filters=[["end_date", "is", "not set"], ["end_date", ">=", day - timedelta(days=1)]],
        fields=["employee", "employee_name", "shift_type", "start_date", "end_date"],
    )
    rows = []
    for a in assignments:  # not filtered on status: HRMS sets past assignments Inactive
        shift = get_shift_details(a.shift_type, at)
        if not shift or not shift.actual_start:
            continue
        end = shift.actual_end or shift.end_datetime
        if not (shift.actual_start <= at <= end):
            continue
        shift_day = shift.start_datetime.date()
        if a.start_date > shift_day or (a.end_date and a.end_date < shift_day):
            continue
        rows.append({"employee": a.employee, "employee_name": a.employee_name, "shift_type": a.shift_type,
                     "shift_start": shift.start_datetime, "shift_end": shift.end_datetime,
                     "window": (shift.actual_start, end), "source": "Shift"})
    return rows


def _checkins(employee: str, start: datetime, end: datetime) -> tuple[datetime | None, datetime | None]:
    logs = frappe.get_all("Employee Checkin", filters={"employee": employee, "time": ("between", [start, end])},
                          fields=["log_type", "time"], order_by="time asc")
    first_in = next((l.time for l in logs if l.log_type == "IN"), None)
    last_out = next((l.time for l in reversed(logs) if l.log_type == "OUT"), None)
    return first_in, last_out


def _status(at: datetime, checked_in, checked_out) -> str:
    if checked_out and checked_out <= at:
        return "Checked out"
    if checked_in and checked_in <= at:
        return "Checked in"
    return "Not checked in"


def _fallback_rows(site, at: datetime, listed: set[str]) -> list[dict]:
    """Check-ins with GPS inside the site's radius, within ±4 hours (§5.2 step 6)."""
    if not (has_feature("hr.gps_checkin") and site.latitude and site.longitude and (site.checkin_radius or 0) > 0):
        return []
    from hrms.hr.utils import get_distance_between_coordinates

    window = timedelta(hours=FALLBACK_HOURS)
    logs = frappe.get_all("Employee Checkin", filters={"log_type": "IN", "time": ("between", [at - window, at + window]),
                          "latitude": ("is", "set")}, fields=["employee", "employee_name", "time", "latitude", "longitude"],
                          order_by="time asc")
    rows = []
    for log in logs:
        if log.employee in listed or not log.latitude:
            continue
        if get_distance_between_coordinates(site.latitude, site.longitude, log.latitude, log.longitude) > site.checkin_radius:
            continue
        listed.add(log.employee)
        rows.append({"employee": log.employee, "employee_name": log.employee_name, "shift_type": None,
                     "shift_start": None, "shift_end": None, "window": (at - window, at + window), "source": "Check-in"})
    return rows


@frappe.whitelist(methods=["GET", "POST"])  # form scripts in Helpdesk can only POST
def get_on_duty(ticket: str) -> dict:
    frappe.has_permission("HD Ticket", "read", ticket, throw=True)
    _agent_only()
    if not staff_panel_allowed():
        _refuse("helpdesk.staff_on_ticket")

    doc = frappe.get_doc("HD Ticket", ticket)
    at = _ticket_time(doc)
    result = {"work_site": doc.get("work_site"), "at": str(at), "rows": [], "tagged": doc.get("about_employee")}
    site = frappe.db.get_value("Work Site", doc.get("work_site"), ["shift_location", "latitude", "longitude", "checkin_radius"],
                               as_dict=True) if doc.get("work_site") else None
    if not site:
        result["reason"] = "no_work_site"
        result["html"] = _html(result)
        return result

    rows = _shift_rows(site.shift_location, at) if site.shift_location else []
    rows += _fallback_rows(site, at, {r["employee"] for r in rows})
    designations = dict(frappe.get_all("Employee", filters={"name": ("in", [r["employee"] for r in rows] or [""])},
                                       fields=["name", "designation"], as_list=True))
    out = []
    for r in rows:
        checked_in, checked_out = _checkins(r["employee"], *r.pop("window"))
        out.append({**r, "designation": designations.get(r["employee"]), "checked_in_at": checked_in,
                    "checked_out_at": checked_out, "status": _status(at, checked_in, checked_out)})
    out.sort(key=lambda r: (r["status"] != "Checked in", r["employee_name"] or ""))
    result["rows"] = out[:MAX_ROWS]
    if not site.shift_location and not out:
        result["reason"] = "no_shift_location"
    result["html"] = _html(result)
    return result


def _html(result: dict) -> str:
    """Built here, escaped, so the form script does no HTML building (§5.3)."""
    if not result["rows"]:
        return f"<p>{escape_html(frappe._('Nobody was on duty at this site when the ticket was raised.'))}</p>"
    head = "".join(f"<th>{escape_html(frappe._(h))}</th>" for h in ("Name", "Shift", "Checked in", "Status"))
    body = "".join(
        "<tr>"
        f"<td>{escape_html(r['employee_name'] or r['employee'])}</td>"
        f"<td>{escape_html(r['shift_type'] or '')}</td>"
        f"<td>{escape_html(format_datetime(r['checked_in_at'], 'HH:mm') if r['checked_in_at'] else '')}</td>"
        f"<td>{escape_html(frappe._(r['status']))}</td>"
        "</tr>"
        for r in result["rows"]
    )
    return f"<table class='table'><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


@frappe.whitelist()
def employee_options() -> list[dict]:
    _agent_only()
    if not staff_panel_allowed():
        _refuse("helpdesk.staff_on_ticket")
    rows = frappe.get_all("Employee", filters={"status": "Active"}, fields=["name", "employee_name"],
                          order_by="employee_name asc", limit=1000)
    return [{"label": f"{r.employee_name} ({r.name})", "value": r.name} for r in rows]


@frappe.whitelist(methods=["POST"])
def tag_employee(ticket: str, employee: str | None = None) -> None:
    _agent_only()
    if not staff_panel_allowed():
        _refuse("helpdesk.staff_on_ticket")
    doc = frappe.get_doc("HD Ticket", ticket)
    doc.check_permission("write")
    doc.about_employee = employee or None
    doc.save()


@frappe.whitelist(methods=["GET"])
def complaint_history(employee: str) -> list[dict]:
    """For HR on the Employee form (§5.5). HR roles and read on that Employee."""
    roles = set(frappe.get_roles())
    if not roles & {"HR Manager", "HR User"} or not frappe.has_permission("Employee", "read", employee):
        raise frappe.PermissionError
    return frappe.get_all("HD Ticket", filters={"about_employee": employee},
                          fields=["name", "subject", "work_site", "status", "opening_date"],
                          order_by="opening_date desc", limit=200)
