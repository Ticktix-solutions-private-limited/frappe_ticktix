"""
Layer 2: the request guard.

Every request passes through here, so this is the gate that covers the channels BR-16 lists
in one place: the desk's data calls, the REST API, the mobile app, the helpdesk and CRM
single-page apps, the customer portals, web forms, reports and search.

It matters because it does **not** go through Frappe's permission system, and so neither of
the two things that defeat the permission layer defeats it:

* ``Administrator`` short-circuits ``has_permission`` before any hook runs. Administrator
  stays with Ticktix (D21, D62) but is gated by the plan like anyone else (PO-4), so this
  guard is what stops it;
* the ``has_permission`` hook only fires with a document in hand, so it cannot stop a list
  view or a new document.

It runs in ``auth_hooks``, after every kind of sign-in (cookie, JWT, API key, OAuth), so the
user is known by the time it decides anything, and the mobile app's calls pass through it
like any other (technical notes §9 row 4, code review CS-5).

The whole request budget for entitlements is 20 ms (§11), so this does no database work on
the common path: the plan comes from Redis and the doctype is looked up in a dict built at
import.

Technical notes §5 layer 4, workflow diagram 2.
"""

from __future__ import annotations

import re
from typing import Any

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import audit, cache, checks, messages, registry
from frappe_ticktix.plugins.entitlements.guards import api_limit, records

# --------------------------------------------------------------------------------------
# Paths that are never gated
# --------------------------------------------------------------------------------------

#: Prefixes that carry no entitlement decision: static files, the socket, and the signed
#: control-plane endpoint a site needs in order to learn what its plan even is.
OPEN_PREFIXES = (
    "/assets/",
    "/files/",
    "/private/files/",
    "/socket.io/",
    "/favicon",
    "/robots.txt",
    "/.well-known/",
)

#: Methods that must answer whatever the plan says. Signing in, signing out, the signed
#: refresh endpoint, and the health check our own monitoring calls. A suspended site still
#: has to let its administrator sign in and read the message telling them why (Appendix B.4).
OPEN_METHODS = frozenset(
    {
        "login",
        "logout",
        "frappe.integrations.oauth2_logins.custom",
        "frappe.integrations.oauth2_logins.get_social_login_providers",
        "frappe.core.doctype.user.user.reset_password",
        "frappe.www.login.login_via_token",
        "frappe.ping",
        "frappe_ticktix.api.ticktix_login",
        "frappe_ticktix.api.ticktix_logout",
        "frappe_ticktix.api.mobile_login",
        "frappe_ticktix.api.mobile_logout",
        "frappe_ticktix.api.v1.jwt_api.health_check",
        "frappe_ticktix.plugins.entitlements.api.refresh",
        "frappe_ticktix.plugins.entitlements.api.plan_and_usage",
        "frappe_ticktix.plugins.entitlements.api.monthly_history",
        # the M1 / M2 text itself, which is what a refusal points at (WP2 §8.4)
        "frappe_ticktix.plugins.entitlements.api.lock_message",
    }
)

#: Export, which is on every plan and in every state, including a suspended account
#: (BRL-9, BR-8). A client who is leaving us still gets their data.
EXPORT_METHODS = frozenset(
    {
        "frappe.desk.reportview.export_query",
        "frappe.core.doctype.data_export.exporter.export_data",
        "frappe.desk.query_report.export_query",
        "frappe.utils.print_format.download_pdf",
        "frappe.utils.print_format.download_multi_pdf",
        "frappe.core.doctype.data_import.data_import.download_template",
    }
)

#: Endpoints that answer with an aggregate and nothing else: a count, a chart series, a
#: number card, a group-by tally. These are **not** the user going anywhere. The desk fires
#: them unasked while drawing a page — the workspace shortcut widget counts the records
#: behind every shortcut on load (``shortcut_widget.js``), a dashboard refreshes its charts,
#: a list view tallies its sidebar — so refusing one does not stop anybody reaching
#: anything; it only throws a dialog over a page the client is entitled to.
#:
#: That was the bug D19 line 50 names: an HR Professional client opening **Shift &
#: Attendance**, a sidebar their plan includes, met "not permitted" because the workspace
#: carries a **Shift Request** shortcut and Shift Request is Workforce-only. The screen was
#: theirs; only one tile on it was not.
#:
#: Letting these through is safe because layer 5 already answers them correctly. Every one
#: resolves through ``DatabaseQuery`` (``reportview.get_count`` builds on ``execute``, the
#: cards and charts on ``frappe.get_list``, the group-by on ``frappe.qb.get_query`` with
#: ``ignore_permissions=False``), and our ``permission_query_conditions`` hook is registered
#: against ``"*"``, which ``db_query`` applies with no shortcut for Administrator. So a gated
#: doctype counts zero. Zero is the truthful answer, and the widget drops a zero count
#: silently, so nothing is shown and nothing leaks.
#:
#: Navigation is unaffected: opening the list itself goes through ``reportview.get``, and
#: opening a record through ``form.load.getdoc``, neither of which is here. Those still meet
#: the M1 / M2 page, which is what the client is meant to see when they reach for something
#: their plan does not carry.
COUNT_METHODS = frozenset(
    {
        "frappe.client.get_count",
        "frappe.desk.reportview.get_count",
        "frappe.desk.reportview.get_sidebar_stats",
        "frappe.desk.listview.get_group_by_count",
        "frappe.desk.doctype.number_card.number_card.get_result",
        "frappe.desk.doctype.number_card.number_card.get_percentage_difference",
        "frappe.desk.doctype.dashboard_chart.dashboard_chart.get",
    }
)

#: The arguments that name a doctype on the whitelisted methods the desk and the SPAs use.
#: ``doctype`` covers nearly everything; the others are the exceptions.
DOCTYPE_ARGS = ("doctype", "dt", "ref_doctype", "reference_doctype", "parenttype")

#: The arguments that name a report. A report is nearly always covered by the doctype it
#: reads, which arrives as ``ref_doctype`` above, but not always: ``Audit System Hooks``
#: reports on ``Property Setter``, which every plan can configure, while §3.5 keeps the
#: report itself to Ticktix staff.
REPORT_ARGS = ("report_name", "report")

_RESOURCE = re.compile(r"^/api/resource/([^/?]+)")
_V2_DOCUMENT = re.compile(r"^/api/v2/(?:document|doctype)/([^/?]+)")
_METHOD = re.compile(r"^/api/(?:v2/)?method/([^/?]+)")


# --------------------------------------------------------------------------------------
# The guard
# --------------------------------------------------------------------------------------


def guard() -> None:
    """Refuse a request that asks for something this client's plan does not include.

    Hooked on ``auth_hooks``, which Frappe runs in ``validate_auth`` after every kind of
    sign-in (cookie session, the JWT middleware in ``before_request``, API key and OAuth), so
    the user is the real caller on every channel (WP2 §4.5, code review CS-5). It is not in
    ``before_request``, where an API-key or OAuth caller is still Guest.

    Never raises anything a user would read as a technical error. Everything it refuses
    carries an Appendix B message naming the feature, the plan that has it and who to
    contact (BR-5.5).
    """
    if not hasattr(frappe.local, "request"):
        return

    if checks.enforcement_suspended():
        return

    path = frappe.local.request.path or ""

    if path.startswith(OPEN_PREFIXES):
        return

    try:
        _check(path)
        # The client's own systems: integrations on the plan, and the hourly limit (§10)
        api_limit.check()
    except (
        checks.FeatureNotInPlan,
        frappe.PermissionError,
        frappe.DoesNotExistError,
        frappe.TooManyRequestsError,
    ):
        # DoesNotExistError is the deliberate "not found" for a screen no plan carries (D63),
        # a refusal like the others, and must never fall into the catch-all below.
        raise
    except Exception:
        # A guard that throws for its own reasons must not take the site down. Report it and
        # let the request through: the write guard and the permission layers are still there,
        # so a bug here degrades the gate rather than removing it.
        frappe.log_error(frappe.get_traceback(), "Entitlements: request guard failed")


def _check(path: str) -> None:
    plan = checks.get_plan()
    staff = checks.is_staff()

    # A site that has never been given a plan. Everyone but Ticktix staff sees banner B8,
    # and nothing else happens here: there is no plan to enforce yet (TN §2.1).
    if not plan.provisioned:
        if staff or frappe.session.user == "Guest":
            return
        _refuse_site_not_ready()

    method = _requested_method(path)

    if method in OPEN_METHODS:
        return

    # Export is never withheld, on any plan or in any state (BRL-9).
    if method in EXPORT_METHODS:
        return

    if staff:
        return

    # A paused account: nobody signs in, and the page says why with our contact details
    # (D14, Appendix B.4). Export stays available to the client's administrator on request,
    # which is the EXPORT_METHODS allowance above.
    if checks.is_suspended(plan=plan):
        # Only the client's own users are stopped (D28, WP6 §5): Helpdesk portal customers and
        # the inbound channels go on. lifecycle.suspended sends a desk user to the paused page.
        from frappe_ticktix.plugins.lifecycle import actors

        if actors.is_client_user():
            _refuse_suspended()

    if method:
        _check_method(method)

    # An aggregate-only read the desk fired while drawing a page. The endpoint itself was
    # checked just above; what it is counting is left to layer 5, which answers nothing.
    if method in COUNT_METHODS:
        return

    # Before the doctype, because a report can be closed while what it reads is open: a
    # report run also carries a ``ref_doctype``, so checking the doctype first would say
    # yes on behalf of the report.
    report = _requested_report()
    if report:
        _check_report(report)

    doctype = _requested_doctype(path)
    if doctype:
        _check_doctype(doctype, method)


# --------------------------------------------------------------------------------------
# What was asked for
# --------------------------------------------------------------------------------------


def _requested_method(path: str) -> str | None:
    """The whitelisted method this request is calling, if any."""
    match = _METHOD.match(path)
    if match:
        return match.group(1)

    # The desk posts to /api/method/<dotted> but also reaches a few endpoints through the
    # command in the form data.
    command = frappe.local.form_dict.get("cmd")
    return command or None


def _requested_doctype(path: str) -> str | None:
    """The doctype this request is about, if any.

    Looked for in the REST path first, then in the arguments, which is where the desk's data
    calls and the single-page apps put it.
    """
    for pattern in (_RESOURCE, _V2_DOCUMENT):
        match = pattern.match(path)
        if match:
            from urllib.parse import unquote

            return unquote(match.group(1))

    for arg in DOCTYPE_ARGS:
        value = frappe.local.form_dict.get(arg)
        if value and isinstance(value, str):
            return value

    return None


def _requested_report() -> str | None:
    """The report this request is running, if any.

    Every way of running one names it in the arguments: ``frappe.desk.query_report.run``,
    ``get_script`` and ``get_prepared_report_result`` all take ``report_name``, and the
    Prepared Report records it as ``report``.
    """
    for arg in REPORT_ARGS:
        value = frappe.local.form_dict.get(arg)
        if value and isinstance(value, str):
            return value

    return None


# --------------------------------------------------------------------------------------
# The decisions
# --------------------------------------------------------------------------------------


def _check_method(method: str) -> None:
    """Refuse a gated endpoint.

    This is what closes the single-page apps. The helpdesk, CRM and HRMS front ends are Vue
    applications that call their own whitelisted methods, so hiding something in the desk
    does nothing to them: the gate has to sit on the endpoint (TN §1).
    """
    # D70: placed by where it lives, the same rules the upgrade check uses
    from frappe_ticktix.plugins.entitlements import placement

    placed = placement.place(method)
    if placed.kind == "doctype":
        # A method in a doctype's own file is open exactly when the doctype is.
        keys = registry.keys_for_doctype(placed.doctype, placed.module)
        if not keys or any(checks.has_feature(key) for key in keys):
            return
        if records.has_primary(placed.doctype) or records.support_for(placed.doctype) is not None:
            return
        audit.record_refusal(audit.REFUSAL_FEATURE, keys[0], doctype=placed.doctype)
        _refuse_feature(keys, doctype=placed.doctype)
        return

    keys = placed.keys if placed.kind == "keys" else ()
    if not keys:
        return

    if any(checks.has_feature(key) for key in keys):
        return

    audit.record_refusal(audit.REFUSAL_FEATURE, keys[0])
    _refuse_feature(keys)


#: Methods that open a list or a form. A doctype the plan gives only for picking in a link
#: field (``records.SUPPORT``, access "select") is refused on these and nothing else.
#: Not ``getdoctype``: a form that links to the doctype loads its fields too (Payroll Entry
#: loads Cost Center; found by the browser check, 14 Dec 2026), and the fields alone open
#: nothing; the list and the record stay refused.
OPENING_METHODS = frozenset(
    {
        "frappe.desk.form.load.getdoc",
        "frappe.desk.reportview.get",
        "frappe.desk.reportview.get_list",
        "frappe.client.get",
        "frappe.client.get_list",
    }
)


def _check_doctype(doctype: str, method: str | None = None) -> None:
    """Refuse a doctype the plan does not include.

    Resolved through the registry, which maps a doctype to the keys that cover it, directly
    or through its whole module. Gating a module covers the doctypes a future upgrade adds,
    which is what BRL-14 asks for.
    """
    module = _module_of(doctype)
    keys = registry.keys_for_doctype(doctype, module)
    if not keys:
        return

    if any(checks.has_feature(key) for key in keys) or records.has_primary(doctype):
        return

    # D69: reading the records already there is allowed; writing and the feature's reports
    # and actions are not.
    from frappe_ticktix.plugins.entitlements.guards import kept_records

    if kept_records.allows_request(doctype, method, module, keys):
        return

    # Supporting records (WP2 §5.11): the lower layers narrow the list to what the plan
    # gives. Only opening a select-only doctype as a list or form is refused here.
    if records.support_for(doctype) is not None:
        rest = method is None and frappe.local.request.path.startswith(("/api/resource/", "/api/v2/"))
        if not (records.opening_refused(doctype) and (method in OPENING_METHODS or rest)):
            return

    audit.record_refusal(audit.REFUSAL_FEATURE, keys[0], doctype=doctype)
    _refuse_feature(keys, doctype=doctype)


def _check_report(report: str) -> None:
    """Refuse a report the plan does not include.

    A report placed **by name** is decided by its keys. Any other follows the doctype it
    reads, looked up once per request (``_check_report_doctype``).
    """
    keys = registry.REPORT_KEYS.get(report)
    if not keys:
        _check_report_doctype(report)
        return

    if any(checks.has_feature(key) for key in keys):
        return

    audit.record_refusal(audit.REFUSAL_FEATURE, keys[0], doctype=report)
    _refuse_feature(keys)


def _check_report_doctype(report: str) -> None:
    """Refuse a report on a doctype the plan does not include.

    The desk runs a report with only its name (``query_report.run``, ``get_script``): no
    ``ref_doctype`` arrives, and Frappe's own check asks for "report" on the doctype without a
    record, which never reaches ``has_permission``. So the report's doctype is looked up here.
    D69's read exception does not apply: records kept from an earlier plan are listed, opened,
    printed and exported, but the feature's reports stay locked. Found by the browser check on
    14 Dec 2026 (Salary Register on HR Starter).
    """
    cache_key = f"report_doctype:{report}"
    doctype = cache.get(cache_key)
    if doctype is cache.MISSING:
        doctype = cache.set(cache_key, frappe.db.get_value("Report", report, "ref_doctype") or "")
    if not doctype:
        return

    keys = registry.keys_for_doctype(doctype, _module_of(doctype))
    if not keys or any(checks.has_feature(key) for key in keys) or records.has_primary(doctype):
        return
    if records.support_for(doctype) is not None:
        return

    audit.record_refusal(audit.REFUSAL_FEATURE, keys[0], doctype=report)
    _refuse_feature(keys, doctype=doctype)


def _module_of(doctype: str) -> str | None:
    """The module a doctype belongs to, cached per request.

    Read from the meta cache rather than the database, so a gated doctype costs no query.
    """
    cache_key = f"module:{doctype}"
    cached = cache.get(cache_key)
    if cached is not cache.MISSING:
        return cached or None

    try:
        module = frappe.get_meta(doctype).module
    except Exception:
        module = ""

    return cache.set(cache_key, module or "") or None


# --------------------------------------------------------------------------------------
# Refusals
# --------------------------------------------------------------------------------------


def _refuse_feature(key: str | tuple[str, ...], *, doctype: str | None = None) -> None:
    """Refuse with message M1 or M2: what it is, which plan has it, who to contact.

    A screen no plan carries (D9) gets Frappe's normal "not found" instead (D63).
    """
    checks.refuse_feature(key, doctype=doctype)


def _refuse_suspended() -> None:
    """Refuse a paused account, with our contact details (Appendix B.4, P1 or P1b)."""
    from frappe_ticktix.plugins.lifecycle.suspended import paused_text

    audit.record_refusal(audit.REFUSAL_SUSPENDED, "platform.suspended")
    frappe.local.response["http_status_code"] = 403
    frappe.throw(paused_text(), frappe.PermissionError)


def _refuse_site_not_ready() -> None:
    """Banner B8, as a refusal, for a site that has never been given a plan."""
    frappe.local.response["http_status_code"] = 503
    frappe.throw(messages.render("B8"), frappe.PermissionError)
