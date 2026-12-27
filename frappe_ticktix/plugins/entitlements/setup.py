"""
What entitlements needs in place on a site.

Run after install and after every migrate. Everything here is idempotent, so a migrate that
runs it twice changes nothing the second time.

Four things:

* the ``ticktix_plan_frozen`` field on Employee and Asset, which is how a downgrade leaves a
  record read-only and exportable instead of deleting it (D13);
* the ``CRM Agent`` and ``CRM Viewer`` roles, which are what make a CRM seat countable and
  stop an ERP billing clerk being charged as one (D4);
* an opening seat reading, so a site's first month has a floor to measure its peak against;
* the lending and canteen fields hidden where the plan does not include them (WP0 §8.1,
  :mod:`frappe_ticktix.custom.feature_fields`).
"""

from __future__ import annotations

import frappe

FROZEN_FIELD = "ticktix_plan_frozen"

#: Where the frozen flag goes. These are the two record-count meters with a hard cap on a
#: free plan, so they are the two where a downgrade can leave records over the cap (D13).
FROZEN_ON = ("Employee", "Asset")


def after_install() -> None:
    run()


def after_migrate() -> None:
    run()


def run() -> dict[str, int]:
    """Put everything entitlements needs in place."""
    created = {
        "fields": create_frozen_fields(),
        "user_fields": create_user_fields(),
        "roles": create_crm_roles(),
    }
    backfill_seat_history()
    # Last, after the fixtures and setup_hr_customizations have re-created the fields
    # (which resets hidden): the lending and canteen fields follow the plan (WP0 §8.1).
    from frappe_ticktix.custom.feature_fields import apply_feature_field_visibility

    created["feature_fields"] = sum(apply_feature_field_visibility().values())
    # Roles an upgrade has added reach every Company Admin (WP1 §8).
    from frappe_ticktix.plugins.entitlements.company_admin import sync_company_admins

    created["company_admins"] = sync_company_admins()
    frappe.db.commit()
    return created


# --------------------------------------------------------------------------------------
# The frozen flag
# --------------------------------------------------------------------------------------


def create_frozen_fields() -> int:
    """The frozen markers on Employee, Asset, HD Agent and User: WP5 owns them (§7.4)."""
    from frappe_ticktix.plugins.limits.install import make_custom_fields

    make_custom_fields()
    return 0


# --------------------------------------------------------------------------------------
# The staff and Company Admin fields on User (WP1 §7.1, §8)
# --------------------------------------------------------------------------------------


def create_user_fields() -> int:
    """Two hidden fields on User, set only by our code (``staff.guard_staff_fields``).

    ``ticktix_staff_zitadel_id`` finds a staff member's local user, hides it from the client
    and lets the leaver job disable it. It never grants anything: staff access comes only
    from the verified session (WP1 §7.1). ``ticktix_company_admin`` marks the client's
    Company Admin (D21).
    """
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

    wanted = {
        "ticktix_staff_zitadel_id": {
            "fieldname": "ticktix_staff_zitadel_id",
            "label": "Ticktix Staff ID",
            "fieldtype": "Data",
            "hidden": 1,
            "read_only": 1,
            "no_copy": 1,
            "search_index": 1,
            "insert_after": "enabled",
        },
        "ticktix_company_admin": {
            "fieldname": "ticktix_company_admin",
            "label": "Company Admin",
            "fieldtype": "Check",
            "default": "0",
            "hidden": 1,
            "read_only": 1,
            "no_copy": 1,
            "insert_after": "ticktix_staff_zitadel_id",
        },
    }
    missing = [
        df for name, df in wanted.items() if not frappe.db.exists("Custom Field", {"dt": "User", "fieldname": name})
    ]
    if missing:
        create_custom_fields({"User": missing}, update=False)
    return len(missing)


# --------------------------------------------------------------------------------------
# CRM roles
# --------------------------------------------------------------------------------------

#: The role a CRM seat is counted by. Only a CRM Agent may create or edit CRM records (D4).
CRM_AGENT = "CRM Agent"
#: Read and report access, free, and never counted on the CRM meter (D4).
CRM_VIEWER = "CRM Viewer"

#: The CRM records the two roles are about.
CRM_DOCTYPES = ("CRM Lead", "CRM Deal", "CRM Organization", "CRM Task", "CRM Note")


def create_crm_roles() -> int:
    """The two CRM roles (D4). Their edit rule is WP5's ``has_permission`` hook, with no
    Custom DocPerm rows (WP5 §6.3); ``limits.install`` creates them."""
    from frappe_ticktix.plugins.limits.install import make_roles

    return make_roles()


# --------------------------------------------------------------------------------------
# Seat history
# --------------------------------------------------------------------------------------


def backfill_seat_history() -> None:
    """Record an opening figure for each seat meter, once.

    Agents and CRM users are billed on their peak at the same moment, worked out from
    activations and deactivations. On a site that already has agents, nothing has moved, so
    there are no events and the peak would read as zero. This gives the first month a floor.
    """
    try:
        from frappe_ticktix.plugins.entitlements.meters import events

        events.backfill_opening_totals()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: seat backfill failed")
