"""
Layer 6: what people see.

Hiding is not a gate. Frappe's own documentation is clear that hiding a module through
workspace roles, ``block_modules`` or a Module Profile does not stop anyone reaching the
doctype (TN §1), and the requirements say a feature that is off must be genuinely
unavailable, "not just hidden" (BR-5).

So nothing here is load-bearing. Its job is to stop a client meeting a wall in the first
place, and to tell them something useful when they do: a screen they cannot use should not
be on their menu, and a feature their plan does not include should offer an upgrade rather
than an error (BR-5.5, BR-9.1).

Three things happen here:

* the plan, the features that are on and the banners go into ``bootinfo``, so the desk and
  the mobile app can both read them without another call (technical notes §9 row 5);
* workspaces and modules whose features are all off are taken off the menu;
* the mobile app's views are gated, which closes the back door in F4: the HR app shows
  salary slips, expense claims and advances, and Starter and Free staff should never see
  those screens (BR-5.3).
"""

from __future__ import annotations

from typing import Any

import frappe

from frappe_ticktix.plugins.entitlements import checks, registry


# --------------------------------------------------------------------------------------
# bootinfo
# --------------------------------------------------------------------------------------


def extend_bootinfo(bootinfo) -> None:
    """Put the plan into the boot payload, next to the branding already there.

    Everything a front end needs to decide what to show, in one place, worked out on the
    server so the desk, the mobile app and the portals cannot disagree (BR-16).

    Deliberately no prices and no limits the user has no business seeing: an ordinary user
    sees nothing about billing, only the "not on your plan" message when they meet something
    that is off (BR-9.4).
    """
    try:
        plan = checks.get_plan()
        is_admin = "System Manager" in frappe.get_roles() or checks.is_staff()

        from frappe_ticktix.plugins.entitlements.api import banners

        bootinfo.ticktix_entitlements = {
            "provisioned": plan.provisioned,
            "state": plan.state,
            "brand": plan.brand,
            "contacts": plan.contacts,
            "is_staff": checks.is_staff(),
            "is_company_admin": _is_company_admin(),
            "features": sorted(_features_on(plan)),
            "products": {
                code: {"plan": bought.get("plan"), "plan_label": bought.get("plan_label")}
                for code, bought in (plan.products or {}).items()
            },
            "banners": banners(),
            # Only an administrator is shown anything about capacity, because only they can
            # act on it.
            "show_usage": is_admin,
        }
    except Exception:
        # The boot payload must never fail. A desk that will not load is far worse than a
        # desk without upgrade hints, and every real gate is elsewhere.
        frappe.log_error(frappe.get_traceback(), "Entitlements: bootinfo failed")


def _features_on(plan) -> set[str]:
    on = set()
    for feature in registry.FEATURES:
        if feature.staff_only and not checks.is_staff():
            continue
        if checks.has_feature(feature.key, plan=plan):
            on.add(feature.key)
    return on


# --------------------------------------------------------------------------------------
# Workspaces and modules
# --------------------------------------------------------------------------------------

#: Workspaces whose whole reason for existing is a feature. A workspace is hidden when every
#: key behind it is off, and left alone when any one of them is on, because a partly
#: available workspace is still worth opening.
WORKSPACE_FEATURES: dict[str, tuple[str, ...]] = {
    "Payroll": ("payroll.core",),
    "HR": ("hr.core",),
    "Shift & Attendance": ("hr.core", "hr.shift_roster"),
    "Recruitment": ("hr.recruitment",),
    "Performance": ("hr.performance",),
    "Expense Claims": ("hr.expenses",),
    "Employee Lifecycle": ("hr.lifecycle",),
    "Assets": ("asset.register",),
    "Accounting": ("erp.accounts",),
    "Selling": ("erp.selling",),
    "Buying": ("erp.buying",),
    "Stock": ("erp.stock",),
    "Manufacturing": ("mfg.core",),
    "Projects": ("erp.projects",),
    "Quality": ("erp.quality",),
    "Support": ("erp.legacy_support",),
    "CRM": ("erp.legacy_crm",),
}


def hidden_workspaces() -> set[str]:
    """Workspaces to take off this user's menu."""
    hidden = set()

    for workspace, keys in WORKSPACE_FEATURES.items():
        if not any(checks.has_feature(key) for key in keys):
            hidden.add(workspace)

    for workspace, keys in registry.WORKSPACE_KEYS.items():
        if not any(checks.has_feature(key) for key in keys):
            hidden.add(workspace)

    return hidden


def has_app_permission() -> bool:
    """Whether the Ticktix app shows on the apps screen.

    Hooked from ``add_to_apps_screen``. An app whose every screen is gated should not be on
    the screen at all.
    """
    try:
        if checks.is_staff():
            return True
        plan = checks.get_plan()
        if not plan.provisioned:
            return False
        return bool(plan.products)
    except Exception:
        return True


# --------------------------------------------------------------------------------------
# The mobile app
# --------------------------------------------------------------------------------------


@frappe.whitelist()
def mobile_app_views() -> dict[str, Any]:
    """Which views the mobile app may show, and which it must not.

    This closes one of the back doors in F4: the HR app has screens for salary slips,
    expense claims and advances, and on Starter and Free those are not part of the plan. The
    app asks this on start-up and leaves the gated tabs out.

    Hiding a tab is not the gate. The endpoints behind each of these screens are gated by
    the request guard, so an older build of the app that does not ask gets refused rather
    than served (BR-5.1).
    """
    allowed: list[str] = []
    withheld: list[str] = []

    from frappe_ticktix.plugins.entitlements.guards import kept_records

    for view, keys in registry.PWA_VIEW_KEYS.items():
        kept = kept_records.PWA_VIEW_DOCTYPES.get(view)
        if any(checks.has_feature(key) for key in keys) or (kept and kept_records.readable(kept)):
            # D69: an employee still sees their own old payslips
            allowed.append(view)
        else:
            withheld.append(view)

    plan = checks.get_plan()

    return {
        "allowed": sorted(allowed),
        "withheld": sorted(withheld),
        "state": plan.state,
        "read_only": checks.is_read_only(plan=plan),
        "brand": plan.brand,
        "contacts": plan.contacts,
        # The banners the app shows across the top, exactly as the desk shows them, so the
        # two channels say the same thing (BR-16).
        "banners": [
            banner
            for banner in _banners()
            if banner["code"] in ("B5", "B5b", "B6", "B7", "B8", "B9")
        ],
    }


def _banners() -> list[dict[str, Any]]:
    from frappe_ticktix.plugins.entitlements.api import banners

    try:
        return banners()
    except Exception:
        return []


def _is_company_admin() -> bool:
    try:
        from frappe_ticktix.plugins.entitlements.company_admin import is_company_admin

        return is_company_admin()
    except Exception:
        return False
