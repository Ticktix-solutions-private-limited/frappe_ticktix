"""Banners B1–B10 for the desk, the three apps and the mobile app (WP6 §6).

The rules for B1–B9 are WP1's ``entitlements.api.banners``; this adds who sees B10, WP5's B7,
the level, the order, dismissal and a five-minute cache per user.
"""

from __future__ import annotations

import hashlib
from typing import Any

import frappe
from frappe.utils import date_diff, getdate, nowdate

from frappe_ticktix.plugins.entitlements import checks, messages
from frappe_ticktix.plugins.lifecycle import actors

DISMISSAL = "Ticktix Banner Dismissal"
DISMISSIBLE = frozenset({"B1", "B2", "B3", "B6", "B9"})  # D58
LEVEL = {"B1": "info", "B2": "info", "B3": "info", "B4": "warning", "B5": "danger", "B5a": "danger", "B5b": "danger",
         "B6": "info", "B7": "warning", "B8": "warning", "B9": "info", "B10": "warning"}
ORDER = ["B8", "B10", "B5a", "B5", "B5b", "B4", "B9", "B7", "B6", "B3", "B2", "B1"]
CACHE_SECONDS = 300


def _cache_key(user: str) -> str:
    return f"ticktix:banners:{user}"


def clear_cache(user: str | None = None) -> None:
    if user:
        frappe.cache.delete_value(_cache_key(user))
    else:
        frappe.cache.delete_keys("ticktix:banners:")


def fingerprint(code: str, text: str, extra: str = "") -> str:
    return hashlib.sha1(f"{code}|{text}|{extra}".encode()).hexdigest()


def _is_admin() -> bool:
    from frappe_ticktix.plugins.entitlements.company_admin import is_company_admin

    return is_company_admin() or "System Manager" in frappe.get_roles() or checks.is_staff()


def _b6_stage(text: str) -> str:
    """The D17 notices at 7 days and at 1 day: a dismissed 7-day notice shows again at 1 day."""
    for trial in checks.trials(status="active"):
        if trial.get("ends_on") and date_diff(getdate(trial["ends_on"]), getdate(nowdate())) <= 1:
            return "1d"
    return "7d"


def _b7() -> list[dict]:
    """WP5: more records than the cap a trial or booked downgrade falls back to (§6.2)."""
    from frappe_ticktix.plugins.limits import caps, freeze

    out = []
    for product, (_meter, units) in caps.PRODUCTS.items():
        try:
            cap, deadline = freeze._cap_ahead(product)
        except Exception:
            continue
        if cap is None or not deadline:
            continue
        if len(freeze.counting(product)) > cap:
            text = messages.render("B7", cap=cap, units=units, date=_date(deadline))
            out.append({"code": "B7", "message": text, "action_label": messages.BANNER_ACTIONS["B7"][0],
                        "action_route": messages.BANNER_ACTIONS["B7"][1]})
    return out


def _b10() -> list[dict]:
    """A Ticktix staff member waiting for approval: Company Admins only, not staff (D21)."""
    from frappe_ticktix.plugins.entitlements.company_admin import is_company_admin
    from frappe_ticktix.plugins.lifecycle import approval

    if not is_company_admin() or not frappe.db.exists("DocType", "Ticktix Access Request"):
        return []
    out = []
    for req in frappe.get_all("Ticktix Access Request", filters={"status": "Waiting"},
                              fields=["name", "staff_name", "reason", "requested_at"]):
        text = messages.render("B10", staff_name=req.staff_name, reason=req.reason,
                               time=approval.closes_text(req.requested_at))
        out.append({"code": "B10", "message": text, "request": req.name, "staff_name": req.staff_name,
                    "action_label": None, "action_route": None})
    return out


def _date(value) -> str:
    return frappe.utils.formatdate(value, "d MMMM yyyy") if value else ""


def compute(user: str | None = None) -> list[dict[str, Any]]:
    from frappe_ticktix.plugins.entitlements.api import banners as wp1_banners

    user = user or frappe.session.user
    plan = checks.get_plan()
    if user == "Administrator" and not plan.provisioned:
        return []
    raw = list(wp1_banners())
    if plan.provisioned and actors.is_client_user(user) and not checks.is_staff():
        raw += _b10()
    if plan.provisioned and _is_admin():
        raw += _b7()
    if not actors.is_client_user(user) and not checks.is_staff():
        raw = [b for b in raw if b["code"] == "B8"]  # Website Users: only B8 (§6.5)
    if checks.is_staff():
        raw = [b for b in raw if b["code"] != "B8"]

    dismissed = set(frappe.get_all(DISMISSAL, filters={"user": user}, pluck="fingerprint"))
    out = []
    for b in raw:
        code = b["code"]
        text = b.get("message") or ""
        print_ = fingerprint(code, text, _b6_stage(text) if code == "B6" else "")
        if code in DISMISSIBLE and print_ in dismissed:
            continue
        actions = []
        if b.get("action_route"):
            actions.append({"label": b.get("action_label"), "url": b["action_route"]})
        if code == "B10" and not checks.is_staff():
            actions += [
                # The question names who and what: a bare "Are you sure?" left the admin
                # guessing which request they were answering (browser check, 14 Dec 2026).
                {"label": frappe._("Approve"), "method": "frappe_ticktix.plugins.lifecycle.approval.answer",
                 "args": {"request": b["request"], "approve": 1},
                 "confirm": frappe._("Let {0} access your account?").format(b.get("staff_name") or "")},
                {"label": frappe._("Refuse"), "method": "frappe_ticktix.plugins.lifecycle.approval.answer",
                 "args": {"request": b["request"], "approve": 0},
                 "confirm": frappe._("Refuse access to {0}?").format(b.get("staff_name") or "")},
            ]
        out.append({**b, "text": text, "level": LEVEL.get(code, "info"), "dismissible": code in DISMISSIBLE,
                    "fingerprint": print_, "actions": actions})
    out.sort(key=lambda b: ORDER.index(b["code"]) if b["code"] in ORDER else len(ORDER))
    return out


@frappe.whitelist()
def get_banners() -> list[dict[str, Any]]:
    user = frappe.session.user
    # Our own ERP has no plan, so it would show B8 ("being set up") to our staff for ever.
    if user == "Guest" or checks.is_control_plane():
        return []
    cached = frappe.cache.get_value(_cache_key(user))
    if cached is not None:
        return cached
    try:
        result = compute(user)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Lifecycle: banners failed")
        return []
    frappe.cache.set_value(_cache_key(user), result, expires_in_sec=CACHE_SECONDS)
    return result


@frappe.whitelist(methods=["POST"])
def dismiss(code: str, fingerprint: str) -> None:
    """Dismiss a banner the user sees now; refused for any other (§6.3)."""
    if code not in DISMISSIBLE:
        frappe.throw(messages.text("not_dismissible"), frappe.PermissionError)
    shown = {(b["code"], b["fingerprint"]) for b in compute()}
    if (code, fingerprint) not in shown:
        frappe.throw(messages.text("not_dismissible"), frappe.PermissionError)
    user = frappe.session.user
    if not frappe.db.exists(DISMISSAL, {"user": user, "banner": code, "fingerprint": fingerprint}):
        frappe.get_doc({"doctype": DISMISSAL, "user": user, "banner": code, "fingerprint": fingerprint,
                        "dismissed_at": frappe.utils.now_datetime()}).insert(ignore_permissions=True)
    clear_cache(user)


def dismissal_query(user: str | None = None, doctype: str | None = None) -> str:
    user = user or frappe.session.user
    return f"`tabTicktix Banner Dismissal`.`user` = {frappe.db.escape(user)}"


def dismissal_permission(doc, ptype=None, user=None, debug=False) -> bool:
    """A user reads their own rows; nobody on the client's side writes them (WP6 §2)."""
    from frappe_ticktix.plugins.entitlements.access_log import WRITE_PTYPES

    if ptype in WRITE_PTYPES:
        return False
    return (user or frappe.session.user) in (doc.user, "Administrator") or checks.is_staff()
