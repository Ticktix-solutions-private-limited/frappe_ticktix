"""
The usage report to our ERP (WP3 §9, technical notes §7.4).

Counts only: no names, no ``members``, no personal data. Our ERP stores readings keyed on
site, date, meter and company, so a re-send overwrites and a failed send is simply retried.

When it goes:

* weekly (Monday 02:30): from the first of the month that contains ``today - 7`` to
  yesterday, so a lost week heals itself at the next send;
* month start (03:00 on the 1st): the whole previous month;
* on a new threshold notice: this month up to today, today's reading computed live;
* hourly retry: when a reading two or more days old has not been accepted;
* recount, on request (§9.4).
"""

from __future__ import annotations

import json
from typing import Any

import frappe
from frappe.utils import add_days, add_months, get_first_day, get_last_day, getdate, now, nowdate

from frappe_ticktix.config.config_manager import get_control_config
from frappe_ticktix.plugins.entitlements import audit, contract
from frappe_ticktix.plugins.entitlements.meters import common, seats, snapshot, thresholds
from frappe_ticktix.plugins.entitlements.plan import get_plan

SNAPSHOT = "Ticktix Usage Snapshot"
MAX_BODY = 1024 * 1024
LAST_REPORT_KEY = "ticktix:entitlements:last_usage_report"
FAILURE_LOGGED_KEY = "ticktix:entitlements:usage_report_failure_logged"

#: Our ERP flags a site silent this long (alert A3); the site raises its own alert too.
SILENT_DAYS = 8


# --------------------------------------------------------------------------------------
# The body (§9.1)
# --------------------------------------------------------------------------------------


def readings_between(from_date, to_date) -> list[dict[str, Any]]:
    rows = frappe.get_all(
        SNAPSHOT,
        filters={"reading_date": ("between", [str(from_date), str(to_date)])},
        fields=["reading_date", "meter_key", "company", "value"],
        order_by="reading_date asc, meter_key asc, company asc",
    )
    return [
        {"date": str(r.reading_date), "key": r.meter_key, "company": r.company or "", "value": r.value}
        for r in rows
    ]


def live_readings(day) -> list[dict[str, Any]]:
    """Today's readings, computed and not stored (threshold report, §9.2)."""
    out = []
    companies = common.companies()
    for key in common.METER_KEYS:
        if key == "email.outgoing" and not snapshot.counters.email_metered():
            continue
        for company in ([*companies, ""] if key in common.PER_COMPANY else [""]):
            try:
                value, _ = snapshot.reading(key, company or None, day, source="Live")
            except Exception:
                continue
            out.append({"date": str(getdate(day)), "key": key, "company": company, "value": value})
    return out


def seat_peaks(from_date, to_date) -> list[dict[str, Any]]:
    """One peak per seat key per calendar month the window touches, up to ``to`` (§9.1)."""
    out = []
    month = get_first_day(getdate(from_date))
    to_date = getdate(to_date)
    while month <= to_date:
        start, end = common.month_bounds(month)
        end = min(end, common.day_bounds(to_date)[1])
        for key in common.SEAT_KEYS:
            value, at = seats.peak(key, start, end)
            out.append({"key": key, "peak_value": int(value), "peak_at": _iso(at)})
        month = get_first_day(add_months(month, 1))
    return out


def _iso(value) -> str | None:
    if not value:
        return None
    from frappe.utils import get_datetime, get_system_timezone
    from zoneinfo import ZoneInfo

    moment = get_datetime(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=ZoneInfo(get_system_timezone()))
    return moment.isoformat()


def last_client_login() -> str | None:
    """The latest sign-in or activity of any enabled non-staff user, portal users included,
    for the free-site inactivity rule (D11). Staff visits never keep a site alive."""
    excluded = list(common.excluded_users())
    row = frappe.db.sql(
        """
        select max(greatest(ifnull(last_login, '1970-01-01'), ifnull(last_active, '1970-01-01')))
        from `tabUser`
        where enabled = 1 and name not in %(excluded)s
        """,
        {"excluded": excluded or [""]},
    )[0][0]
    if not row or str(row).startswith("1970"):
        return None
    return _iso(row)


def build_body(from_date, to_date, *, live_day=None, drained=None) -> dict[str, Any]:
    readings = readings_between(from_date, to_date)
    if live_day:
        readings += live_readings(live_day)
    drained = drained or {"refused_actions": []}
    return contract.usage_report(
        plan_ref=get_plan().plan_ref,
        from_date=str(getdate(from_date)),
        to_date=str(getdate(live_day or to_date)),
        readings=readings,
        events=seat_peaks(from_date, live_day or to_date),
        last_client_login=last_client_login(),
        app_version=_app_version(),
        refused_actions=drained.get("refused_actions") or [],
        notices=thresholds.notices_between(from_date, live_day or to_date),
    )


# --------------------------------------------------------------------------------------
# Sending (§9.3)
# --------------------------------------------------------------------------------------


def _post(payload: dict) -> None:
    config = get_control_config()
    headers, body = contract.signed_headers(config["site_id"], config["secret"], payload)
    import requests

    response = requests.post(
        f"{config['url']}/api/method/ticktix_control.api.report_usage",
        data=body,
        headers=headers,
        timeout=30,
    )
    response.raise_for_status()


def _provisioned() -> bool:
    config = get_control_config()
    return bool(config["url"] and config["site_id"] and config["secret"])


def send_usage_report(from_date, to_date, reason: str, *, live_day=None) -> bool:
    """Send one window. On failure the rows keep ``reported_at`` empty for the retry."""
    from frappe_ticktix.plugins.entitlements.checks import is_control_plane

    if is_control_plane() or not _provisioned():
        return False

    from_date, to_date = getdate(from_date), getdate(to_date)
    drained = audit.drain()
    payload = build_body(from_date, to_date, live_day=live_day, drained=drained)
    payload["reason"] = reason
    # Detail behind refused_actions (kind, doctype) and the staff bypass audit (BR-12.3)
    payload["refusals"] = drained.get("refusals") or []
    payload["staff_bypass"] = drained.get("staff_bypass") or []

    # A body over 1 MB (many companies over a month) goes in weekly pieces
    if len(json.dumps(payload, default=str)) > MAX_BODY and (to_date - from_date).days > 7:
        audit.restore(drained)
        ok = True
        start = from_date
        while start <= to_date:
            end = min(getdate(add_days(start, 6)), to_date)
            ok = send_usage_report(start, end, reason) and ok
            start = getdate(add_days(end, 1))
        return ok

    try:
        _post(payload)
    except Exception as error:
        audit.restore(drained)
        if not frappe.cache.get_value(FAILURE_LOGGED_KEY):
            frappe.cache.set_value(FAILURE_LOGGED_KEY, 1, expires_in_sec=3600)
            frappe.logger("entitlements").warning(f"Usage report failed ({error})")
        _alert_if_long_silent()
        return False

    stamp = now()
    frappe.db.sql(
        "update `tabTicktix Usage Snapshot` set reported_at = %s where reading_date between %s and %s",
        (stamp, from_date, to_date),
    )
    frappe.db.sql(
        """update `tabTicktix Seat Event` set reported_at = %s
        where reported_at is null and occurred_at between %s and %s""",
        (stamp, f"{from_date} 00:00:00", f"{to_date} 23:59:59"),
    )
    frappe.cache.set_value(LAST_REPORT_KEY, stamp)
    frappe.db.commit()
    return True


# --------------------------------------------------------------------------------------
# Jobs (§9.2)
# --------------------------------------------------------------------------------------


def weekly_report_job() -> bool:
    today = getdate(nowdate())
    return send_usage_report(get_first_day(add_days(today, -7)), add_days(today, -1), "weekly")


def month_report_job() -> bool:
    last_month = add_months(getdate(nowdate()), -1)
    return send_usage_report(get_first_day(last_month), get_last_day(last_month), "month_end")


def threshold_report() -> bool:
    today = getdate(nowdate())
    yesterday = add_days(today, -1)
    start = get_first_day(today)
    to_date = yesterday if getdate(yesterday) >= start else start
    return send_usage_report(start, to_date, "threshold", live_day=today)


def retry_job() -> bool:
    oldest = frappe.db.sql(
        """select min(reading_date) from `tabTicktix Usage Snapshot`
        where reported_at is null and reading_date <= %s""",
        (add_days(nowdate(), -2),),
    )[0][0]
    if not oldest:
        return False
    return send_usage_report(get_first_day(oldest), add_days(nowdate(), -1), "retry")


#: Names the first version's scheduler entries used
report_weekly = weekly_report_job
report_month_end = month_report_job


@frappe.whitelist()
def recount(month: str) -> dict[str, Any]:
    """Recompute and resend a month, for a dispute (§9.4, BR-3.5). System Manager only here;
    our ERP calls it through the signed endpoint."""
    frappe.only_for("System Manager")
    return _recount(month)


def _recount(month: str) -> dict[str, Any]:
    start = get_first_day(getdate(month))
    end = min(get_last_day(start), getdate(add_days(nowdate(), -1)))
    day = start
    written = 0
    while day <= end:
        written += snapshot.write_day(day, "Recount")
        day = getdate(add_days(day, 1))
    sent = send_usage_report(start, end, "recount") if written else False
    return {"written": written, "sent": sent}


# --------------------------------------------------------------------------------------
# Silence (A3) and version
# --------------------------------------------------------------------------------------


def _alert_if_long_silent() -> None:
    last = frappe.cache.get_value(LAST_REPORT_KEY) or frappe.db.get_value(
        SNAPSHOT, {"reported_at": ("is", "set")}, "reported_at", order_by="reported_at desc"
    )
    if last and getdate(last) > getdate(add_days(nowdate(), -SILENT_DAYS)):
        return
    frappe.log_error(
        f"This site has not successfully reported usage since {last or 'ever'}. Our ERP will "
        "be billing on stale figures until this is fixed.",
        "Entitlements: usage reporting is silent (A3)",
    )


def _app_version() -> str:
    try:
        from frappe_ticktix import __version__

        return __version__
    except Exception:
        return "unknown"
