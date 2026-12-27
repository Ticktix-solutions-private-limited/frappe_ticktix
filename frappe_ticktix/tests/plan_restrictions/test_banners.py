"""WP6 banner tests V-23 to V-28."""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.utils import add_days, nowdate

from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.plugins.lifecycle import banners, spa_inject
from frappe_ticktix.tests.plan_restrictions import limits_fixtures as lf
from frappe_ticktix.tests.plan_restrictions.test_lifecycle import (
	CLIENT, PORTAL, LifecycleCase, staff, state_plan,
)

ORDINARY = "wp6.ordinary@example.com"


def codes(user):
	frappe.set_user(user)
	frappe.local.ticktix_client_user = {}
	return [b["code"] for b in banners.compute(user)]


def trial(days, status="active", **kw):
	return {"product": "hr", "plan": "Workforce", "previous_plan": "Free",
	        "ends_on": add_days(nowdate(), days), "status": status, "notice_due": True, **kw}


class TestBanners(LifecycleCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		lf.user(ORDINARY, roles=("Employee",))
		frappe.db.commit()

	def test_v23_grace_admin_only(self):
		plan = state_plan("grace", due_date=nowdate(), grace_end=add_days(nowdate(), 15))
		with helpers.use_plan(plan):
			self.assertIn("B4", codes(CLIENT))
			self.assertEqual(codes(ORDINARY), [])

	def test_v24_read_only_b5_and_b5a(self):
		end = add_days(nowdate(), 20)
		with helpers.use_plan(state_plan("read_only", readonly_end=end)):
			frappe.set_user(ORDINARY)
			shown = banners.compute(ORDINARY)
			self.assertEqual([b["code"] for b in shown], ["B5"])
			self.assertIn(frappe.utils.formatdate(end, "d MMMM yyyy"), shown[0]["text"])
			self.assertEqual(codes(CLIENT)[:2], ["B5a", "B5"])

	def test_v25_b6_dismissed_then_shown_at_one_day(self):
		plan = lf.plan(caps={}, trials=[trial(7)])
		with helpers.use_plan(plan):
			frappe.set_user(CLIENT)
			b6 = next(b for b in banners.compute(CLIENT) if b["code"] == "B6")
			self.assertTrue(b6["dismissible"])
			banners.dismiss("B6", b6["fingerprint"])
			self.assertNotIn("B6", codes(CLIENT))
		with helpers.use_plan(lf.plan(caps={}, trials=[trial(1)])):
			self.assertIn("B6", codes(CLIENT))

	def test_v26_b9_dismissible_wrong_fingerprint_refused(self):
		plan = lf.plan(caps={}, trials=[trial(-1, status="ended", frozen_count=0)],
		               payroll_finish_until="2026-12-22")
		with helpers.use_plan(plan):
			frappe.set_user(CLIENT)
			b9 = next(b for b in banners.compute(CLIENT) if b["code"] == "B9")
			self.assertIn("22 December 2026", b9["text"])
			with self.assertRaises(frappe.PermissionError):
				banners.dismiss("B9", "not-the-fingerprint")
			with self.assertRaises(frappe.PermissionError):
				banners.dismiss("B5", b9["fingerprint"])  # not dismissible
			banners.dismiss("B9", b9["fingerprint"])
			self.assertNotIn("B9", codes(CLIENT))

	def test_v27_no_plan_b8(self):
		blank = lf.plan(caps={})
		blank.provisioned = False
		with helpers.use_plan(blank):
			self.assertEqual(codes(CLIENT), ["B8"])
			self.assertEqual(codes(PORTAL), ["B8"])
			self.assertEqual(codes("Administrator"), [])
			with staff(True):
				self.assertEqual(codes(CLIENT), [])

	def test_v27b_order_and_levels(self):
		end = add_days(nowdate(), 20)
		with helpers.use_plan(state_plan("read_only", readonly_end=end)):
			frappe.set_user(CLIENT)
			shown = banners.compute(CLIENT)
			self.assertEqual(shown[0]["level"], "danger")
			self.assertFalse(shown[0]["dismissible"])

	def test_v27c_get_banners_cached_per_user(self):
		with helpers.use_plan(lf.plan(caps={})):
			frappe.set_user(CLIENT)
			banners.clear_cache(CLIENT)
			with mock.patch.object(banners, "compute", return_value=[]) as compute:
				banners.get_banners()
				banners.get_banners()
			compute.assert_called_once()
			banners.clear_cache(CLIENT)

	def test_v28_spa_injection(self):
		html = "<html><body><div id=app></div></body></html>"

		def run(path, content_type="text/html; charset=utf-8"):
			response = mock.Mock(status_code=200, content_type=content_type)
			response.get_data.return_value = html
			spa_inject.add_banner_script(response, SimpleNamespace(path=path, method="GET"))
			return response

		frappe.set_user(CLIENT)
		for path in ("/helpdesk/tickets", "/crm/leads"):
			body = run(path).set_data.call_args[0][0]
			self.assertIn("ticktix_spa_banners.js", body)
		for path in ("/app", "/api/method/x"):
			run(path).set_data.assert_not_called()
		run("/helpdesk/x", "application/json").set_data.assert_not_called()

	def test_our_own_erp_shows_no_banners(self):
		"""Our ERP has no plan, so B8 ("being set up") would show to our staff for ever."""
		from frappe_ticktix.plugins.entitlements import api, checks

		frappe.set_user(CLIENT)
		banners.clear_cache(CLIENT)
		with mock.patch.object(checks, "is_control_plane", return_value=True):
			self.assertEqual(banners.get_banners(), [])
			self.assertEqual(api.banners(), [])
