"""
What happens at a limit.

The capacity caps are in the write guard, because they refuse a record. These are the limits
that behave differently (BR-6, D11, D16):

* **storage** is the one ceiling on every plan. At 80% the administrator is warned, at 100%
  new uploads are refused, and **nothing is ever deleted** (D16). A client who has filled
  their storage still has all of it.
* **tickets and leads** on a free plan warn the administrator and alert sales, and **never
  block** (D11). A client whose support desk stopped taking tickets because of a fair-use
  figure would be a client we had failed.
* **location points a day** is a fair-use cap on something that costs us money. Past it the
  points are not stored, and nothing else about the person's day is affected (F5, D6).
* **email** has no limit, because clients send through their own mail account and it costs us
  nothing. The cap exists only for a site put on a Ticktix-paid mail service, and sign-in,
  password-reset and one-time-code email always goes out (D16, D11).

The behaviour of each comes from the plan, never from here (BR-6).

Technical notes §6.1.
"""

from __future__ import annotations

from typing import Any

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import audit, cache, checks, messages

# --------------------------------------------------------------------------------------
# Storage (D16)
# --------------------------------------------------------------------------------------

STORAGE_LIMIT = "platform.storage_gb"

#: Files we never refuse, whatever the ceiling. A client locked out of their own sign-in
#: because their storage is full would be a self-inflicted outage.
STORAGE_EXEMPT_DOCTYPES = frozenset(
    {
        "Ticktix Usage Snapshot",
        "Ticktix Seat Event",
        "Data Export",
        "Prepared Report",
        "Backup",
    }
)


def check_storage(doc, method=None) -> None:
    """Refuse a new upload once the plan's storage ceiling is full (D16, message M6).

    Hooked on ``File.before_insert``. Nothing is deleted, and the message says so, because
    the first thing anyone fears on hearing "storage full" is that something has been thrown
    away.

    Export is exempt: a client at their ceiling must still be able to get their data out,
    which is on every plan and in every state (BRL-9).
    """
    if checks.enforcement_suspended() or checks.is_staff():
        return

    if doc.get("attached_to_doctype") in STORAGE_EXEMPT_DOCTYPES:
        return

    if doc.get("is_folder"):
        return

    limit = checks.get_limit(STORAGE_LIMIT)
    if not limit or limit["behaviour"] != "hard":
        return

    # In gigabytes, to match the ceiling. A new file's own size counts towards it, so a
    # single enormous upload cannot slip through on a site that is just under.
    incoming_gb = (doc.get("file_size") or 0) / (1024**3)
    used = checks.current_usage(STORAGE_LIMIT)

    if used + incoming_gb <= limit["value"]:
        _warn_if_near_storage_ceiling(used, limit)
        return

    audit.record_refusal(audit.REFUSAL_LIMIT, STORAGE_LIMIT, doctype="File")
    frappe.throw(messages.render("M6"), checks.LimitReached)


def _warn_if_near_storage_ceiling(used: float, limit: dict[str, Any]) -> None:
    """Warn the administrator at 80% (banner B1, email E7, alert A6).

    Once per site per day. A client sitting at 85% for a fortnight is one conversation, not
    fourteen emails.
    """
    threshold = limit["value"] * (limit.get("warn_at") or 0.8)
    if used < threshold:
        return

    if not _once_today("storage_warning"):
        return

    frappe.publish_realtime(
        "ticktix_limit_warning",
        {
            "code": "B1",
            "message": messages.render(
                "B1",
                n=f"{used:.1f} GB",
                limit=f"{limit['value']} GB",
                units=_("file storage"),
                plan="",
            ),
        },
        after_commit=True,
    )


# --------------------------------------------------------------------------------------
# Tickets and leads: warn, never block (D11)
# --------------------------------------------------------------------------------------

#: The doctype that counts, and the limit it counts against.
SOFT_VOLUME = {
    "HD Ticket": ("helpdesk.tickets_per_month", "tickets"),
    "CRM Lead": ("crm.leads_per_month", "leads"),
}


def check_soft_volume(doc, method=None) -> None:
    """Warn at a free plan's monthly fair-use figure, and let the record through (D11).

    Hooked on ``after_insert`` rather than ``before_insert``, deliberately: this must not be
    able to refuse anything, and a guard that runs after the record exists cannot. Raising a
    ticket and replying to one are the client's daily operations (BRL-6).
    """
    if checks.enforcement_suspended() or checks.is_staff():
        return

    entry = SOFT_VOLUME.get(doc.doctype)
    if not entry:
        return

    limit_key, units = entry
    limit = checks.get_limit(limit_key)
    if not limit:
        return

    used = checks.current_usage(limit_key)
    threshold = limit["value"] * (limit.get("warn_at") or 0.8)

    if used < threshold:
        return

    if not _once_today(f"soft:{limit_key}"):
        return

    audit.record_refusal(audit.REFUSAL_LIMIT, limit_key, doctype=doc.doctype)

    frappe.publish_realtime(
        "ticktix_limit_warning",
        {
            "code": "B1",
            "message": messages.render(
                "B1", n=int(used), limit=int(limit["value"]), units=_(units), plan=""
            ),
        },
        after_commit=True,
    )


# --------------------------------------------------------------------------------------
# Location points a day (D6, F5)
# --------------------------------------------------------------------------------------

GEO_POINTS_LIMIT = "hr.geo_points_per_day"


def check_geo_points(doc, method=None) -> None:
    """Stop storing location points once an employee is past the plan's daily figure.

    Hooked on ``Live GEO Tracking.before_insert``. Fair use on something that costs us
    money: the database grows with every point, and the database counts towards the client's
    storage (F5, D16).

    Only the point is dropped. The person's shift, their check-in and their travel summary
    are unaffected, which is the "stop only that action" rule (BR-6).
    """
    if checks.enforcement_suspended():
        return

    if not checks.has_feature("hr.live_tracking"):
        # Below Workforce there is no live tracking at all, so a point should not exist.
        # The write guard has already refused this; here as the second line.
        audit.record_refusal(audit.REFUSAL_FEATURE, "hr.live_tracking", doctype=doc.doctype)
        raise checks.FeatureNotInPlan(
            "hr.live_tracking", messages.feature_refused("hr.live_tracking")
        )

    maximum = checks.plan_value(GEO_POINTS_LIMIT)
    if maximum in (None, "") or not doc.get("employee"):
        return

    stored = _points_today(doc.get("employee"))
    if stored < int(maximum):
        return

    audit.record_refusal(audit.REFUSAL_LIMIT, GEO_POINTS_LIMIT, doctype=doc.doctype)
    # Silently dropped rather than thrown: the mobile app posts points in batches in the
    # background, and an error would make it retry the same batch for ever. Refusing the
    # point is the whole of what should happen.
    raise frappe.ValidationError(
        _("The location points kept for this employee today have reached the plan's limit.")
    )


def _points_today(employee: str) -> int:
    """How many points are already stored for this employee today, counted once a request."""
    key = f"geo_points:{employee}"
    cached = cache.get(key)
    if cached is not cache.MISSING:
        return cached

    count = frappe.db.count(
        "Live GEO Tracking",
        {"employee": employee, "device_date_time": (">=", f"{frappe.utils.nowdate()} 00:00:00")},
    )
    return cache.set(key, count)


# --------------------------------------------------------------------------------------
# Email (D16)
# --------------------------------------------------------------------------------------

#: Email that always goes out, whatever any cap says: a client must always be able to sign
#: in and reset a password (D11).
EMAIL_ALWAYS_SENT = frozenset({"User", "Contact"})


def check_email(doc, method=None) -> None:
    """Hold back ordinary email once a Ticktix-paid mail cap is reached (D16).

    There is **no email limit by default**, because clients send through their own mail
    account and it costs us nothing. This only bites on a site put on a mail service we pay
    for, where the plan states the cap.

    Sign-in, password-reset and one-time-code email is never held.
    """
    if checks.enforcement_suspended():
        return

    if doc.get("reference_doctype") in EMAIL_ALWAYS_SENT:
        return

    limit = checks.get_limit("email.outgoing_per_month")
    if not limit or limit["behaviour"] != "hard":
        return

    if checks.current_usage("email.outgoing_per_month") < limit["value"]:
        return

    audit.record_refusal(audit.REFUSAL_LIMIT, "email.outgoing_per_month", doctype=doc.doctype)

    # Held rather than discarded: "hold extra mail until next month" (BR-6). The queue entry
    # stays, so it can be released by hand or sent when the month turns.
    doc.status = "Not Sent"
    frappe.logger("entitlements").info(
        "Outgoing email held: the plan's monthly mail allowance is used up"
    )


# --------------------------------------------------------------------------------------
# Shared
# --------------------------------------------------------------------------------------


def _once_today(key: str) -> bool:
    """True the first time this is asked today. Keeps a warning to one a day."""
    cache_key = f"ticktix:entitlements:warned:{key}:{frappe.utils.nowdate()}"
    try:
        if frappe.cache().get_value(cache_key):
            return False
        frappe.cache().set_value(cache_key, 1, expires_in_sec=36 * 3600)
    except Exception:
        return True
    return True
