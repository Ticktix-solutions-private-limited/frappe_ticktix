"""WP6 lifecycle tests V-1 to V-22 (read-only, suspended, inbound channels, automations).

Some rows of the spec need a full app flow (a mail server, a whole payroll run, the
depreciation job). Those are tested at the point where our code decides: the channel the
write comes through, and the guard's answer. session8-wp6-check.md lists which.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import frappe
from werkzeug.exceptions import HTTPException
from frappe.utils import add_days, nowdate

from frappe_ticktix.plugins.entitlements import checks, messages
from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.plugins.lifecycle import actors, automations, guard, payroll, suspended
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf

CLIENT = "wp6.client@example.com"
PORTAL = "wp6.portal@example.com"
INVOICE = {"number": "ACC-SINV-2026-00042", "amount": 4000, "currency": "INR"}


def state_plan(state="active", **sub):
	subscription = {"readonly_end": sub.pop("readonly_end", None), **sub}
	if state in ("grace", "read_only", "suspended", "closed"):
		subscription.setdefault("invoice", INVOICE)
	return lf.plan(caps={}, state=state, subscription=subscription)


def staff(flag=True):
	return mock.patch("frappe_ticktix.plugins.entitlements.checks.is_staff", return_value=flag)


def request(path, method="GET"):
	return SimpleNamespace(path=path, method=method)


class LifecycleCase(lf.TestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		lf.user(CLIENT, roles=("System Manager",))
		if not frappe.db.exists("User", PORTAL):
			frappe.get_doc(
				{"doctype": "User", "email": PORTAL, "first_name": "Portal", "user_type": "Website User",
				 "send_welcome_email": 0}
			).insert(ignore_permissions=True)
		frappe.db.commit()

	def setUp(self):
		frappe.local.ticktix_client_user = {}
		frappe.local.ticktix_inbound = None

	def tearDown(self):
		frappe.local.ticktix_client_user = {}
		frappe.local.ticktix_inbound = None
		frappe.flags.in_web_form = False
		super().tearDown()

	def todo(self, text="wp6"):
		return frappe.get_doc({"doctype": "ToDo", "description": text}).insert()


class TestReadOnlyGuard(LifecycleCase):
	def test_v01_active_saves(self):
		with helpers.use_plan(state_plan("active")):
			frappe.set_user(CLIENT)
			self.assertTrue(self.todo().name)

	def test_v02_read_only_refuses_client_with_m7(self):
		with helpers.use_plan(state_plan("read_only")), mock.patch(
			"frappe_ticktix.plugins.entitlements.audit.record_refusal"
		) as record:
			frappe.set_user(CLIENT)
			with self.assertRaises(frappe.PermissionError) as ctx:
				# scenario 20's CRM Lead by hand: the guard is the same for every doctype, and a
				# ToDo needs no CRM role to reach it
				self.todo("by hand")
			self.assertIn(messages.render("M7"), str(ctx.exception))
			record.assert_called_once()

	def test_v03_web_form_lead_kept(self):
		with helpers.use_plan(state_plan("read_only")):
			frappe.set_user("Guest")
			frappe.flags.in_web_form = True
			with mock.patch.object(actors, "inbound_context", return_value="web_form"):
				lead = frappe.get_doc({"doctype": "CRM Lead", "first_name": "From the web"})
				guard.check_write(lead, "before_insert")  # does not raise

	def test_v03b_web_form_doctype_must_be_inbound(self):
		with helpers.use_plan(state_plan("read_only")):
			frappe.flags.in_web_form = True
			frappe.form_dict.web_form = "no-such-form"
			self.assertIsNone(actors.inbound_context())

	def test_v04_email_pull_job_is_inbound(self):
		with helpers.use_plan(state_plan("read_only")):
			actors.set_job_context(method=actors.EMAIL_PULL_JOB)
			frappe.set_user(CLIENT)  # whoever the job runs as
			guard.check_write(frappe.get_doc({"doctype": "HD Ticket", "subject": "Mail"}), "before_insert")
			actors.set_job_context(method="frappe.something.else")
			self.assertIsNone(actors.inbound_context())

	def test_v05_helpdesk_agent_refused(self):
		with helpers.use_plan(state_plan("read_only")):
			frappe.set_user(CLIENT)
			with self.assertRaises(frappe.PermissionError):
				guard.check_write(frappe.get_doc({"doctype": "HD Ticket", "subject": "x"}), "before_insert")

	def test_v06_website_user_ticket_kept(self):
		with helpers.use_plan(state_plan("read_only")):
			frappe.set_user(PORTAL)
			self.assertFalse(actors.is_client_user())
			guard.check_write(frappe.get_doc({"doctype": "HD Ticket", "subject": "portal"}), "before_insert")

	def test_v07_checkin_kept(self):
		with helpers.use_plan(state_plan("read_only")):
			frappe.set_user(CLIENT)
			doc = frappe.get_doc({"doctype": "Employee Checkin", "employee": "X", "log_type": "IN"})
			guard.check_write(doc, "before_insert")
			self.assertEqual(actors.inbound_context(), "checkin")
			# its side effects (Attendance) are written under the same context
			guard.check_write(frappe.get_doc({"doctype": "Attendance"}), "before_insert")

	def test_v08_scheduler_as_administrator_kept(self):
		with helpers.use_plan(state_plan("read_only")):
			frappe.set_user("Administrator")
			guard.check_write(frappe.get_doc({"doctype": "Attendance"}), "before_insert")

	def test_v09_payroll_inside_readonly_end(self):
		end = add_days(nowdate(), 10)
		with helpers.use_plan(state_plan("read_only", readonly_end=end)):
			frappe.set_user(CLIENT)
			entry = frappe.get_doc({"doctype": "Payroll Entry", "end_date": add_days(end, -5)})
			guard.check_write(entry, "before_submit")
			slip = frappe.get_doc({"doctype": "Salary Slip", "end_date": add_days(end, -5)})
			guard.check_write(slip, "before_submit")
			je = frappe.get_doc({"doctype": "Journal Entry", "accounts": [
				{"reference_type": "Payroll Entry", "reference_name": "PE-1"}]})
			with mock.patch.object(frappe.db, "get_value", return_value=add_days(end, -5)):
				self.assertTrue(payroll.allows(je))

	def test_v10_payroll_after_readonly_end_refused(self):
		end = add_days(nowdate(), 10)
		with helpers.use_plan(state_plan("read_only", readonly_end=end)):
			frappe.set_user(CLIENT)
			with self.assertRaises(frappe.PermissionError):
				guard.check_write(frappe.get_doc({"doctype": "Payroll Entry", "end_date": add_days(end, 20)}), "before_submit")
			je = frappe.get_doc({"doctype": "Journal Entry", "accounts": [{"reference_type": "Sales Invoice", "reference_name": "X"}]})
			self.assertFalse(payroll.allows(je))

	def test_v11_suspended_no_payroll(self):
		end = add_days(nowdate(), 10)
		with helpers.use_plan(state_plan("suspended", readonly_end=end, reason="unpaid")):
			frappe.set_user(CLIENT)
			with self.assertRaises(frappe.PermissionError):
				guard.check_write(frappe.get_doc({"doctype": "Payroll Entry", "end_date": nowdate()}), "before_submit")

	def test_v12_live_tracking_refused_for_everyone(self):
		with helpers.use_plan(state_plan("read_only")):
			for user, is_staff in ((CLIENT, False), ("Administrator", True)):
				frappe.set_user(user)
				frappe.local.request = request(actors.LIVE_UPLOAD_PATH, "POST")
				with staff(is_staff), self.assertRaises(frappe.PermissionError):
					actors.set_request_context()
				with staff(is_staff), self.assertRaises(frappe.PermissionError):
					guard.check_write(frappe.get_doc({"doctype": "Live GEO Tracking"}), "before_insert")

	def test_v12b_direct_write_methods_refused_for_client(self):
		with helpers.use_plan(state_plan("read_only")):
			frappe.set_user(CLIENT)
			frappe.local.request = request(actors.CLIENT_WRITE_PATHS[0], "POST")
			with self.assertRaises(frappe.PermissionError):
				actors.set_request_context()

	def test_v13_prepared_report_kept(self):
		with helpers.use_plan(state_plan("read_only")):
			frappe.set_user(CLIENT)
			guard.check_write(frappe.get_doc({"doctype": "Prepared Report"}), "before_insert")
			guard.check_write(frappe.get_doc({"doctype": "File", "attached_to_doctype": "Prepared Report"}), "before_insert")

	def test_v14_staff_edit_allowed(self):
		with helpers.use_plan(state_plan("read_only")), staff(True):
			frappe.set_user(CLIENT)
			frappe.local.ticktix_client_user = {}
			guard.check_write(frappe.get_doc({"doctype": "ToDo", "description": "staff"}), "validate")

	def test_v15_data_import_rows_refused(self):
		with helpers.use_plan(state_plan("read_only")):
			frappe.set_user(CLIENT)
			frappe.flags.in_import = True
			try:
				with self.assertRaises(frappe.PermissionError):
					guard.check_write(frappe.get_doc({"doctype": "Customer", "customer_name": "Imp"}), "before_insert")
			finally:
				frappe.flags.in_import = False


class TestAutomations(LifecycleCase):
	def notification(self, name, enabled=1):
		if frappe.db.exists("Notification", name):
			frappe.db.set_value("Notification", name, "enabled", enabled)
			return name
		doc = frappe.get_doc({
			"doctype": "Notification", "name": name, "subject": name, "document_type": "ToDo",
			"event": "New", "channel": "System Notification", "enabled": enabled, "message": "x",
			"recipients": [{"receiver_by_document_field": "owner"}],
		})
		doc.insert(ignore_permissions=True)
		return doc.name

	def test_v16_pause_switches_off_and_records(self):
		on, off = self.notification("WP6 on"), self.notification("WP6 off", enabled=0)
		automations.pause("read_only")
		self.assertEqual(frappe.db.get_value("Notification", on, "enabled"), 0)
		self.assertTrue(frappe.db.exists(automations.PAUSED, {"ref_name": on, "resumed_at": ("is", "not set")}))
		self.assertFalse(frappe.db.exists(automations.PAUSED, {"ref_name": off}))
		if frappe.db.exists("Scheduled Job Type", {"method": automations.DEPRECIATION}):
			self.assertEqual(frappe.db.get_value("Scheduled Job Type", {"method": automations.DEPRECIATION}, "stopped"), 1)
		# a second pause adds nothing
		before = frappe.db.count(automations.PAUSED)
		automations.pause("read_only")
		self.assertEqual(frappe.db.count(automations.PAUSED), before)

	def test_v17_re_enabling_refused_in_read_only(self):
		name = self.notification("WP6 reenable", enabled=0)
		with helpers.use_plan(state_plan("read_only")):
			frappe.set_user(CLIENT)
			doc = frappe.get_doc("Notification", name)
			doc.enabled = 1
			with self.assertRaises(frappe.PermissionError):
				doc.save()

	def test_v18_resume_restores_exactly(self):
		on = self.notification("WP6 resume")
		kept_off = self.notification("WP6 kept off", enabled=0)
		automations.pause("read_only")
		n = automations.resume()
		self.assertGreaterEqual(n, 1)
		self.assertEqual(frappe.db.get_value("Notification", on, "enabled"), 1)
		self.assertEqual(frappe.db.get_value("Notification", kept_off, "enabled"), 0)
		self.assertFalse(frappe.db.exists(automations.PAUSED, {"resumed_at": ("is", "not set")}))

	def test_v18b_apply_follows_state(self):
		on = self.notification("WP6 apply")
		with helpers.use_plan(state_plan("read_only")):
			automations.apply()
		self.assertEqual(frappe.db.get_value("Notification", on, "enabled"), 0)
		with helpers.use_plan(state_plan("active")):
			automations.apply()
		self.assertEqual(frappe.db.get_value("Notification", on, "enabled"), 1)


class TestSuspended(LifecycleCase):
	def test_v19_client_redirected_and_api_refused(self):
		with helpers.use_plan(state_plan("suspended", reason="unpaid")), mock.patch(
			"frappe.sessions.clear_sessions"
		) as clear:
			frappe.set_user(CLIENT)
			frappe.local.request = request("/app")
			with self.assertRaises(HTTPException):  # a real 302 (browser check)
				suspended.check_request()
			self.assertEqual(frappe.local.flags.redirect_location, suspended.PAGE)
			clear.assert_called_with(CLIENT, force=True)
			frappe.local.request = request("/api/resource/Customer")
			with self.assertRaises(frappe.PermissionError) as ctx:
				suspended.check_request()
			self.assertIn("invoice is unpaid", str(ctx.exception))

	def test_v19b_p1b_for_inactivity(self):
		with helpers.use_plan(state_plan("suspended", reason="inactive")):
			self.assertIn("90 days", suspended.paused_text())

	def test_v20_inbound_kept_when_suspended(self):
		with helpers.use_plan(state_plan("suspended", reason="unpaid")):
			actors.set_job_context(method=actors.EMAIL_PULL_JOB)
			guard.check_write(frappe.get_doc({"doctype": "Communication"}), "before_insert")
			actors.set_job_context()
			frappe.set_user("Guest")
			with mock.patch.object(actors, "inbound_context", return_value="web_form"):
				guard.check_write(frappe.get_doc({"doctype": "CRM Lead"}), "before_insert")

	def test_v21_staff_administrator_and_portal_sign_in(self):
		with helpers.use_plan(state_plan("suspended", reason="unpaid")):
			frappe.local.request = request("/app")
			frappe.set_user("Administrator")
			suspended.check_request()
			frappe.set_user(PORTAL)
			suspended.check_request()
			frappe.set_user(CLIENT)
			frappe.local.ticktix_client_user = {}
			with staff(True):
				suspended.check_request()

	def test_v22_whole_site_read_only(self):
		with helpers.use_plan(state_plan("read_only")):
			frappe.set_user(CLIENT)
			for doctype in ("ToDo", "HD Ticket", "Employee"):
				with self.assertRaises(frappe.PermissionError):
					guard.check_write(frappe.get_doc({"doctype": doctype}), "validate")


class TestPO17Answers(LifecycleCase):
	"""PO-17 answers (14 Dec 2026): webhooks are inbound, the payroll extras follow the payroll
	exception, Auto Repeat and Email Campaign are paused."""

	def test_telephony_and_whatsapp_webhooks_are_inbound(self):
		with helpers.use_plan(state_plan("read_only")):
			frappe.set_user("Guest")
			for path in actors.INBOUND_WEBHOOK_PATHS:
				frappe.local.request = request(path, "POST")
				actors.set_request_context()
				self.assertEqual(actors.inbound_context(), "webhook", path)
				guard.check_write(frappe.get_doc({"doctype": "CRM Call Log"}), "before_insert")
			frappe.local.request = request("/api/method/some.other.guest_method", "POST")
			actors.set_request_context()
			with self.assertRaises(frappe.PermissionError):
				guard.check_write(frappe.get_doc({"doctype": "CRM Call Log"}), "before_insert")

	def test_payroll_extras_inside_the_window_only(self):
		end = add_days(nowdate(), 10)
		with helpers.use_plan(state_plan("read_only", readonly_end=end)):
			frappe.set_user(CLIENT)
			for doctype, field in (("Additional Salary", "payroll_date"), ("Salary Withholding", "from_date"),
			                       ("Payroll Correction", "payroll_date")):
				with self.subTest(doctype=doctype):
					guard.check_write(frappe.get_doc({"doctype": doctype, field: add_days(end, -3)}), "before_insert")
					with self.assertRaises(frappe.PermissionError):
						guard.check_write(frappe.get_doc({"doctype": doctype, field: add_days(end, 5)}), "before_insert")
		with helpers.use_plan(state_plan("suspended", readonly_end=end, reason="unpaid")):
			frappe.set_user(CLIENT)
			frappe.local.ticktix_client_user = {}
			with self.assertRaises(frappe.PermissionError):
				guard.check_write(frappe.get_doc({"doctype": "Additional Salary", "payroll_date": nowdate()}), "before_insert")

	def test_auto_repeat_and_email_campaign_paused_and_resumed(self):
		jobs = [m for m in (automations.AUTO_REPEAT, automations.EMAIL_CAMPAIGN)
		        if frappe.db.exists("Scheduled Job Type", {"method": m})]
		self.assertTrue(jobs, "both jobs exist on a site with ERPNext")
		for m in jobs:
			frappe.db.set_value("Scheduled Job Type", {"method": m}, "stopped", 0)
		automations.pause("read_only")
		for m in jobs:
			self.assertEqual(frappe.db.get_value("Scheduled Job Type", {"method": m}, "stopped"), 1, m)
		automations.resume()
		for m in jobs:
			self.assertEqual(frappe.db.get_value("Scheduled Job Type", {"method": m}, "stopped"), 0, m)
