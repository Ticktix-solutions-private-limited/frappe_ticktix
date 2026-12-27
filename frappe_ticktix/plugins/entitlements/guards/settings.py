"""
Layer 7: settings the plan owns.

A client's System Manager can edit role permissions, workspace visibility, System Settings,
HR Settings, and the CRM and Helpdesk settings. So a restriction that lives in any of those
places is a restriction the client can simply undo (F4, BR-15.2).

The answer is not to stop them opening those screens — most of what is on them is genuinely
theirs — but to put the plan's values back whenever they change one. The worked scenario is
BRD §10.10: a client on Professional re-enables GPS tracking in HR Settings; check-ins still
store no location, and the attempt is logged.

Two kinds of field:

* **off-value fields** — the plan does not include the feature, so the switch is forced off:
  ``allow_geolocation_tracking`` below Workforce, ``enable_multi_currency_expense_claim``
  below Professional.
* **plan-owned values** — the feature is included, but **how much** of it is ours to decide,
  not the client's: the location reporting frequency and the maximum points a day are set by
  the plan and override whatever the client has typed (D6).

The strip in the write guard is the real defence for the first kind: even if this layer were
bypassed, a check-in below Workforce still stores no location, because the field is cleared
before insert. This layer exists so that the screen also tells the truth.

Technical notes §5 layer 6.
"""

from __future__ import annotations

from typing import Any

import frappe

from frappe_ticktix.plugins.entitlements import audit, cache, checks, registry


def enforce(doc, method=None) -> None:
    """Put the plan's values back on a settings document the client has just changed.

    Hooked on ``validate`` of each settings doctype the registry names, so the correction
    happens before the save rather than after it. The client sees the value they are left
    with, not the one they typed, which is less confusing than a silent revert on reload.
    """
    if checks.enforcement_suspended():
        return

    # Deliberately NOT skipped for Ticktix staff. A support engineer switching live tracking
    # on in HR Settings would otherwise leave a Professional client's site configured for
    # something their plan does not include, which would come back as a bug report. Staff
    # raise an override on our ERP instead, which is recorded and reverts on its own.

    forced = _force_off_values(doc)
    forced += _force_plan_values(doc)

    if forced:
        audit.record_refusal(
            audit.REFUSAL_FEATURE, "settings_override", doctype=doc.doctype
        )
        frappe.logger("entitlements").info(
            f"{doc.doctype}: {forced} field(s) set back to the plan's values"
        )


def _force_off_values(doc) -> int:
    """Force a switch off when the plan does not include the feature behind it."""
    owned = registry.SETTINGS_OWNED.get(doc.doctype)
    if not owned:
        return 0

    forced = 0
    for key, fieldname, off_value in owned:
        if checks.has_feature(key):
            continue
        if not doc.meta.has_field(fieldname):
            continue
        if doc.get(fieldname) == off_value:
            continue

        doc.set(fieldname, off_value)
        forced += 1

    return forced


def _force_off_values_in_table(doctype: str, meta) -> int:
    """:func:`_force_off_values` for every record of a doctype that is not a Single."""
    forced = 0
    for key, fieldname, off_value in registry.SETTINGS_OWNED.get(doctype, ()):
        if checks.has_feature(key) or not meta.has_field(fieldname):
            continue
        names = frappe.get_all(doctype, filters={fieldname: ("!=", off_value)}, pluck="name")
        for name in names:
            frappe.db.set_value(doctype, name, fieldname, off_value, update_modified=False)
        forced += len(names)
    return forced


def _force_plan_values(doc) -> int:
    """Set a value the plan owns, whatever the client typed (D6).

    Only applied where the feature is on. With the feature off, the off-value rule above has
    already switched the whole thing off and the frequency is moot.
    """
    owned = registry.SETTINGS_FROM_LIMIT.get(doc.doctype)
    if not owned:
        return 0

    forced = 0
    for key, fieldname, limit_key in owned:
        if not checks.has_feature(key):
            continue
        if not doc.meta.has_field(fieldname):
            continue

        # plan_value, not get_limit. These are not ceilings: the plan owns the value
        # outright and it is enforced by being applied. get_limit answers None as soon as a
        # behaviour is "unlimited", which would silently drop the plan's value and leave the
        # client's own setting in place — the exact thing D6 says must not happen.
        wanted = checks.plan_value(limit_key)
        if wanted in (None, ""):
            # The plan does not state this one, so the client's value stands. A value the
            # plan is silent about is not the plan's to set.
            continue

        if doc.get(fieldname) == wanted:
            continue

        doc.set(fieldname, wanted)
        forced += 1

    return forced


# --------------------------------------------------------------------------------------
# Applying the plan to settings outright
# --------------------------------------------------------------------------------------


def apply_to_all_settings() -> dict[str, Any]:
    """Put every plan-owned setting back, across every settings doctype the registry names.

    Run when a plan changes, because a client whose plan has just been downgraded has
    settings left over from the plan they were on. Without this they would stay as they were
    until somebody happened to open the screen.
    """
    if checks.enforcement_suspended():
        return {"applied": 0, "reason": "enforcement suspended"}

    doctypes = set(registry.SETTINGS_OWNED) | set(registry.SETTINGS_FROM_LIMIT)
    applied = 0
    touched = []

    for doctype in sorted(doctypes):
        try:
            meta = frappe.get_meta(doctype)
        except Exception:
            # The app that owns it is not installed, so there is nothing to correct.
            continue

        if not meta.issingle:
            # Shift Type, Location Tracking Settings (not a Single, WP2 F17) and Webhook have
            # many records. Every one is put back at once, in the database: the validate
            # hook catches the next save, this catches the records nobody saves.
            forced = _force_off_values_in_table(doctype, meta)
            if forced:
                applied += forced
                touched.append(doctype)
            continue

        try:
            doc = frappe.get_single(doctype)
        except Exception:
            continue

        forced = _force_off_values(doc) + _force_plan_values(doc)
        if forced:
            doc.flags.ignore_permissions = True
            doc.flags.ignore_validate_update_after_submit = True
            doc.save(ignore_permissions=True)
            applied += forced
            touched.append(doctype)

    # Assignment rules whose product's key is now off are switched off, not deleted (W-19).
    try:
        from frappe_ticktix.plugins.entitlements.guards.write_guards import disable_assignment_rules

        switched = disable_assignment_rules()
        if switched:
            applied += switched
            touched.append("Assignment Rule")
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: switching off assignment rules failed")

    # Foreign-currency invoices open when multiple currencies goes off get 30 days (PO-10)
    try:
        from frappe_ticktix.plugins.entitlements.guards.currency import sync_window

        sync_window()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: currency window failed")

    if applied:
        frappe.db.commit()

    return {"applied": applied, "doctypes": touched}


def on_plan_change() -> None:
    """React to a new plan arriving.

    Called after a successful plan fetch when the plan has actually changed. Two things need
    doing that a per-save hook cannot do: correct the settings the client is no longer
    entitled to, and clear the per-request caches so the rest of this process sees the new
    plan rather than the one it started with.
    """
    cache.clear()

    try:
        frappe.enqueue(
            "frappe_ticktix.plugins.entitlements.guards.settings.apply_to_all_settings",
            queue="short",
            enqueue_after_commit=True,
            job_id=f"ticktix-apply-settings-{frappe.local.site}",
            deduplicate=True,
        )
    except Exception:
        # No worker, for instance during a bench command. The next save of each settings
        # screen will correct it, and the write guard is already enforcing the real rule.
        pass
