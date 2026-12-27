"""WP8 §5: the upgrade check (BRL-14).

Every installed doctype of a gated app is placed against a key or allow-listed with a reason
(``registry.UNGATED_*``), every endpoint of ours is placed, and nothing the registry names has
gone. The check fails on anything new, so an upstream upgrade cannot add an ungated feature
silently. CI runs it on every push; Press should run it on every upgrade of the site template.
"""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.entitlements import upgrade_check
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf


class TestUpgradeCheck(lf.TestCase):
	"""BRL-14: nothing an upgrade brings in may arrive ungated without us noticing."""

	def test_passes_on_this_bench(self):
		found = upgrade_check.find()
		self.assertEqual(found["doctypes"], [], "doctypes no key covers")
		self.assertEqual(found["methods"], [], "our endpoints no key covers")
		self.assertEqual(found["broken"], [], "registry entries pointing at nothing")

	def test_fails_on_a_new_ungated_doctype(self):
		"""As if an HRMS upgrade added a doctype: a bare row, rolled back after the test."""
		frappe.db.sql(
			"""insert into `tabDocType` (name, module, custom, istable, issingle, creation, modified, owner, modified_by)
			values ('WP8 Dummy Doctype', 'HR', 0, 0, 0, now(), now(), 'Administrator', 'Administrator')"""
		)
		names = [row["doctype"] for row in upgrade_check.find()["doctypes"]]
		self.assertIn("WP8 Dummy Doctype", names)
