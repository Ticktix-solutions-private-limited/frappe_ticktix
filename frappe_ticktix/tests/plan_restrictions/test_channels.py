"""WP8 §4 (BR-16): each probe key through each channel, off refused and on allowed.

``entitlements/tests/test_channels.py`` proves every channel reaches a gate. This file runs
the probe keys of WP8 §4 through those gates as the client's System Manager (refused like
anyone) and as Ticktix staff (pass, with the bypass logged: BR-12.1).
"""

from __future__ import annotations

from unittest import mock

import frappe

from frappe_ticktix.plugins.entitlements import checks
from frappe_ticktix.plugins.entitlements.guards import docs, request as request_guard
from frappe_ticktix.plugins.lifecycle import actors, guard as lifecycle_guard
from frappe_ticktix.plugins.work_site import on_duty
from frappe_ticktix.tests.plan_restrictions import fixtures as fx
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf

#: probe key -> (doctype it gates, plan without it, plan with it)
PROBES = {
	"payroll.core": ("Salary Slip", fx.plan(hr="starter"), fx.plan(hr="professional")),
	"crm.territories": ("CRM Territory", fx.plan(crm="starter"), fx.plan(crm="professional")),
}


def refused(call) -> bool:
	try:
		call()
	except (checks.FeatureNotInPlan, frappe.PermissionError, frappe.DoesNotExistError):
		return True
	return False


def via_request(path: str, **form) -> None:
	previous = frappe.local.form_dict
	frappe.local.form_dict = frappe._dict(form)
	try:
		request_guard._check(path)
	finally:
		frappe.local.form_dict = previous


class TestChannelMatrix(lf.TestCase):
	def each(self, channel):
		for key, (doctype, off, on) in PROBES.items():
			with self.subTest(key=key, plan="off"), fx.set_plan(off):
				self.assertTrue(refused(lambda: channel(doctype)), f"{key} off must be refused")
			with self.subTest(key=key, plan="on"), fx.set_plan(on):
				self.assertFalse(refused(lambda: channel(doctype)), f"{key} on must work")

	def test_desk_write(self):
		self.each(lambda dt: docs._refuse_if_feature_off(frappe.new_doc(dt)))

	def test_desk_list(self):
		for key, (doctype, off, on) in PROBES.items():
			with fx.set_plan(off):
				self.assertEqual(docs.permission_query_conditions(doctype=doctype), "1=0", key)
			with fx.set_plan(on):
				self.assertEqual(docs.permission_query_conditions(doctype=doctype), "", key)

	def test_rest(self):
		self.each(lambda dt: via_request(f"/api/resource/{dt}"))
		self.each(lambda dt: via_request("/api/method/frappe.client.insert", doctype=dt))

	def test_reports_and_search(self):
		self.each(lambda dt: via_request("/api/method/frappe.desk.search.search_link", doctype=dt))
		self.each(lambda dt: via_request("/api/method/frappe.desk.reportview.get", doctype=dt))

	def test_imports(self):
		frappe.flags.in_import = True
		try:
			self.each(lambda dt: docs._refuse_if_feature_off(frappe.new_doc(dt)))
		finally:
			frappe.flags.in_import = False

	def test_scheduled_job_as_administrator(self):
		"""A job runs as Administrator, who is gated like a client (PO-4)."""
		frappe.set_user("Administrator")
		self.each(lambda dt: docs._refuse_if_feature_off(frappe.new_doc(dt)))

	def test_helpdesk_agent_ui(self):
		with fx.set_plan(fx.plan(helpdesk="starter", hr="workforce")), mock.patch(
			"frappe_ticktix.plugins.work_site.ticket.is_agent", return_value=True
		), mock.patch("frappe.has_permission", return_value=True):
			self.assertTrue(refused(lambda: on_duty.get_on_duty("x")))
		with fx.set_plan(fx.plan(helpdesk="professional", hr="workforce")):
			self.assertTrue(on_duty.staff_panel_allowed())

	def test_email_and_web_form_in_read_only(self):
		"""D28: the inbound channels keep working while the client's users are stopped."""
		with fx.set_plan(fx.plan(helpdesk="free", state="read_only")):
			actors.set_job_context(method=actors.EMAIL_PULL_JOB)
			try:
				lifecycle_guard.check_write(frappe.new_doc("HD Ticket"), "before_insert")
			finally:
				actors.set_job_context()

	def test_as_ticktix_staff(self):
		"""Staff pass every probe, and the bypass is logged (BR-12.1)."""
		with mock.patch.object(checks, "is_staff", return_value=True), mock.patch(
			"frappe_ticktix.plugins.entitlements.audit.record_bypass"
		) as bypass:
			for key, (doctype, off, _on) in PROBES.items():
				with fx.set_plan(off):
					self.assertFalse(refused(lambda: docs.before_insert(frappe.new_doc(doctype))), key)
			self.assertTrue(bypass.called)
