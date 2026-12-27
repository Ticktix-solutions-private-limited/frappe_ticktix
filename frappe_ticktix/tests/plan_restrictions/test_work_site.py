"""WP7 tests X-1 to X-15, X-19 to X-24 (Work Site, ticket fields, on duty, client-site
assets, WhatsApp). X-16 to X-18 are phase 2 (D64)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.utils import add_days, get_datetime, nowdate

from frappe_ticktix.plugins.entitlements import checks, registry
from frappe_ticktix.plugins.entitlements.guards import docs
from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.plugins.assets import client_site
from frappe_ticktix.plugins.whatsapp import guards as wa_guards, setup as wa_setup
from frappe_ticktix.plugins.work_site import on_duty, plan_change, setup, ticket
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf

HELPDESK = [*(f for f in lf.FEATURES if f != "asset.register"), "helpdesk.core"]
PRO_HR = [*HELPDESK, "helpdesk.staff_on_ticket", "hr.client_site_posting", "hr.shift_roster", "asset.client_site"]
NONE_OF_THREE = [f for f in lf.FEATURES if f not in ("helpdesk.core", "asset.register")]
HELPDESK_ONLY = [f for f in HELPDESK if f not in ("hr.core", "helpdesk.staff_on_ticket")]
CUST_A, CUST_B = "WP7 Customer A", "WP7 Customer B"


def plan(features):
	return lf.plan(caps={}, features=features)


def agent(flag=True):
	return mock.patch.object(ticket, "is_agent", return_value=flag)


def customer_of(*names):
	return mock.patch.object(ticket, "customers_of", return_value=tuple(names))


def ensure_customer(name):
	if not frappe.db.exists("Customer", name):
		frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_type": "Company"}).insert(
			ignore_permissions=True
		)
	if not frappe.db.exists("HD Customer", name):
		frappe.get_doc({"doctype": "HD Customer", "customer_name": name, "erpnext_customer": name}).insert(
			ignore_permissions=True
		)
	return name


def site(name, customer=CUST_A, active=1, **kw):
	with lf.system():
		doc = frappe.get_doc({"doctype": "Work Site", "site_name": name, "customer": customer, "active": active, **kw})
		doc.insert(ignore_permissions=True)
	return doc


def new_ticket(customer=CUST_A, **kw):
	doc = frappe.new_doc("HD Ticket")
	doc.update({"subject": "WP7", "customer": customer, **kw})
	return doc


class WorkSiteCase(lf.TestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_customer(CUST_A)
		ensure_customer(CUST_B)
		frappe.db.commit()


class TestWorkSite(WorkSiteCase):
	def test_x01_fills_helpdesk_customer_and_records(self):
		with helpers.use_plan(plan(PRO_HR + ["asset.register"])):
			ws = site("Tower X1", latitude=13.0, longitude=80.2, checkin_radius=150)
		self.assertEqual(ws.hd_customer, CUST_A)
		ws.reload()
		self.assertTrue(ws.shift_location)
		self.assertEqual(frappe.db.get_value("Shift Location", ws.shift_location, "checkin_radius"), 150)
		self.assertTrue(ws.location)
		self.assertEqual(frappe.db.get_value("Location", ws.location, "parent_location"), "Client sites")

	def test_x01b_no_records_without_the_keys(self):
		with helpers.use_plan(plan(HELPDESK)):
			ws = site("Tower X1b")
		ws.reload()
		self.assertFalse(ws.shift_location)
		self.assertFalse(ws.location)

	def test_x02_needs_a_customer(self):
		with helpers.use_plan(plan(HELPDESK)), self.assertRaises(frappe.ValidationError):
			frappe.get_doc({"doctype": "Work Site", "site_name": "Nowhere"}).insert(ignore_permissions=True)

	def test_x03_gate_any_of_three_keys(self):
		self.assertEqual(
			set(registry.keys_for_doctype("Work Site")),
			{"helpdesk.core", "hr.client_site_posting", "asset.client_site"},
		)
		doc = frappe.get_doc({"doctype": "Work Site", "site_name": "Gated", "customer": CUST_A})
		with helpers.use_plan(plan(NONE_OF_THREE)), self.assertRaises(checks.FeatureNotInPlan):
			docs._refuse_if_feature_off(doc)
		with helpers.use_plan(plan([*NONE_OF_THREE, "hr.client_site_posting"])):
			docs._refuse_if_feature_off(doc)


class TestTicketRules(WorkSiteCase):
	def test_x04_two_sites_portal_ticket_needs_a_site(self):
		with helpers.use_plan(plan(HELPDESK)):
			site("X4 one"), site("X4 two")
			with agent(False), customer_of(CUST_A), self.assertRaises(frappe.ValidationError) as ctx:
				ticket.validate_ticket(new_ticket(via_customer_portal=1))
		self.assertIn("work site", str(ctx.exception))

	def test_x05_one_site_no_need(self):
		with helpers.use_plan(plan(HELPDESK)):
			ensure_customer("WP7 Single")
			site("X5 only", customer="WP7 Single")
			with agent(False), customer_of("WP7 Single"):
				ticket.validate_ticket(new_ticket(customer="WP7 Single", via_customer_portal=1))

	def test_x06_email_ticket_saves_agent_must_set_site(self):
		with helpers.use_plan(plan(HELPDESK)):
			site("X6 one"), site("X6 two")
			with agent(False):
				ticket.validate_ticket(new_ticket(via_customer_portal=0))
			saved = new_ticket()
			with agent(True), mock.patch.object(saved, "is_new", return_value=False), mock.patch.object(
				saved, "has_value_changed", side_effect=lambda f: f == "status"
			), self.assertRaises(frappe.ValidationError):
				ticket.validate_ticket(saved)

	def test_x07_portal_options_only_own_sites(self):
		with helpers.use_plan(plan(HELPDESK)):
			own, other = site("X7 own"), site("X7 other", customer=CUST_B)
			frappe.set_user("Administrator")
			with agent(False), customer_of(CUST_A):
				values = {o["value"] for o in ticket.work_site_options()}
			self.assertIn(own.name, values)
			self.assertNotIn(other.name, values)
			with agent(False), customer_of(CUST_A), self.assertRaises(frappe.ValidationError):
				ticket.validate_ticket(new_ticket(work_site=other.name, via_customer_portal=1))

	def test_x21_asset_at_another_site_refused(self):
		with helpers.use_plan(plan([*PRO_HR, "asset.register"])):
			here, there = site("X21 here"), site("X21 there")
			here.reload(), there.reload()
			name = lf.asset("WP7-X21", company=lf.A)
			frappe.db.set_value("Asset", name, {"docstatus": 1, "status": "Submitted", "location": there.location})
			with agent(True), self.assertRaises(frappe.ValidationError):
				ticket.validate_ticket(new_ticket(work_site=here.name, asset=name))
			with agent(True):
				ticket.validate_ticket(new_ticket(work_site=there.name, asset=name))

	def test_x21b_asset_needs_asset_register(self):
		with helpers.use_plan(plan(HELPDESK)), agent(True), self.assertRaises(checks.FeatureNotInPlan):
			ticket.validate_ticket(new_ticket(asset="WP7-anything"))


class TestOnDuty(WorkSiteCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for name, start, end in (("WP7 Day", "09:00:00", "17:00:00"), ("WP7 Night", "22:00:00", "06:00:00")):
			if not frappe.db.exists("Shift Type", name):
				frappe.get_doc({"doctype": "Shift Type", "name": name, "start_time": start, "end_time": end}).insert(
					ignore_permissions=True
				)
		frappe.db.commit()

	def assign(self, employee, shift_type, location, start, end=None):
		doc = frappe.get_doc({"doctype": "Shift Assignment", "employee": employee, "shift_type": shift_type,
		                      "company": lf.A, "start_date": start, "end_date": end, "shift_location": location})
		with lf.system():
			doc.insert(ignore_permissions=True)
			doc.submit()
		return doc

	def checkin(self, employee, at):
		frappe.get_doc({"doctype": "Employee Checkin", "employee": employee, "log_type": "IN", "time": at,
		                "skip_auto_attendance": 1}).insert(ignore_permissions=True)

	def ticket_at(self, ws, at):
		return SimpleNamespace(name="T", opening_date=at.date(), opening_time=at.time(), creation=at,
		                       get=lambda f, d=None: {"work_site": ws.name, "about_employee": None}.get(f, d))

	def run_panel(self, ws, at):
		doc = self.ticket_at(ws, at)
		with mock.patch("frappe.has_permission", return_value=True), mock.patch.object(
			on_duty.frappe, "get_doc", return_value=doc
		), agent(True):
			return on_duty.get_on_duty("T")

	def test_x08_x12_x13_on_duty(self):
		with helpers.use_plan(plan(PRO_HR)):
			ws = site("Tower B X8")
			ws.reload()
			day = get_datetime(f"{add_days(nowdate(), -40)} 11:00:00")
			one, two, night = lf.employee(), lf.employee(), lf.employee()
			self.assign(one, "WP7 Day", ws.shift_location, add_days(nowdate(), -45), add_days(nowdate(), -35))
			self.assign(two, "WP7 Day", ws.shift_location, add_days(nowdate(), -45), add_days(nowdate(), -35))
			self.assign(night, "WP7 Night", ws.shift_location, add_days(nowdate(), -45), add_days(nowdate(), -35))
			frappe.db.set_value("Shift Assignment", {"employee": one}, "status", "Inactive")  # X-12
			self.checkin(one, day - timedelta(hours=2))
			rows = {r["employee"]: r for r in self.run_panel(ws, day)["rows"]}
			self.assertEqual(rows[one]["status"], "Checked in")
			self.assertEqual(rows[two]["status"], "Not checked in")
			self.assertNotIn(night, rows)
			late = get_datetime(f"{add_days(nowdate(), -40)} 02:00:00")  # X-13
			self.assertIn(night, {r["employee"] for r in self.run_panel(ws, late)["rows"]})

	def test_x09_customers_never_see_staff(self):
		meta = frappe.get_meta("HD Ticket")
		self.assertEqual(meta.get_field("about_employee").permlevel, 8)
		self.assertEqual(meta.get_field("ticktix_contact_mobile").permlevel, 8)
		with helpers.use_plan(plan(PRO_HR)), agent(False):
			with self.assertRaises(frappe.PermissionError):
				on_duty.employee_options()
			with self.assertRaises(frappe.PermissionError):
				on_duty.tag_employee("x", None)
			with mock.patch("frappe.has_permission", return_value=True), self.assertRaises(frappe.PermissionError):
				on_duty.get_on_duty("x")
		if frappe.db.exists("HD Ticket Template", setup.TEMPLATE):
			with helpers.use_plan(plan(PRO_HR)):
				setup.ensure_template_rows()
			rows = {r.fieldname: r.visible_to for r in frappe.get_doc("HD Ticket Template", setup.TEMPLATE).fields}
			self.assertEqual(rows.get("about_employee"), "Agents")

	def test_x10_x11_below_professional_or_without_hr(self):
		for features in ([*HELPDESK, "hr.core"], [*HELPDESK, "helpdesk.staff_on_ticket"]):
			feats = [f for f in features if not (f == "hr.core" and "helpdesk.staff_on_ticket" in features)]
			with helpers.use_plan(plan(feats)):
				self.assertFalse(on_duty.staff_panel_allowed())
				plan_change.apply()
				if frappe.db.exists("HD Form Script", setup.ON_DUTY):
					self.assertEqual(frappe.db.get_value("HD Form Script", setup.ON_DUTY, "enabled"), 0)
				with agent(True), mock.patch("frappe.has_permission", return_value=True), self.assertRaises(
					checks.FeatureNotInPlan
				):
					on_duty.get_on_duty("x")
				if frappe.db.exists("HD Ticket Template", setup.TEMPLATE):
					rows = {r.fieldname for r in frappe.get_doc("HD Ticket Template", setup.TEMPLATE).fields}
					self.assertIn("work_site", rows)
					self.assertNotIn("about_employee", rows)

	def test_plan_changes_switch_the_form_scripts_both_ways(self):
		if "helpdesk" not in frappe.get_installed_apps():
			self.skipTest("Helpdesk is not installed")
		from helpdesk.helpdesk.doctype.hd_form_script.hd_form_script import get_form_script

		steps = (
			(PRO_HR + ["hr.core", "asset.register"], 1, 1),
			(HELPDESK_ONLY, 0, 0),
			(PRO_HR + ["hr.core"], 1, 0),
			([*HELPDESK_ONLY, "asset.register"], 0, 1),
			(PRO_HR + ["hr.core", "asset.register"], 1, 1),
		)
		for features, panel, asset_filter in steps:
			with helpers.use_plan(plan(features)):
				plan_change.apply()
			self.assertEqual(frappe.db.get_value("HD Form Script", setup.ON_DUTY, "enabled"), panel)
			self.assertEqual(frappe.db.get_value("HD Form Script", setup.ASSET_FILTER, "enabled"), asset_filter)
			# what the ticket page really loads
			self.assertEqual(setup._script("on_duty.js") in (get_form_script("HD Ticket") or []), bool(panel))
			self.assertEqual(
				setup._script("work_site_asset_filter.js") in (get_form_script("HD Ticket", apply_on_new_page=True) or []),
				bool(asset_filter),
			)

	def test_the_asset_filter_never_locks_the_field(self):
		"""Helpdesk's applyFilters disables the field unless it gets a list with something in it."""
		script = setup._script("work_site_asset_filter.js")
		self.assertEqual(script.count("applyFilters(\"asset\","), 1)
		self.assertIn('applyFilters("asset", names.length ? names : [""])', script)

	def test_the_time_a_ticket_was_raised(self):
		created = get_datetime("2026-12-26 14:45:01")
		raised = frappe._dict(opening_date=created.date(), opening_time=None, creation=created)
		self.assertEqual(on_duty._ticket_time(raised), created)  # not midnight
		raised.opening_time = timedelta(0)  # a ticket split at midnight
		self.assertEqual(on_duty._ticket_time(raised), get_datetime("2026-12-26 00:00:00"))
		raised.opening_time = timedelta(hours=9, minutes=30)
		self.assertEqual(on_duty._ticket_time(raised), get_datetime("2026-12-26 09:30:00"))

	def test_everything_the_form_scripts_call_accepts_post(self):
		"""The ``call`` Helpdesk gives a form script always sends a POST."""
		import re

		base = "frappe_ticktix.plugins.work_site"
		script = setup._script("on_duty.js").replace("${base}", f"{base}.on_duty") + setup._script("work_site_asset_filter.js")
		methods = set(re.findall(rf"call\([`\"]({re.escape(base)}[\w.]+)", script))
		self.assertEqual(
			methods, {f"{base}.on_duty.get_on_duty", f"{base}.on_duty.tag_employee", f"{base}.ticket.assets_at_site"}
		)
		for method in methods:
			self.assertIn("POST", frappe.allowed_http_methods_for_whitelisted_func[frappe.get_attr(method)], method)

	def test_x14_downgrade_keeps_tag_refuses_change(self):
		doc = new_ticket(about_employee="EMP-OLD")
		with helpers.use_plan(plan(HELPDESK)), agent(True), mock.patch.object(doc, "is_new", return_value=False), \
			mock.patch.object(doc, "has_value_changed", side_effect=lambda f: f == "about_employee"), \
			self.assertRaises(checks.FeatureNotInPlan):
			ticket.validate_ticket(doc)
		with helpers.use_plan(plan(HELPDESK)), agent(True), mock.patch.object(doc, "is_new", return_value=False), \
			mock.patch.object(doc, "has_value_changed", return_value=False):
			ticket.validate_ticket(doc)  # unchanged tag: kept

	def test_x15_complaint_history_for_hr_only(self):
		with mock.patch("frappe.get_roles", return_value=["Agent"]), self.assertRaises(frappe.PermissionError):
			on_duty.complaint_history("EMP-1")
		with mock.patch("frappe.get_roles", return_value=["HR User"]), mock.patch("frappe.has_permission", return_value=True):
			self.assertIsInstance(on_duty.complaint_history("EMP-1"), list)


class TestClientSiteAssets(WorkSiteCase):
	def contract(self, end):
		doc = frappe.get_doc({"doctype": "Contract", "party_type": "Customer", "party_name": CUST_A,
		                      "contract_terms": "AMC", "start_date": nowdate(), "end_date": end})
		with lf.system():
			doc.insert(ignore_permissions=True)
			doc.submit()
		return doc

	def child_asset(self, ws):
		child = frappe.get_doc({"doctype": "Location", "location_name": f"Floor 3 {ws.name}", "parent_location": ws.location})
		child.insert(ignore_permissions=True)
		name = lf.asset(f"WP7-{ws.name}", company=lf.A)
		frappe.db.set_value("Asset", name, "location", child.name)
		return frappe.get_doc("Asset", name)

	def test_x19_site_contract_and_amc_date(self):
		with helpers.use_plan(plan([*PRO_HR, "asset.register"])):
			ws = site("X19 site")
			ws.reload()
			asset = self.child_asset(ws)
			client_site.set_work_site(asset)
			self.assertEqual(asset.ticktix_work_site, ws.name)
			c = self.contract(add_days(nowdate(), 365))
			asset.ticktix_amc_contract = c.name
			client_site.validate_asset(asset)
			self.assertEqual(str(asset.ticktix_amc_expiry_date), str(c.end_date))
			asset.db_set("ticktix_amc_contract", c.name)
			c.end_date = add_days(nowdate(), 400)
			client_site.contract_changed(c)
			self.assertEqual(str(frappe.db.get_value("Asset", asset.name, "ticktix_amc_expiry_date")), str(c.end_date))

	def test_x20_starter_refused_existing_link_kept(self):
		with helpers.use_plan(plan([*HELPDESK, "asset.register"])):
			ws = site("X20 site")
			ws.reload()
			asset = self.child_asset(ws)
			client_site.set_work_site(asset)
			asset.ticktix_amc_contract = "CON-ANY"
			with mock.patch.object(asset, "has_value_changed", return_value=True), self.assertRaises(checks.FeatureNotInPlan):
				client_site.validate_asset(asset)


class TestWhatsApp(WorkSiteCase):
	def msg(self, reference, type_="Outgoing"):
		return frappe._dict(type=type_, reference_doctype=reference)

	def test_x22_setup_does_nothing_without_the_app(self):
		self.assertFalse(wa_setup.installed())
		wa_setup.ensure_whatsapp_setup()  # returns at once
		wa_setup.set_notifications(True)
		self.assertFalse(frappe.db.get_default(wa_setup.DONE))

	def test_x23_ticket_update_off_job_not_sent_incoming_kept(self):
		with helpers.use_plan(plan(HELPDESK)):
			frappe.local.job = SimpleNamespace(method="x")
			try:
				with self.assertRaises(frappe.ValidationError) as ctx:
					wa_guards.before_insert(self.msg("HD Ticket"))
				self.assertNotIsInstance(ctx.exception, checks.FeatureNotInPlan)
			finally:
				del frappe.local.job
			wa_guards.before_insert(self.msg("HD Ticket", "Incoming"))

	def test_x24_crm_whatsapp_gate(self):
		with helpers.use_plan(plan(HELPDESK)):
			self.assertFalse(wa_guards.crm_whatsapp_installed())
			with self.assertRaises(checks.FeatureNotInPlan):
				wa_guards.before_insert(self.msg("CRM Deal"))
		# crm.whatsapp stays off while frappe_whatsapp is not installed (requires_app)
		with helpers.use_plan(plan([*HELPDESK, "crm.whatsapp"])), mock.patch.object(
			wa_guards.checks, "has_feature", return_value=True
		):
			wa_guards.before_insert(self.msg("CRM Deal"))
