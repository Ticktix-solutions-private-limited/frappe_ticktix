"""What clients see as our name: the menu title and the web page footer."""

from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from frappe_ticktix.plugins.branding import logo_manager
from frappe_ticktix.plugins.entitlements import checks
from frappe_ticktix.plugins.entitlements.tests import helpers


class TestBranding(IntegrationTestCase):
	def test_the_menu_shows_the_brand_and_keeps_its_key(self):
		boot = frappe._dict(module_sidebars={"Frappe Ticktix": {"label": "Frappe Ticktix"}, "HR": {"label": "HR"}})
		with mock.patch.object(logo_manager, "get_brand_name", return_value="Ticktix"):
			logo_manager.set_menu_title(boot)
		self.assertEqual(boot.module_sidebars, {"Frappe Ticktix": {"label": "Ticktix"}, "HR": {"label": "HR"}})

	def test_a_menu_renamed_on_the_site_is_kept(self):
		boot = frappe._dict(module_sidebars={"Frappe Ticktix": {"label": "Our tools"}})
		logo_manager.set_menu_title(boot)
		self.assertEqual(boot.module_sidebars["Frappe Ticktix"]["label"], "Our tools")

	def test_a_user_without_the_menu(self):
		logo_manager.set_menu_title(frappe._dict())
		logo_manager.set_menu_title(frappe._dict(module_sidebars={}))

	def test_the_footer_names_the_brand_unless_the_site_has_its_own(self):
		with mock.patch.object(logo_manager, "get_brand_name", return_value="A & B"):
			context = frappe._dict()
			logo_manager.set_footer(context)
			self.assertEqual(context.footer_powered, "Powered by A &amp; B")
			context = frappe._dict(footer_powered="Acme")
			logo_manager.set_footer(context)
			self.assertEqual(context.footer_powered, "Acme")

	def saved_logos(self):
		return tuple(
			frappe.db.get_single_value(doctype, "app_logo", cache=False)
			for doctype in ("Navbar Settings", "Website Settings")
		)

	def change_logo(self, navbar, website, new):
		"""As a client's session does it. The real function commits, which would keep the test's logo."""
		frappe.db.set_single_value("Navbar Settings", "app_logo", navbar)
		frappe.db.set_single_value("Website Settings", "app_logo", website)
		with helpers.use_plan(helpers.hr_professional()), mock.patch.object(
			checks, "is_staff", return_value=False
		), mock.patch.object(frappe.db, "commit"):
			logo_manager._update_saved_logo(new)
		return self.saved_logos()

	def test_a_changed_logo_is_saved_in_a_clients_session(self):
		self.assertEqual(self.change_logo("/old.png", "/old.png", "/new.png"), ("/new.png", "/new.png"))

	def test_a_logo_chosen_for_the_site_is_kept(self):
		self.assertEqual(self.change_logo("/old.png", "/own.png", "/new.png"), ("/new.png", "/own.png"))
		self.assertEqual(self.change_logo("/new.png", "/own.png", "/new.png"), ("/new.png", "/own.png"))

	def test_a_client_still_cannot_change_navbar_settings(self):
		with helpers.use_plan(helpers.hr_professional()), mock.patch.object(checks, "is_staff", return_value=False):
			navbar = frappe.get_single("Navbar Settings")
			navbar.app_logo = "/theirs.png"
			with self.assertRaises(checks.FeatureNotInPlan):
				navbar.save(ignore_permissions=True)

	def test_no_plan_falls_back_to_ticktix(self):
		with mock.patch("frappe_ticktix.plugins.entitlements.plan.get_plan", side_effect=RuntimeError):
			self.assertEqual(logo_manager.get_brand_name(), "Ticktix")
