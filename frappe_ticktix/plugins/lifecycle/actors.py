"""Who is acting, and through which channel (WP6 §3.2, §3.3)."""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.entitlements import audit, checks, messages

PAUSED_STATES = ("read_only", "suspended", "closed")

#: Web forms whose records are the client's inbound work (D28)
INBOUND_WEB_FORM_DOCTYPES = frozenset({"CRM Lead", "CRM Deal", "HD Ticket"})

EMAIL_PULL_JOB = "frappe.email.doctype.email_account.email_account.pull_from_email_account"
EMAIL_PULL_PATH = "/api/method/frappe.email.doctype.email_account.email_account.pull_emails"
LIVE_UPLOAD_PATH = "/api/method/frappe_ticktix.plugins.hr.geo_tracking.api.upload_live_points"

#: Refused by path while read-only or suspended (§3.4 Check, §4.4). These whitelisted
#: Helpdesk and CRM methods write with ``db_set`` / ``db.set_value`` / SQL, which runs no
#: ``doc_events``, so the write guard would not see them. Found by scanning helpdesk 16.2.1 and
#: crm 16.3.0 on 14 Dec 2026. Left open: marking notifications read, a user's own default view,
#: and the Twilio recording webhook (Guest, an inbound channel).
CLIENT_WRITE_PATHS = tuple(
    "/api/method/" + m
    for m in (
        "helpdesk.api.contact.delete_contact",
        "helpdesk.api.knowledge_base.set_pinned_articles",
        "helpdesk.api.comment.toggle_reaction",
        "helpdesk.helpdesk.doctype.hd_ticket.api.split_ticket",
        "helpdesk.helpdesk.doctype.hd_ticket.hd_ticket.reply_via_agent",
        "crm.api.email.send_scheduled_email_now",
        "crm.domain_enrichment.api.undo",
        "crm.integrations.api.set_default_calling_medium",
        "crm.fcrm.doctype.fcrm_note.fcrm_note.set_pinned",
        "crm.fcrm.doctype.erpnext_crm_settings.erpnext_crm_settings.reset_erpnext_form_script",
    )
)
#: Telephony and WhatsApp webhooks: calls and messages from the client's customers, kept in
#: read-only and suspended like inbound email (PO-17 (2), 14 Dec 2026). They arrive as Guest.
#: CRM's Facebook lead sync needs no entry: it runs as a scheduled job, which is not stopped.
INBOUND_WEBHOOK_PATHS = tuple(
    "/api/method/" + m
    for m in (
        "crm.integrations.twilio.api.voice",
        "crm.integrations.twilio.api.twilio_incoming_call_handler",
        "crm.integrations.twilio.api.update_recording_info",
        "crm.integrations.twilio.api.update_call_status_info",
        "crm.integrations.exotel.handler.handle_request",
        "telephony.twilio.api.voice",
        "telephony.twilio.api.twilio_incoming_call_handler",
        "telephony.twilio.api.update_recording_info",
        "telephony.twilio.api.update_call_status_info",
        "telephony.exotel.handler.handle_request",
        "frappe_whatsapp.utils.webhook.webhook",
    )
)
#: Refused for everyone, staff included (live tracking, §4.4)
READ_ONLY_REFUSED_PATHS = (LIVE_UPLOAD_PATH,)


def is_client_user(user: str | None = None) -> bool:
    """The client's own signed-in users: not Administrator, staff, Guest or a Website User."""
    user = user or frappe.session.user
    memo = getattr(frappe.local, "ticktix_client_user", None)
    if memo is None:
        memo = frappe.local.ticktix_client_user = {}
    if user in memo:
        return memo[user]
    if user in ("Administrator", "Guest"):
        answer = False
    elif user == frappe.session.user and checks.is_staff():
        answer = False
    elif user != frappe.session.user and user in checks.staff_user_ids():
        answer = False
    else:
        answer = frappe.db.get_value("User", user, "user_type") != "Website User"
    memo[user] = answer
    return answer


def set_context(value: str | None) -> None:
    frappe.local.ticktix_inbound = value


def inbound_context() -> str | None:
    """``email``, ``web_form``, ``webhook``, ``checkin``, ``payroll`` or None."""
    context = getattr(frappe.local, "ticktix_inbound", None)
    if context:
        return context
    if frappe.flags.in_web_form:
        form = (frappe.form_dict or {}).get("web_form")
        if form and frappe.db.get_value("Web Form", form, "doc_type") in INBOUND_WEB_FORM_DOCTYPES:
            return "web_form"
    return None


def is_paused_state(state: str | None = None) -> bool:
    return (state or checks.subscription_state()) in PAUSED_STATES


def set_request_context() -> None:
    """``before_request``: recognise a manual email pull; refuse the live-tracking upload."""
    frappe.local.ticktix_inbound = None
    if checks.enforcement_suspended() or not is_paused_state():
        return
    path = getattr(getattr(frappe.local, "request", None), "path", "") or ""
    if path == EMAIL_PULL_PATH:
        set_context("email")
    if path in INBOUND_WEBHOOK_PATHS:
        set_context("webhook")
    if path in READ_ONLY_REFUSED_PATHS:
        _refuse_path("hr.live_tracking")
    if path in CLIENT_WRITE_PATHS and is_client_user():
        _refuse_path("platform.read_only")


def _refuse_path(key: str) -> None:
    audit.record_refusal(audit.REFUSAL_READ_ONLY, key)
    frappe.local.response["http_status_code"] = 403
    frappe.throw(messages.render("M7"), frappe.PermissionError)


def set_job_context(method=None, kwargs=None, transaction_type=None, **_kw) -> None:
    """``before_job``: the email pull job is the email channel (§3.3)."""
    frappe.local.ticktix_inbound = "email" if method == EMAIL_PULL_JOB else None
    frappe.local.ticktix_client_user = {}
