"""Fixtures for the WP5 limit tests (L-1 to L-42). Everything is rolled back after each test.

Caps are set relative to what the test site already has (``base``), so the tests do not
depend on how many employees, agents or CRM users the site was seeded with.
"""

from __future__ import annotations

import contextlib
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from frappe_ticktix.plugins.entitlements import cache, checks
from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.tests.plan_restrictions import meter_fixtures as mf

A, B = mf.A, mf.B
METER = {"hr": "hr.employees", "asset": "asset.count", "helpdesk": "helpdesk.agents", "crm": "crm.users"}
FEATURES = [
	"hr.core", "payroll.core", "asset.register", "helpdesk.core", "crm.core",
	"platform.data_export", "platform.storage",
]


def base(product: str, company: str | None = None) -> int:
	cache.clear()
	return int(checks.current_usage(METER[product], company=company))


def plan(caps: dict | None = None, features=None, limits=None, trials=None, pending=None, **kw):
	"""A plan with a hard cap per product (``{"hr": 12}``), or no cap when the value is None."""
	products = {}
	for product, cap in (caps or {}).items():
		row = {"plan": "test", "plan_label": "Test", "meter": METER[product]}
		if cap is not None:
			row["hard_cap"] = cap
		products[product] = row
	return helpers.build_plan(
		products=products,
		features=list(FEATURES if features is None else features),
		limits=limits or {},
		trials=trials,
		pending_changes=pending,
		**kw,
	)


@contextlib.contextmanager
def system():
	previous = frappe.flags.ticktix_limits_system
	frappe.flags.ticktix_limits_system = True
	try:
		yield
	finally:
		frappe.flags.ticktix_limits_system = previous


def employee(company=A, status="Active", user=None) -> str:
	with system():
		return mf.employee(company=company, status=status, user=user)


def user(email: str, roles=(), enabled=1) -> str:
	with system():
		if not frappe.db.exists("User", email):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": email.split("@")[0],
					"send_welcome_email": 0,
					"enabled": enabled,
					"roles": [{"role": r} for r in roles],
				}
			).insert(ignore_permissions=True)
	return email


def agent(email: str, active=1) -> str:
	user(email)
	with system():
		doc = frappe.get_doc({"doctype": "HD Agent", "user": email, "agent_name": email, "is_active": active})
		doc.insert(ignore_permissions=True)
	return doc.name


def crm_agent(email: str) -> str:
	return user(email, roles=("CRM Agent", "Sales User"))


def asset(name: str, company=A, frozen=0) -> str:
	"""A bare Asset row (inserted without its controller, which needs an item and a location)."""
	doc = frappe.get_doc(
		{"doctype": "Asset", "asset_name": name, "company": company, "status": "Draft", "ticktix_plan_frozen": frozen}
	)
	doc.name = name
	doc.db_insert()
	return name


def as_admin(flag=True):
	"""Patch "is this user the Company Admin" (M3) or not (M4)."""
	return mock.patch(
		"frappe_ticktix.plugins.entitlements.company_admin.is_company_admin", return_value=flag
	)


def refusals():
	return mock.patch("frappe_ticktix.plugins.entitlements.audit.record_refusal")


def no_commit():
	return mock.patch.object(frappe.db, "commit")


class TestCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		mf.companies()
		frappe.db.commit()

	def tearDown(self):
		frappe.db.rollback()
		frappe.flags.ticktix_limits_system = None
		frappe.flags.ticktix_hd_agent_inserting = None
		frappe.set_user("Administrator")
		cache.clear()
		frappe.cache.delete_value("ticktix:storage_used")
		for name in ("request", "job"):
			if hasattr(frappe.local, name):
				delattr(frappe.local, name)
