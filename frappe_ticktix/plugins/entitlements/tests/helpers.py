"""
Putting a plan in force, for tests.

The real path is a signed fetch from our ERP. A test does not want a second site and a
network call to say "this client is on HR Professional", so these helpers build a payload
and put it straight into the request-local plan, which is where every check reads from.

Deliberately goes through :func:`contract.validate_plan_payload`, the same validation a
fetched plan passes, so a test cannot accidentally assert against a payload shape the real
path would have rejected.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone
from typing import Any

import frappe

from frappe_ticktix.plugins.entitlements import cache, contract
from frappe_ticktix.plugins.entitlements.plan import Plan


def build_plan(
    *,
    products: dict[str, Any] | None = None,
    features: list[str] | None = None,
    limits: dict[str, Any] | None = None,
    overrides: list[dict] | None = None,
    state: str = "active",
    hosting: str = "shared",
    staff: list | None = None,
    trial: dict | None = None,
    trials: list[dict] | None = None,
    payroll_finish_until: str | None = None,
    subscription: dict | None = None,
    pending_changes: list[dict] | None = None,
    staff_org_id: str | None = None,
) -> Plan:
    """Build a validated plan payload and wrap it as a Plan.

    ``trial`` is a shorthand for a one-entry ``trials`` list (D32). ``staff`` takes contract
    rows, or ``"zitadel:<id>"`` strings, which the contract reads as rows (emails are dropped,
    D27).
    """
    if trial is not None and trials is None:
        trials = [trial]
    payload = {
        "schema_version": contract.SCHEMA_VERSION,
        "plan_ref": "TEST",
        "issued_at": datetime.now(timezone.utc).isoformat(),
        "products": products or {},
        "features": features or [],
        "limits": limits or {},
        "overrides": overrides or [],
        "trials": trials or [],
        "pending_changes": pending_changes or [],
        "payroll_finish_until": payroll_finish_until,
        "subscription": {"state": state, "billing": "monthly", **(subscription or {})},
        "staff_org_id": staff_org_id,
        "staff": staff or [],
        "contacts": {
            "support_email": "support@example.com",
            "support_phone": "+91 99999 99999",
            "plans_link": "https://example.com/pricing",
        },
        "brand": {"name": "Ticktix"},
        "hosting": hosting,
    }
    validated = contract.validate_plan_payload(payload)
    return Plan(payload=validated, fetched_at=datetime.now(timezone.utc), provisioned=True)


@contextlib.contextmanager
def use_plan(plan: Plan):
    """Put a plan in force for the duration of the block, then put things back.

    Clears the per-request caches on the way in and out, because is_staff, the meters and
    the installed-app answers are all memoised per request and would otherwise be answers
    from the previous plan.
    """
    previous = getattr(frappe.local, "ticktix_plan", None)
    was_enforcing = frappe.flags.get("ticktix_enforce_in_test")

    _clear_caches()
    frappe.local.ticktix_plan = plan
    # Enforcement stands down during a test run, because a test site has no plan and every
    # app's fixtures would be refused. Our own tests opt back in, or they would assert
    # against gates that are not running.
    frappe.flags.ticktix_enforce_in_test = True

    try:
        yield plan
    finally:
        frappe.local.ticktix_plan = previous
        frappe.flags.ticktix_enforce_in_test = was_enforcing
        _clear_caches()


def _clear_caches() -> None:
    cache.clear()


# ------------------------------------------------------------------ ready-made plans


def _with_limits(kw: dict, defaults: dict) -> dict:
    """Merge a caller's limits over a ready-made plan's own, rather than colliding with them.

    Without this, passing ``limits=`` to one of the plans below would be two values for the
    same keyword argument, and the obvious thing to write in a test would be a TypeError.
    """
    merged = dict(kw)
    merged["limits"] = {**defaults, **(kw.get("limits") or {})}
    return merged


def hr_free(**kw) -> Plan:
    """HR Free: ten employees, hard capped, and no payroll by any route (§7.1)."""
    return build_plan(
        products={
            "hr": {
                "plan": "free",
                "plan_label": "Free",
                "meter": "hr.employees",
                "hard_cap": 10,
            }
        },
        features=["hr.core"],
        # Merged rather than replaced, so a caller can add a limit without having to restate
        # the free plan's 1 GB storage ceiling (D11).
        **_with_limits(
            kw, {"platform.storage_gb": {"value": 1, "behaviour": "hard", "warn_at_pct": 80}}
        ),
    )


def hr_professional(**kw) -> Plan:
    """HR Professional: metered employees, payroll and statutory, no live tracking (§7.1)."""
    return build_plan(
        products={
            "hr": {
                "plan": "professional",
                "plan_label": "Professional",
                "meter": "hr.employees",
                "included": 20,
                "upgrade_to": "Workforce",
            }
        },
        features=[
            "hr.core",
            "hr.self_service",
            "hr.lifecycle",
            "payroll.core",
            "payroll.statutory",
            "hr.recruitment",
            "hr.performance",
            "hr.expenses",
            "custom.configure",
            "custom.build",
        ],
        **_with_limits(
            kw, {"platform.storage_gb": {"value": 25, "behaviour": "hard", "warn_at_pct": 80}}
        ),
    )


def hr_workforce(**kw) -> Plan:
    """HR Workforce: everything in Professional plus GPS, live tracking and the API (§7.1)."""
    plan = hr_professional(**kw)
    plan.payload["products"]["hr"]["plan"] = "workforce"
    plan.payload["products"]["hr"]["plan_label"] = "Workforce"
    plan.payload["features"] = sorted(
        set(plan.payload["features"])
        | {
            "hr.gps_checkin",
            "hr.live_tracking",
            "hr.shift_roster",
            "hr.biometric",
            "hr.overtime",
            "hr.client_site_posting",
            "platform.integrations",
        }
    )
    plan.payload["limits"]["hr.geo_points_per_day"] = {"value": 50000, "behaviour": "hard"}
    plan.payload["limits"]["hr.geo_raw_retention_days"] = {"value": 90, "behaviour": "unlimited"}
    plan.payload["limits"]["hr.geo_interval_balanced_ms"] = {
        "value": 30000,
        "behaviour": "unlimited",
    }
    return plan


def facility_company(**kw) -> Plan:
    """The All in One example of §10.2: HR Workforce, Helpdesk Standard, CRM Standard, assets."""
    plan = hr_workforce(**kw)
    plan.payload["products"].update(
        {
            "helpdesk": {
                "plan": "standard",
                "plan_label": "Standard",
                "meter": "helpdesk.agents",
                "free_units": 2,
            },
            "crm": {
                "plan": "standard",
                "plan_label": "Standard",
                "meter": "crm.users",
                "free_units": 2,
            },
            "asset": {
                "plan": "band-101-500",
                "plan_label": "101-500",
                "meter": "asset.count",
                "band_min": 101,
                "band_max": 500,
            },
        }
    )
    plan.payload["features"] = sorted(
        set(plan.payload["features"])
        | {
            "helpdesk.core",
            "helpdesk.assignment",
            "helpdesk.reports",
            "helpdesk.feedback_branding",
            "crm.core",
            "crm.erp_link",
            "crm.telephony",
            "crm.sales_extras",
            "asset.register",
            "asset.depreciation",
            "asset.client_site",
            "asset.maintenance",
        }
    )
    return plan
