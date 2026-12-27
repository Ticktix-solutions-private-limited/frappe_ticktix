"""Fixtures for the WP3 meter tests. Everything is rolled back after each test.

Past months are in 2024, so nothing on the test site falls inside them.
"""

from __future__ import annotations

import json

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now

from frappe_ticktix.plugins.entitlements import cache

A, B = "WP3 Alpha", "WP3 Beta"


def companies() -> None:
	for name, abbr in ((A, "WPA"), (B, "WPB")):
		if not frappe.db.exists("Company", name):
			frappe.get_doc(
				{"doctype": "Company", "company_name": name, "abbr": abbr, "default_currency": "INR", "country": "India"}
			).db_insert()
	if not frappe.db.exists("Gender", "Male"):
		frappe.get_doc({"doctype": "Gender", "gender": "Male"}).insert(ignore_permissions=True)


def employee(company=A, status="Active", joined="2024-01-01", relieved=None, user=None) -> str:
	doc = frappe.get_doc(
		{
			"doctype": "Employee",
			"first_name": "Meter",
			"company": company,
			"status": "Active",
			"gender": "Male",
			"date_of_birth": "1990-01-01",
			"date_of_joining": joined,
			"user_id": user,
		}
	)
	doc.insert(ignore_permissions=True)
	if status != "Active" or relieved:
		frappe.db.set_value("Employee", doc.name, {"status": status, "relieving_date": relieved})
	return doc.name


def version(employee_name: str, at: str, *changes) -> None:
	"""A Version row as Frappe writes one for a saved Employee change, dated ``at``."""
	doc = frappe.get_doc(
		{
			"doctype": "Version",
			"ref_doctype": "Employee",
			"docname": employee_name,
			"data": json.dumps({"added": [], "changed": [list(c) for c in changes], "removed": [], "row_changed": []}),
		}
	)
	doc.db_insert()
	frappe.db.sql("update tabVersion set creation = %s where name = %s", (at, doc.name))


def insert_row(doctype: str, **values) -> str:
	doc = frappe.get_doc({"doctype": doctype, **values})
	doc.name = values.get("name") or frappe.generate_hash(length=10)
	doc.db_insert()
	if "creation" in values:
		frappe.db.sql(f"update `tab{doctype}` set creation = %s where name = %s", (values["creation"], doc.name))
	return doc.name


def seat_event(key, user, action, at, source="Reconcile") -> None:
	frappe.get_doc(
		{"doctype": "Ticktix Seat Event", "meter_key": key, "subject": user, "action": action, "occurred_at": at, "source": source}
	).insert(ignore_permissions=True)


def user(email: str, roles=()) -> str:
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0, "roles": [{"role": r} for r in roles]}
		).insert(ignore_permissions=True)
	return email


class MeterTestCase(IntegrationTestCase):
	"""The meter jobs commit after each key (WP3 §8.1). Under test that would keep one test's
	rows for the next, so ``commit`` does nothing here and every test is rolled back."""

	def setUp(self):
		from unittest import mock

		self._no_commit = mock.patch.object(frappe.db, "commit", lambda *a, **k: None)
		self._no_commit.start()
		cache.clear()
		companies()

	def tearDown(self):
		self._no_commit.stop()
		frappe.db.rollback()
		cache.clear()
		frappe.set_user("Administrator")
