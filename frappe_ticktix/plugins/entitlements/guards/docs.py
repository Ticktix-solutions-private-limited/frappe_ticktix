"""
Layers 3, 4 and 5: documents.

Three gates with three different jobs:

* the **write guard** (layer 3) refuses a write, whatever route it came by: the desk, an
  import, the API, a scheduled job or server-side code. Like the request guard, it does not
  go through Frappe's permission system, so no role walks past it, Administrator included
  (PO-4). Only verified Ticktix staff pass, and that is logged.
* the **document permission** (layer 4) refuses opening or printing one gated or frozen
  document. ``Administrator`` does bypass this one inside Frappe, which is why it is not the lock: the
  request guard and the write guard stop Administrator.
* the **query condition** (layer 5) makes lists, reports, search and link fields come back
  empty for a gated doctype.

What the write guard refuses, in order:

1. a doctype whose feature is not in the plan (BR-5.1);
2. a write while the account is read-only, except payroll for a pay period that ended
   before or during read-only, which is a deliberate exception because that is the client's
   people being paid (D14, O5);
3. a record frozen by a downgrade, which is read-only but still exportable (D13, BRL-8);
4. a new record past a free plan's hard cap (BR-4.1), including a reactivation, because
   switching a record back on is how you would get round a cap on creation.

And what it never refuses: payroll, check-in and replying to a ticket, for a client who is
paying (BRL-6).

Technical notes §5 layers 2 and 3, §6.1, §6.2, §6.3.
"""

from __future__ import annotations

from typing import Any

import frappe
from frappe import _

from frappe_ticktix.plugins.entitlements import audit, cache, checks, messages, registry
from frappe_ticktix.plugins.entitlements.guards import records

#: The field a downgrade sets on a record that is above the new plan's cap. Read-only and
#: exportable; never deleted (D13, BRL-8).
FROZEN_FIELD = "ticktix_plan_frozen"

#: Our own bookkeeping. Gating these would mean a site could not record its own usage once a
#: plan lapsed, which is exactly when we most need the figures.
OURS = frozenset(
    {
        "Ticktix Usage Snapshot",
        "Ticktix Seat Event",
        "Ticktix Settings",
        "TickTix Settings",
    }
)

#: Frappe's own bookkeeping, written by the framework while it serves a request rather than
#: by a person making a change.
#:
#: These have to be exempt, and the reason is not convenience. A gate here does not restrict
#: the client, it breaks the site:
#:
#: * ``Error Log`` is written by :func:`frappe.log_error`, which is what *every* error
#:   handler in Frappe calls. Refusing it turns the handler itself into a second, fatal
#:   error — so an error anywhere becomes a white screen. That is how this was found: a
#:   failed logo download logged, the log was refused, and Plan and Usage died on a
#:   ``PermissionError`` about being read-only.
#: * ``Activity Log`` is inserted on every sign-in. Refusing it means nobody can sign in at
#:   all, when read-only is meant to leave a client able to view and export everything.
#: * ``Version``, ``Deleted Document`` and the rest follow a write that has already been
#:   allowed — a payroll run finishing under the read-only exception, say. Refusing the
#:   follow-up would undo the exception it was allowed under.
#: * ``Email Queue`` is how the site tells the client anything, our own notices included.
#:
#: None of this is client data and none of it is a client acting, so no plan rule reaches
#: it. Apps' own log doctypes come from the ``log_clearing_doctypes`` hook, below.
FRAMEWORK_INTERNAL = frozenset(
    {
        # Logs and diagnostics.
        "Error Log",
        "Error Snapshot",
        "Activity Log",
        "Access Log",
        "View Log",
        "Route History",
        "Scheduled Job Log",
        "Transaction Log",
        "Webhook Request Log",
        "Integration Request",
        "API Request Log",
        "Submission Queue",
        "Automation Run",
        # The trail a permitted write leaves behind it.
        "Version",
        "Deleted Document",
        "Document Follow",
        "Energy Point Log",
        # Telling people things, which read-only must not stop.
        "Email Queue",
        "Email Queue Recipient",
        "Notification Log",
        "Notification Settings",
        "Unhandled Email",
        "Reminder",
        # Signing in.
        "OAuth Bearer Token",
        "Token Cache",
    }
)

#: Doctypes the registry places in a plan **and** Frappe calls a log. The framework still
#: writes these itself, so the write guard stands down for them exactly as for any other
#: log; the plan still decides whether the client can reach them, through the navigation,
#: permission and query layers.
#:
#: ``Webhook Request Log`` sits under ``platform.integrations`` because a client without
#: integrations has no business reading it — but it is written by Frappe when a webhook
#: fires, and refusing that would fail the webhook rather than the client.
#:
#: The rest are ``platform.running_the_site``: §3.5 keeps a site's own logs and job queues
#: to Ticktix staff, so they had to be placed in order to come off the client's menus. The
#: moment they were, the write guard started refusing them, and ``Error Log`` is the one
#: doctype where that is fatal: ``frappe.log_error`` runs inside every error handler, so a
#: refusal there turns any first error into a second, worse one. That is the crash a site in
#: read-only state showed, and these entries are what keep it fixed.
#:
#: The opposite case is ``DuckDB Sync``, which is in Frappe's log-clearing list but is a
#: configuration a client creates, not a record of something that happened. Placing it in
#: the registry has to be able to refuse it, which is the whole of BRL-14: a feature a new
#: upstream release brings starts off rather than quietly becoming free for everyone.
WRITTEN_BY_THE_FRAMEWORK = frozenset(
    {
        "Webhook Request Log",
        "Error Log",
        "API Request Log",
        "View Log",
        "Patch Log",
        "Scheduled Job Log",
        "RQ Job",
        "RQ Worker",
        "Background Task",
        "Submission Queue",
        "Automation Trigger Queue",
    }
)


# --------------------------------------------------------------------------------------
# Layer 3: the write guard
# --------------------------------------------------------------------------------------


def before_insert(doc, method=None) -> None:
    """Refuse a new record the plan does not allow."""
    _guard(doc, creating=True)


def validate(doc, method=None) -> None:
    """Refuse a change the plan does not allow."""
    _guard(doc, creating=doc.is_new())


def before_submit(doc, method=None) -> None:
    """Refuse a submission the plan does not allow.

    Separate from validate because submitting is what makes a payslip real, and because a
    document can be drafted under one plan and submitted under another.
    """
    _guard(doc, creating=False)


def on_trash(doc, method=None) -> None:
    """Refuse deleting a gated doctype or record (WP2 §4.6a)."""
    if _standing_down(doc):
        return
    # Read-only, suspended and closed: plugins/lifecycle/guard.py (WP6 §3.4)
    # Deleting is a change too: a gated doctype, a gated record, or one of ours (WP2 §4.6a).
    _refuse_if_feature_off(doc, "delete")


def _guard(doc, *, creating: bool) -> None:
    if _standing_down(doc):
        return

    _refuse_if_feature_off(doc, "create" if creating else "write")
    # Read-only: plugins/lifecycle/guard.py (WP6 §3.4), with the D28 inbound channels.
    # Free caps and frozen records: plugins/limits (WP5 §3, §7.4), hooked per doctype.

    _strip_gated_fields(doc)


def _standing_down(doc) -> bool:
    """True when this write is not a client acting, so no gate applies.

    Installing, migrating and patching run as Administrator with no request and legitimately
    touch doctypes no plan includes. A gate there would brick an upgrade.

    The framework's own bookkeeping passes too, and :data:`FRAMEWORK_INTERNAL` says why at
    length: gating a log or a queued email does not restrict a client, it breaks the site.

    Ticktix staff pass, and what they do under bypass is logged, so an action is always
    attributable (BR-12.1).
    """
    if checks.enforcement_suspended():
        return True

    if doc.doctype in OURS or doc.doctype in internal_doctypes():
        return True

    # Our own set-up writing its standard records (WP7: a Work Site's Shift Location and
    # Location, our HD Form Scripts and template rows). Server-side only; the caller has
    # already checked the feature that asks for them.
    if frappe.flags.get("ticktix_system_write"):
        return True

    if checks.is_staff():
        keys = registry.keys_for_writing(doc.doctype, _module_of(doc.doctype))
        if keys:
            audit.record_bypass(keys[0], doctype=doc.doctype)
        return True

    return False


def internal_doctypes() -> frozenset[str]:
    """:data:`FRAMEWORK_INTERNAL`, plus every doctype an installed app calls a log.

    Frappe keeps a list of doctypes whose old rows are cleared on a schedule, and any app
    may add to it (``log_clearing_doctypes``). Something an app itself describes as a log is
    one by definition, so taking the hook means a newly installed app's logs are exempt
    without anyone having to remember to list them here.

    Read once per request. ``get_hooks`` returns a dict of lists even for one entry, so the
    keys are what we want and the values are retention days we have no use for.
    """
    cached = cache.get("internal_doctypes")
    if cached is not cache.MISSING:
        return cached

    doctypes = set(FRAMEWORK_INTERNAL)
    try:
        for hook in ("default_log_clearing_doctypes", "log_clearing_doctypes"):
            doctypes.update(frappe.get_hooks(hook) or {})
    except Exception:
        # A missing hook must not take a write down with it; the explicit list stands.
        pass

    # A doctype we have deliberately placed in a plan is a decision; the hook is a default,
    # and a decision beats a default. Without this, Frappe listing ``DuckDB Sync`` among the
    # doctypes whose old rows it clears was enough to let every client set up an analytics
    # sync of their whole database, which §3.5 says is off until it has been placed.
    placed = set(registry.DOCTYPE_KEYS) | set(registry.AUTHORING_KEYS)
    doctypes -= placed - WRITTEN_BY_THE_FRAMEWORK

    return cache.set("internal_doctypes", frozenset(doctypes))


def _refuse_if_feature_off(doc, ptype: str = "write") -> None:
    """Refuse a write to a doctype whose feature the plan does not include (BR-5.1).

    Asked of the *write*, which for a handful of definitions is a different question from
    the read: a ``Dashboard Chart`` may be read by any plan, because the desk reads one to
    draw a workspace, while building one is still Configure.
    """
    keys = registry.keys_for_writing(doc.doctype, _module_of(doc.doctype))
    if keys and not any(checks.has_feature(key) for key in keys):
        # Supporting records: an Assets client creating a fixed-asset Item (WP2 §5.11).
        # The trial's last pay period (BR-8.1 T7, banner B9): lifecycle.payroll.
        from frappe_ticktix.plugins.lifecycle import payroll

        if not (
            records.has_primary(doc.doctype)
            or records.support_allows(doc, ptype)
            or payroll.trial_window_allows(doc)
        ):
            audit.record_refusal(audit.REFUSAL_FEATURE, keys[0], doctype=doc.doctype)
            checks.refuse_feature(keys, doctype=doc.doctype)

    # Some records only: an Assignment Rule on tickets, a Query Report, our own fields.
    if records.system_owned(doc):
        audit.record_refusal(audit.REFUSAL_FEATURE, "platform.running_the_site", doctype=doc.doctype)
        frappe.throw(_("This is part of the Ticktix product and only Ticktix can change it."), frappe.PermissionError)
    key = records.refused_key(doc, ptype)
    if key:
        audit.record_refusal(audit.REFUSAL_FEATURE, key, doctype=doc.doctype)
        checks.refuse_feature(key, doctype=doc.doctype)


# --------------------------------------------------------------------------------------
# Field-level gates
# --------------------------------------------------------------------------------------


#: Gated fields withheld without a word: the check-in still works, the location is not kept
#: (BR-5.2, scenario 10). The lending and canteen fields are hidden and nobody types them.
SILENT_FIELDS = frozenset(
    {
        ("Employee Checkin", "latitude"),
        ("Employee Checkin", "longitude"),
        ("Employee Checkin", "geolocation"),
    }
)


def _strip_gated_fields(doc) -> None:
    """Withhold only the part of a shared form that the plan does not cover (BR-5.2).

    The example from the requirements: below Workforce, staff can still check in from the
    phone, and no location is stored. The check-in is not refused; the latitude and longitude
    are simply not kept, whatever HR Settings says (TN §4.1).
    """
    gated = registry.FIELDS_GATED.get(doc.doctype)
    if not gated:
        return

    for key, fieldname in gated:
        if checks.has_feature(key):
            continue
        if not doc.meta.has_field(fieldname):
            continue
        if doc.get(fieldname) in (None, "", 0):
            continue

        # A person who just typed a value is told why it cannot be kept (WP2 §6). The
        # check-in location is the exception: BR-5.2 has the check-in go through and the
        # location quietly not stored. A value nobody changed (a background save of an old
        # record) is withheld silently, as before.
        changed = doc.is_new() or doc.has_value_changed(fieldname)
        if changed and (doc.doctype, fieldname) not in SILENT_FIELDS and getattr(frappe.local, "request", None):
            audit.record_refusal(audit.REFUSAL_FEATURE, key, doctype=doc.doctype)
            checks.refuse_feature(key, doctype=doc.doctype)

        doc.set(fieldname, None)
        audit.record_refusal(audit.REFUSAL_FEATURE, key, doctype=doc.doctype)


# --------------------------------------------------------------------------------------
# Layer 4: document permission
# --------------------------------------------------------------------------------------


def has_permission(doc, ptype=None, user=None, debug=False) -> bool:
    """Refuse opening or printing a gated or frozen document.

    Registered against ``"*"``, which Frappe supports for this hook. It only ever denies:
    controller permissions cannot grant anything the role system did not already give
    (``frappe/permissions.py`` ``has_controller_permissions``).

    Not the lock. Frappe calls this only with a document in hand, so it cannot stop a list
    view or a new document, and it is skipped entirely for ``Administrator``. The request
    guard and the write guard are what actually hold.
    """
    try:
        if checks.enforcement_suspended() or checks.is_staff(user):
            return True

        module = _module_of(doc.doctype)
        keys = registry.keys_for_doctype(doc.doctype, module)
        if keys and not any(checks.has_feature(key, user=user) for key in keys):
            if not (records.has_primary(doc.doctype) or records.support_allows(doc, ptype)):
                # D69: a record of a feature no longer on the plan can still be read
                from frappe_ticktix.plugins.entitlements.guards import kept_records

                if not ((ptype or "read") in kept_records.READ_PTYPES
                        and kept_records.readable(doc.doctype, module, keys)):
                    return False

        if records.refused_key(doc, ptype):
            return False

        if ptype in ("write", "create", "submit", "cancel", "delete"):
            # The definitions whose read is open and whose write is not, so a client who
            # cannot build a chart still cannot edit the one their workspace draws.
            writing = registry.AUTHORING_KEYS.get(doc.doctype)
            if writing and not any(checks.has_feature(key, user=user) for key in writing):
                return False

            # A frozen asset stays readable and exportable; changing it is refused (BRL-8).
            # Cancelling adds no use, so it stays open (WP5 §7.4). A frozen employee is
            # Inactive, which HRMS itself refuses work for, and can be reactivated within the cap.
            if (
                doc.doctype == "Asset"
                and ptype != "cancel"
                and doc.get(FROZEN_FIELD)
                and not frappe.flags.ticktix_limits_system
            ):
                return False

        return True
    except Exception:
        # Never fail closed on an error here: an exception in a permission hook would lock
        # a client out of their own data. The other layers still apply.
        frappe.log_error(frappe.get_traceback(), "Entitlements: document permission failed")
        return True


# --------------------------------------------------------------------------------------
# Layer 5: query conditions
# --------------------------------------------------------------------------------------


def permission_query_conditions(user=None, doctype=None) -> str:
    """Make a gated doctype's lists, reports, search and link fields come back empty.

    Registered against ``"*"``, which Frappe supports for this hook
    (``frappe/model/db_query.py``). Everything that reads through ``db_query`` is covered by
    it in one place, which is most of what a user sees.

    Returns a condition, not a refusal, because a list view that is empty reads better than
    one that throws: the client sees nothing rather than an error, and the UI layer offers
    the upgrade hint.

    Asked of the write, deliberately. A doctype placed with ``authoring_only`` has an open
    read so the desk can fetch the one definition it needs by name, and that is all it
    needs — nothing draws a page by listing every ``Dashboard Chart`` on the site. Leaving
    the list open as well would have handed a client who cannot build a chart a browsable
    catalogue of them, which is a wider hole than the one being closed.
    """
    try:
        if not doctype or checks.enforcement_suspended() or checks.is_staff(user):
            return ""

        conditions = []
        module = _module_of(doctype)
        keys = registry.keys_for_writing(doctype, module)
        if keys and not any(checks.has_feature(key, user=user) for key in keys):
            if not records.has_primary(doctype):
                support = records.support_condition(doctype)
                if support is None:
                    # D69: the records already there stay listed, read-only
                    from frappe_ticktix.plugins.entitlements.guards import kept_records

                    if not kept_records.readable(doctype, module, keys):
                        return "1=0"
                    support = ""
                if support:
                    conditions.append(f"({support})")

        record_condition = records.condition(doctype)
        if record_condition:
            conditions.append(record_condition)

        return " and ".join(conditions)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: query condition failed")
        return ""


# --------------------------------------------------------------------------------------
# Shared
# --------------------------------------------------------------------------------------


def _module_of(doctype: str) -> str | None:
    """The module a doctype belongs to, cached per request."""
    cache_key = f"module:{doctype}"
    cached = cache.get(cache_key)
    if cached is not cache.MISSING:
        return cached or None

    try:
        module = frappe.get_meta(doctype).module
    except Exception:
        module = ""

    return cache.set(cache_key, module or "") or None
