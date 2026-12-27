"""WP5 plan changes, freezing and the one-off downgrade actions: L-27 to L-42 (§7, §8, §11)."""

from __future__ import annotations

import json
from unittest import mock

import frappe
from frappe.utils import add_days, nowdate

from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.plugins.limits import caps, downgrade, freeze, handlers, jobs
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf
from frappe_ticktix.tests.plan_restrictions.limits_fixtures import A


def reconcile():
	with lf.no_commit():
		return handlers.reconcile()


def changes(kind):
	return frappe.get_all("Ticktix Plan Change", filters={"kind": kind}, fields=["product", "n", "details", "restored"])


class TestFreeze(lf.TestCase):
	def test_l27_agents_over_free_cap_earliest_stay(self):
		names = [lf.agent(f"l27-{i}@example.com") for i in range(4)]
		cap = lf.base("helpdesk") - 2
		with helpers.use_plan(lf.plan({"helpdesk": cap})):
			done = reconcile()
		self.assertEqual(done["frozen"]["helpdesk"], 2)
		self.assertEqual(lf.base("helpdesk"), cap)
		off = [n for n in names if not frappe.db.get_value("HD Agent", n, "is_active")]
		self.assertEqual(off, names[2:], "the latest-created are switched off")
		for n in off:
			self.assertEqual(frappe.db.get_value("HD Agent", n, "ticktix_plan_frozen"), 1)

	def test_l28_crm_agent_over_cap_loses_role_keeps_sales_user(self):
		users = [lf.crm_agent(f"l28-{i}@example.com") for i in range(3)]
		cap = lf.base("crm") - 1
		with helpers.use_plan(lf.plan({"crm": cap})):
			reconcile()
		last = users[-1]
		self.assertNotIn("CRM Agent", frappe.get_roles(last))
		self.assertIn("Sales User", frappe.get_roles(last))
		self.assertEqual(frappe.db.get_value("User", last, "ticktix_crm_frozen"), 1)
		for u in users[:-1]:
			self.assertIn("CRM Agent", frappe.get_roles(u))

	def test_l29_assets_frozen_and_read_only(self):
		names = [lf.asset(f"L29-{i:02d}") for i in range(4)]
		cap = lf.base("asset") - 2
		with helpers.use_plan(lf.plan({"asset": cap})):
			reconcile()
			frozen = [n for n in names if frappe.db.get_value("Asset", n, "ticktix_plan_frozen")]
			self.assertEqual(frozen, names[2:])
			with lf.refusals():
				for doc in (
					frappe.get_doc({"doctype": "Asset Movement", "assets": [{"asset": frozen[0]}]}),
					frappe.get_doc({"doctype": "Asset Repair", "asset": frozen[0]}),
				):
					with self.assertRaises(frappe.PermissionError):
						freeze.linked_asset_guard(doc)
				with self.assertRaises(frappe.PermissionError):
					freeze.asset_guard(frappe.get_doc("Asset", frozen[0]), "validate")
			# read and export stay open; cancelling adds no use
			from frappe_ticktix.plugins.entitlements.guards import docs

			doc = frappe.get_doc("Asset", frozen[0])
			self.assertTrue(docs.has_permission(doc, ptype="read"))
			self.assertFalse(docs.has_permission(doc, ptype="write"))
			self.assertTrue(docs.has_permission(doc, ptype="cancel"))

	def test_l30_admin_choice_made_before_is_kept(self):
		names = [lf.employee() for _ in range(4)]
		cap_a = lf.base("hr", A) - 2
		limits = {"hr.employees": [{"value": cap_a, "behaviour": "hard", "company": A}]}
		keep_mine = names[2:]  # the two newest
		with helpers.use_plan(lf.plan({"hr": None}, limits=limits)):
			for i, n in enumerate(keep_mine):
				frappe.get_doc({"doctype": "Ticktix Active Choice", "product": "hr", "company": A, "ref_doctype": "Employee", "ref_name": n, "idx_order": i}).insert(ignore_permissions=True)
			reconcile()
		for n in keep_mine:
			self.assertEqual(frappe.db.get_value("Employee", n, "status"), "Active")
		frozen = frappe.get_all("Employee", filters={"company": A, "ticktix_plan_frozen": 1}, pluck="name")
		self.assertEqual(len(frozen), 2)
		for n in frozen:
			self.assertEqual(frappe.db.get_value("Employee", n, ["status", "ticktix_frozen_from_status"]), ("Inactive", "Active"))

	def test_l30_rule3_desk_user_keeps_their_login(self):
		email = lf.user("l30@example.com", roles=("Agent",))
		name = lf.employee(user=email)
		freeze.freeze_record("hr", name)
		self.assertEqual(frappe.db.get_value("User", email, "enabled"), 1)

	def test_l31_admin_record_stays_even_when_newest(self):
		[lf.employee() for _ in range(2)]
		admin = lf.user("l31@example.com", roles=("System Manager",))
		mine = lf.employee(user=admin)
		cap_a = lf.base("hr", A) - 1
		limits = {"hr.employees": [{"value": cap_a, "behaviour": "hard", "company": A}]}
		with helpers.use_plan(lf.plan({"hr": None}, limits=limits)):
			reconcile()
		self.assertEqual(frappe.db.get_value("Employee", mine, "status"), "Active")

	def test_l32_swap_on_the_choose_page(self):
		names = [lf.asset(f"L32-{i:02d}") for i in range(3)]
		cap = lf.base("asset") - 1
		with helpers.use_plan(lf.plan({"asset": cap})):
			reconcile()
			self.assertEqual(frappe.db.get_value("Asset", names[2], "ticktix_plan_frozen"), 1)
			others = [n for n in freeze.counting("asset") if n not in names]
			keep = others + [names[0], names[2]]
			result = freeze.save_choice("asset", keep)
			self.assertEqual((result["frozen"], result["unfrozen"]), (1, 1))
			self.assertEqual(frappe.db.get_value("Asset", names[1], "ticktix_plan_frozen"), 1)
			self.assertEqual(frappe.db.get_value("Asset", names[2], "ticktix_plan_frozen"), 0)
			self.assertLessEqual(len(freeze.counting("asset")), cap)
			with lf.refusals(), self.assertRaises(caps.PlanRefusal):
				freeze.save_choice("asset", keep + [names[1]])
			choice = freeze.get_choice("asset")
			self.assertEqual(choice["cap"], cap)

	def test_l32_only_the_admin_may_choose(self):
		lf.user("l32@example.com", roles=("HR User",))
		frappe.set_user("l32@example.com")
		with self.assertRaises(frappe.PermissionError):
			freeze.get_choice("hr")

	def test_l33_upgrade_restores_only_what_we_froze(self):
		names = [lf.employee() for _ in range(3)]
		theirs = lf.employee(status="Inactive")
		suspended = names[2]
		frappe.db.set_value("Employee", suspended, "status", "Suspended")
		cap_a = lf.base("hr", A) - 2
		limits = {"hr.employees": [{"value": cap_a, "behaviour": "hard", "company": A}]}
		with helpers.use_plan(lf.plan({"hr": None}, limits=limits)):
			reconcile()
		self.assertEqual(frappe.db.get_value("Employee", suspended, "status"), "Inactive")
		with helpers.use_plan(lf.plan({"hr": None})):
			done = reconcile()
		self.assertEqual(done["unfrozen"]["hr"], 2)
		self.assertEqual(frappe.db.get_value("Employee", suspended, "status"), "Suspended")
		self.assertEqual(frappe.db.get_value("Employee", theirs, "status"), "Inactive")
		self.assertTrue(changes("unfrozen"))


class TestTrials(lf.TestCase):
	def trial(self, status, ends_on, **kw):
		return [{"product": "hr", "plan": "professional", "previous_plan": "free", "status": status, "ends_on": ends_on, **kw}]

	def test_l34_trial_end_freezes_after_last_payroll(self):
		names = [lf.employee() for _ in range(4)]
		ends_on = add_days(nowdate(), -1)
		for n in names[2:]:
			frappe.get_doc({"doctype": "Salary Structure Assignment", "employee": n, "from_date": "2024-01-01", "docstatus": 1, "company": A, "salary_structure": "x", "base": 1}).db_insert()
		cap_a = lf.base("hr", A) - 2
		limits = {"hr.employees": [{"value": cap_a, "behaviour": "hard", "company": A}]}
		plan = lf.plan({"hr": None}, limits=limits, trials=self.trial("ended", ends_on), payroll_finish_until=add_days(nowdate(), 6))
		with helpers.use_plan(plan):
			reconcile()
			held = [n for n in names[2:] if frappe.db.get_value("Employee", n, "status") == "Active"]
			self.assertEqual(held, names[2:], "unpaid for the trial month: held back")
			row = changes("trial_ended")[0]
			self.assertEqual(json.loads(row.details)["date"], str(ends_on))
			# their slips are submitted: the deferred job freezes them
			for n in names[2:]:
				frappe.get_doc({"doctype": "Salary Slip", "employee": n, "start_date": add_days(ends_on, -20), "end_date": ends_on, "docstatus": 1, "company": A}).db_insert()
			with lf.no_commit():
				jobs.deferred_hr_freeze()
		for n in names[2:]:
			self.assertEqual(frappe.db.get_value("Employee", n, "status"), "Inactive")
		self.assertEqual(len(changes("trial_ended")), 1)

	def test_l35_conversion_freezes_nothing(self):
		[lf.employee() for _ in range(2)]
		plan = lf.plan({"hr": None}, trials=self.trial("converted", nowdate()))
		with helpers.use_plan(plan):
			done = reconcile()
		self.assertEqual(done["frozen"], {})
		self.assertEqual(len(changes("trial_converted")), 1)

	def test_l36_helpdesk_trial_end_switches_agents_off_keeps_tickets(self):
		[lf.agent(f"l36-{i}@example.com") for i in range(5)]
		tickets = frappe.db.count("HD Ticket")
		cap = lf.base("helpdesk") - 3
		trials = [{"product": "helpdesk", "plan": "professional", "previous_plan": "starter", "status": "ended", "ends_on": nowdate()}]
		with helpers.use_plan(lf.plan({"helpdesk": cap}, trials=trials)):
			done = reconcile()
		self.assertEqual(done["frozen"]["helpdesk"], 3)
		self.assertEqual(frappe.db.count("HD Ticket"), tickets)
		self.assertEqual(json.loads(changes("trial_ended")[0].details)["n"], 3)

	def test_choosing_too_many_names_the_plan_ahead(self):
		"""A trial of a paid plan falls back to Free: the cap in the message is the free plan's."""
		for previous, free in (("free", True), ("starter", False)):
			trials = [{"product": "hr", "plan": "professional", "previous_plan": previous, "status": "active",
			           "ends_on": add_days(nowdate(), 3), "hard_cap": 1}]
			plan = lf.plan({"hr": None}, trials=trials)
			plan.payload["products"]["hr"].update(plan="professional", is_free=False)
			with self.subTest(previous=previous), helpers.use_plan(plan), lf.refusals(), lf.as_admin(True):
				with self.assertRaises(caps.PlanRefusal) as refused:
					freeze.save_choice("hr", ["A", "B"])
				self.assertEqual("Your free" in str(refused.exception), free)

	def test_b7_cap_ahead_from_the_trial_row(self):
		trials = [{"product": "hr", "plan": "professional", "previous_plan": "free", "status": "active", "ends_on": add_days(nowdate(), 3), "hard_cap": 10}]
		with helpers.use_plan(lf.plan({"hr": None}, trials=trials)):
			self.assertEqual(freeze._cap_ahead("hr"), (10, str(add_days(nowdate(), 3))))
		with helpers.use_plan(lf.plan({"hr": None})):
			self.assertEqual(freeze._cap_ahead("hr"), (None, None))


class TestDowngradeActions(lf.TestCase):
	def test_l37_repair_window(self):
		for name in ("L37-R1", "L37-R2"):
			doc = frappe.get_doc({"doctype": "Asset Repair", "asset": "L37", "repair_status": "Pending", "docstatus": 0, "company": A})
			doc.name = name
			doc.db_insert()
		with helpers.use_plan(lf.plan({"asset": None}, features=["asset.register"])):
			downgrade.apply_feature_states()
			r1 = frappe.get_doc("Asset Repair", "L37-R1")
			for ptype in ("write", "submit", "cancel"):
				self.assertTrue(downgrade.repair_window_allows(r1, ptype))
			self.assertFalse(downgrade.repair_window_allows(r1, "create"))
			self.assertFalse(downgrade.repair_window_allows(frappe.get_doc({"doctype": "Asset Repair"}), "write"))
			with mock.patch("frappe_ticktix.plugins.limits.downgrade.nowdate", return_value=add_days(nowdate(), 31)):
				self.assertFalse(downgrade.repair_window_allows(r1, "write"))
				self.assertEqual(downgrade.close_repair_windows(), 1)

	def test_l38_helpdesk_down_to_starter_and_back(self):
		frappe.db.set_single_value("HD Settings", "restrict_tickets_by_agent_group", 1)
		# A Custom Field insert runs DDL, which commits: removed again at the end
		existing = frappe.db.get_value("Custom Field", {"dt": "HD Ticket", "fieldname": "l38_client_field"})
		field = frappe.get_doc("Custom Field", existing) if existing else frappe.get_doc(
			{"doctype": "Custom Field", "dt": "HD Ticket", "fieldname": "l38_client_field", "label": "L38", "fieldtype": "Data"}
		).insert(ignore_permissions=True)
		frappe.db.set_value("Custom Field", field.name, "read_only", 0)
		self.addCleanup(lambda: (frappe.delete_doc("Custom Field", field.name, force=True, ignore_permissions=True), frappe.db.commit()))
		teams = frappe.db.count("HD Team")
		without = lf.plan({"helpdesk": None}, features=["helpdesk.core"])
		with helpers.use_plan(without):
			downgrade.capture()
			downgrade.apply_feature_states()
		self.assertEqual(frappe.db.get_single_value("HD Settings", "restrict_tickets_by_agent_group"), 0)
		self.assertEqual(frappe.db.get_value("Custom Field", field.name, "read_only"), 1)
		self.assertEqual(frappe.db.count("HD Team"), teams)
		with helpers.use_plan(lf.plan({"helpdesk": None}, features=["helpdesk.core", "helpdesk.teams", "helpdesk.custom_fields"])):
			downgrade.apply_feature_states()
		self.assertEqual(frappe.db.get_single_value("HD Settings", "restrict_tickets_by_agent_group"), 1)
		self.assertEqual(frappe.db.get_value("Custom Field", field.name, "read_only"), 0)

	def test_l38_d53_new_ticket_goes_to_the_default_team(self):
		default = downgrade.default_team_name()
		other = frappe.get_all("HD Team", filters={"name": ("!=", default), "disabled": 0}, pluck="name", limit=1)
		if not (default and other):
			self.skipTest("needs two Helpdesk teams")
		ticket = frappe._dict(agent_group=other[0])
		with helpers.use_plan(lf.plan({"helpdesk": None}, features=["helpdesk.core"])):
			downgrade.default_team(ticket)
		self.assertEqual(ticket.agent_group, default)

	def test_l39_crm_down_to_starter_switches_hierarchy_off(self):
		frappe.db.set_single_value("FCRM Settings", "enable_sales_hierarchy", 1)
		with helpers.use_plan(lf.plan({"crm": None}, features=["crm.core"])):
			downgrade.capture()
		self.assertEqual(frappe.db.get_single_value("FCRM Settings", "enable_sales_hierarchy"), 0)
		with helpers.use_plan(lf.plan({"crm": None}, features=["crm.core", "crm.sales_hierarchy", "crm.territories"])):
			downgrade.apply_feature_states()
		self.assertEqual(frappe.db.get_single_value("FCRM Settings", "enable_sales_hierarchy"), 1)

	def test_l40_no_new_maintenance_log_without_the_feature(self):
		with helpers.use_plan(lf.plan({"asset": None}, features=["asset.register"])), lf.refusals():
			with self.assertRaises(frappe.PermissionError):
				downgrade.maintenance_log_guard(frappe._dict(doctype="Asset Maintenance Log"))
		with helpers.use_plan(lf.plan({"asset": None}, features=["asset.register", "asset.maintenance"])):
			downgrade.maintenance_log_guard(frappe._dict(doctype="Asset Maintenance Log"))

	def test_l41_reconcile_twice_changes_nothing_the_second_time(self):
		[lf.asset(f"L41-{i}") for i in range(3)]
		cap = lf.base("asset") - 1
		with helpers.use_plan(lf.plan({"asset": cap})):
			first = reconcile()
			rows = frappe.db.count("Ticktix Plan Change")
			second = reconcile()
		self.assertTrue(first["frozen"])
		self.assertEqual(second, {"frozen": {}, "unfrozen": {}})
		self.assertEqual(frappe.db.count("Ticktix Plan Change"), rows)

	def test_l42_paid_downgrade_freezes_nothing(self):
		[lf.employee() for _ in range(3)]
		with helpers.use_plan(lf.plan({"hr": None, "asset": None, "helpdesk": None, "crm": None})):
			done = reconcile()
		self.assertEqual(done["frozen"], {})
		for product in caps.PRODUCTS:
			with helpers.use_plan(lf.plan({product: None})):
				self.assertEqual(freeze.freeze_over_cap(product), 0)
