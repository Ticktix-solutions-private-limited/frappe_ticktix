"""The WP8 test harness (wp8 §2.1): plans from BRD §7 tiers, state and trial helpers, people.

``PLAN_FEATURES`` and ``SIZES`` are a copy of our ERP's ``ticktix_control.seed`` (BRD §7). The
client site cannot import our ERP's app, so ``test_harness`` compares the two whenever both
apps are on the bench, and checks every key against the registry.
"""

from __future__ import annotations

import contextlib
from typing import Any

import frappe

from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf

FREE_EXTRAS = ["custom.configure"]
PAID_EXTRAS = ["custom.build", "platform.integrations"]

PLAN_FEATURES: dict[str, list[tuple[str, list[str]]]] = {
	"hr": [
		("free", ["hr.core"]),
		("starter", ["hr.self_service"]),
		("professional", ["hr.lifecycle", "payroll.core", "payroll.statutory", "hr.recruitment",
		                  "hr.performance", "hr.expenses"]),
		("workforce", ["hr.gps_checkin", "hr.live_tracking", "hr.shift_roster", "hr.biometric",
		               "hr.overtime", "hr.client_site_posting"]),
	],
	"asset": [
		("free", ["asset.register"]),
		("starter", ["asset.depreciation"]),
		("professional", ["asset.client_site", "asset.maintenance", "asset.verification"]),
		("operations", ["asset.repair", "asset.capitalisation_disposal"]),
	],
	"helpdesk": [
		("free", ["helpdesk.core"]),
		("starter", ["helpdesk.assignment", "helpdesk.reports", "helpdesk.feedback_branding", "helpdesk.erp_link"]),
		("professional", ["helpdesk.staff_on_ticket", "helpdesk.teams", "helpdesk.custom_fields",
		                  "helpdesk.telephony", "helpdesk.whatsapp_updates"]),
	],
	"crm": [
		("free", ["crm.core"]),
		("starter", ["crm.erp_link", "crm.sales_extras", "crm.assignment"]),
		("professional", ["crm.telephony", "crm.whatsapp", "crm.territories", "crm.sales_hierarchy",
		                  "crm.custom_pipeline"]),
	],
}

SIZES = {
	("hr", "free"): {"hard_cap": 10}, ("hr", "starter"): {"included_units": 20},
	("hr", "professional"): {"included_units": 20}, ("hr", "workforce"): {"included_units": 20},
	("asset", "free"): {"hard_cap": 25}, ("asset", "starter"): {"included_units": 100},
	("asset", "professional"): {"included_units": 250}, ("asset", "operations"): {"included_units": 500},
	("helpdesk", "free"): {"hard_cap": 2}, ("helpdesk", "starter"): {"included_units": 3},
	("helpdesk", "professional"): {"included_units": 5},
	("crm", "free"): {"hard_cap": 2}, ("crm", "starter"): {"included_units": 3},
	("crm", "professional"): {"included_units": 5},
}
METERS = {"hr": "hr.employees", "asset": "asset.count", "helpdesk": "helpdesk.agents", "crm": "crm.users"}
ALWAYS = ["platform.data_export", "platform.storage"]


def tier_features(product: str, tier: str) -> list[str]:
	keys: list[str] = []
	for code, adds in PLAN_FEATURES[product]:
		keys.extend(adds)
		if code == tier:
			break
	else:
		raise KeyError(f"{product} has no tier {tier}")
	return keys + (FREE_EXTRAS if tier == "free" else PAID_EXTRAS + FREE_EXTRAS)


def plan(state: str = "active", subscription: dict | None = None, trials=None, limits=None,
         payroll_finish_until=None, pending=None, caps: dict | None = None, **products: str):
	"""``plan(hr="starter", helpdesk="professional")``: a full, validated plan (wp8 §2.1).

	Product rows carry what the site receives (``included``, ``hard_cap``), as our ERP's
	``contract`` builds them. ``caps={"hr": n}`` replaces a free hard cap, so a test can set
	it relative to what the test site already holds.
	"""
	features: set[str] = set(ALWAYS)
	rows = {}
	for product, tier in products.items():
		features.update(tier_features(product, tier))
		size = SIZES[(product, tier)]
		rows[product] = {"plan": tier, "plan_label": tier.title(), "meter": METERS[product],
		                 "hard_cap": (caps or {}).get(product, size.get("hard_cap"))}
		if size.get("included_units"):
			rows[product]["included"] = size["included_units"]
	sub = dict(subscription or {})
	if state in ("grace", "read_only", "suspended", "closed"):
		sub.setdefault("invoice", {"number": "ACC-SINV-2026-00001", "amount": 1000, "currency": "INR"})
	if state in ("suspended", "closed"):
		sub.setdefault("reason", "unpaid")
	return helpers.build_plan(products=rows, features=sorted(features), limits=limits or {}, state=state,
	                          subscription=sub, trials=trials, payroll_finish_until=payroll_finish_until,
	                          pending_changes=pending)


def trial(product: str, tier: str, ends_on: str, previous_plan: str, status: str = "active", **kw) -> dict:
	return {"product": product, "plan": tier, "previous_plan": previous_plan, "ends_on": ends_on,
	        "status": status, **kw}


def limit(value, behaviour: str = "hard", company: str | None = None) -> dict:
	row: dict[str, Any] = {"value": value, "behaviour": behaviour}
	if company:
		row["company"] = company
	return row


@contextlib.contextmanager
def set_plan(p):
	"""The only way scenario tests change the plan: no network (wp8 §2.1)."""
	with helpers.use_plan(p):
		yield p


# People and records, from the package fixtures
make_employee = lf.employee
make_user = lf.user
make_agent = lf.agent
make_crm_user = lf.crm_agent
make_asset = lf.asset
as_company_admin = lf.as_admin


def make_employees(n: int, company: str = lf.A, status: str = "Active") -> list[str]:
	return [lf.employee(company=company, status=status) for _ in range(n)]


def make_agents(n: int) -> list[str]:
	return [lf.agent(f"wp8.agent{i}.{frappe.generate_hash(length=6)}@example.com") for i in range(n)]
