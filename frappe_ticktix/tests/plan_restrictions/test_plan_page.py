"""WP6 Plan and Usage and staff approval tests V-29 to V-33."""

from __future__ import annotations

from unittest import mock

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime

from frappe_ticktix.frappe_ticktix.page.plan_and_usage import plan_and_usage as page
from frappe_ticktix.plugins.entitlements import messages, staff as staff_mod
from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.plugins.lifecycle import approval, banners
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf
from frappe_ticktix.tests.plan_restrictions.test_lifecycle import CLIENT, LifecycleCase, staff

STAFF = "wp6.staff@example.com"
ORDINARY = "wp6.ordinary@example.com"


def approval_plan():
	return lf.plan(caps={}, features=[*lf.FEATURES, "platform.staff_approval"])


class TestPlanPage(LifecycleCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		lf.user(STAFF)
		lf.user(ORDINARY, roles=("Employee",))
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		frappe.cache.delete_value(page.HISTORY_KEY)

	def request(self, minutes_ago=0):
		return frappe.get_doc({
			"doctype": "Ticktix Access Request", "staff_user": STAFF, "staff_name": "Sam Staff",
			"level": "Support", "reason": "a payroll question", "status": "Waiting",
			"requested_at": add_to_date(now_datetime(), minutes=-minutes_ago),
		}).insert(ignore_permissions=True)

	def test_v29_page_for_admins_only_history_cached(self):
		with helpers.use_plan(lf.plan(caps={})):
			frappe.set_user(ORDINARY)
			with lf.as_admin(False), self.assertRaises(frappe.PermissionError):
				page.get_page_data()
			with lf.as_admin(False), self.assertRaises(frappe.PermissionError):
				page.get_usage_history()
			frappe.set_user(CLIENT)
			with lf.as_admin(True), mock.patch(
				"frappe_ticktix.plugins.entitlements.client.post_signed", return_value={"months": []}
			) as post:
				self.assertIn("support_access", page.get_page_data())
				page.get_usage_history()
				page.get_usage_history()
				page.get_usage_history(refresh=1)  # only staff may force it
			post.assert_called_once()

	def test_v29b_history_unavailable(self):
		with helpers.use_plan(lf.plan(caps={})), lf.as_admin(True), mock.patch(
			"frappe_ticktix.plugins.entitlements.client.post_signed", side_effect=Exception("down")
		):
			frappe.set_user(CLIENT)
			self.assertEqual(page.get_usage_history()["message"], messages.text("history_unavailable"))

	def test_v30_support_access_listed_no_email(self):
		from frappe_ticktix.plugins.entitlements import access_log

		frappe.db.delete("Email Queue", {"creation": (">", add_to_date(now_datetime(), minutes=-1))})
		access_log.log(STAFF, "Sign in", row={"via": "Zitadel", "level": "Support"})
		access_log.log(STAFF, "Edit", ref_doctype="ToDo", ref_name="x")
		with helpers.use_plan(lf.plan(caps={})), lf.as_admin(True):
			frappe.set_user(CLIENT)
			actions = [r.action for r in page.get_support_access()]
		self.assertIn("Sign in", actions)
		self.assertIn("Edit", actions)
		self.assertFalse(frappe.db.exists("Email Queue", {"creation": (">", add_to_date(now_datetime(), minutes=-1))}))

	def test_v31_admin_sees_b10_and_approves(self):
		req = self.request()
		with helpers.use_plan(approval_plan()), lf.as_admin(True):
			frappe.set_user(CLIENT)
			b10 = [b for b in banners.compute(CLIENT) if b["code"] == "B10"]
			self.assertEqual(len(b10), 1)
			self.assertIn("Sam Staff", b10[0]["text"])
			# closing time with its date (D82): "closes at 00:45 on 16 December"
			closes = add_to_date(get_datetime(req.requested_at), minutes=approval.WAIT_MINUTES)
			self.assertIn(f"closes at {closes:%H:%M} on {closes.day} {closes:%B}.", b10[0]["text"])
			# the confirmation names who (browser check, 14 Dec 2026: a bare "Are you sure?")
			confirms = [a.get("confirm") for a in b10[0]["actions"]]
			self.assertTrue(all("Sam Staff" in (c or "") for c in confirms), confirms)
			self.assertEqual(approval.answer(req.name, 1)["status"], "Approved")
		self.assertTrue(frappe.db.exists("Ticktix Support Access Log", {"staff_user": STAFF, "action": "Access approved"}))
		frappe.set_user(STAFF)
		with mock.patch.object(staff_mod, "_session_value", return_value=req.name), mock.patch.object(
			staff_mod, "_set_session_value"
		):
			self.assertEqual(approval.poll_access_request(), {"status": "Approved", "redirect": "/app"})

	def test_b10_closing_text_after_midnight_names_the_day(self):
		self.assertEqual(approval.closes_text(get_datetime("2026-12-15 23:45:00")), "00:45 on 16 December")
		self.assertEqual(approval.closes_text(None), "")

	def test_v32_refused_and_expired(self):
		req = self.request()
		old = self.request(minutes_ago=61)
		with helpers.use_plan(approval_plan()), lf.as_admin(True):
			frappe.set_user(CLIENT)
			approval.answer(req.name, 0)
			with self.assertRaises(frappe.ValidationError):
				approval.answer(old.name, 1)
			self.assertEqual(
				[b for b in banners.compute(CLIENT) if b["code"] == "B10" and b["request"] == req.name], []
			)
		frappe.set_user(STAFF)
		with mock.patch.object(staff_mod, "_session_value", return_value=req.name), mock.patch.object(
			staff_mod, "_set_session_value"
		), mock.patch.object(staff_mod, "end_staff_session") as end:
			result = approval.poll_access_request()
		self.assertEqual(result["status"], "Refused")
		self.assertEqual(result["message"], messages.render("S2"))
		end.assert_called_once()

	def test_v33_staff_cannot_answer(self):
		req = self.request()
		with helpers.use_plan(approval_plan()), staff(True):
			frappe.set_user(STAFF)
			with self.assertRaises(frappe.PermissionError):
				approval.answer(req.name, 1)
