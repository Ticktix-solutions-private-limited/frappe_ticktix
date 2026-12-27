"""PO-10: multiple currencies off. Nothing new in another currency, what exists is read-only,
and foreign-currency invoices open when the feature went off can be settled for 30 days."""

from __future__ import annotations

from unittest import mock

import frappe
from frappe.utils import add_days, today

from frappe_ticktix.plugins.entitlements import checks, registry
from frappe_ticktix.plugins.entitlements.guards import currency
from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.tests.plan_restrictions import meter_fixtures as fx
from frappe_ticktix.tests.plan_restrictions.meter_fixtures import A, MeterTestCase


def plan(*features):
	return helpers.build_plan(
		products={"erp": {"plan": "custom", "plan_label": "ERP", "meter": "erp.users"}},
		features=["erp.selling", "erp.buying", "erp.accounting", *features],
		limits={},
	)


OFF, ON = plan(), plan("erp.multi_currency")


def doc(doctype, **values):
	d = frappe.get_doc({"doctype": doctype, **values})
	if "name" in values:
		d.name = values["name"]
	return d


class TestMultiCurrency(MeterTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_default(currency.WINDOW, "")
		self.invoice = fx.insert_row(
			"Sales Invoice", company=A, currency="USD", docstatus=1, outstanding_amount=500, customer="WP3 C"
		)
		self.paid = fx.insert_row(
			"Sales Invoice", company=A, currency="USD", docstatus=1, outstanding_amount=0, customer="WP3 C"
		)

	def refused(self, d, hook="validate"):
		with self.assertRaises(checks.FeatureNotInPlan):
			getattr(currency, hook)(d)

	def test_nothing_new_in_another_currency(self):
		with helpers.use_plan(OFF):
			self.refused(doc("Sales Order", company=A, currency="USD"))
			self.refused(doc("Purchase Invoice", company=A, currency="EUR"))
			self.refused(doc("Account", company=A, account_currency="USD", account_name="WP USD"))
			self.refused(doc("Customer", customer_name="WP US", default_currency="USD"))
			self.refused(doc("Journal Entry", company=A, multi_currency=1))
			# the company's own currency is never touched
			currency.validate(doc("Sales Order", company=A, currency="INR"))
			currency.validate(doc("Customer", customer_name="WP IN", default_currency="INR"))
		with helpers.use_plan(ON):
			currency.validate(doc("Sales Order", company=A, currency="USD"))
			currency.validate(doc("Account", company=A, account_currency="USD", account_name="WP USD"))

	def test_window_lists_only_open_foreign_invoices(self):
		with helpers.use_plan(OFF):
			currency.sync_window()
			stored = currency.window()
		self.assertIn(f"Sales Invoice|{self.invoice}", stored["invoices"])
		self.assertNotIn(f"Sales Invoice|{self.paid}", stored["invoices"])
		self.assertEqual(stored["until"], str(add_days(today(), 30)))
		with helpers.use_plan(ON):
			currency.sync_window()
		self.assertFalse(frappe.db.get_default(currency.WINDOW))

	def _payment(self, *invoices):
		return doc(
			"Payment Entry",
			company=A,
			paid_from_account_currency="USD",
			paid_to_account_currency="INR",
			references=[{"reference_doctype": "Sales Invoice", "reference_name": n} for n in invoices],
		)

	def test_open_invoice_can_be_settled_for_30_days(self):
		with helpers.use_plan(OFF):
			currency.sync_window()
			currency.validate(self._payment(self.invoice))
			currency.validate(doc("Sales Invoice", company=A, currency="USD", is_return=1, return_against=self.invoice))
			currency.validate(
				doc(
					"Journal Entry",
					company=A,
					multi_currency=1,
					accounts=[{"reference_type": "Sales Invoice", "reference_name": self.invoice}, {"account": "x"}],
				)
			)
			currency.before_cancel(doc("Sales Invoice", name=self.invoice, company=A, currency="USD"))
			# anything else stays refused inside the window
			self.refused(self._payment(self.paid))
			self.refused(self._payment())
			self.refused(doc("Sales Invoice", company=A, currency="USD"))
			self.refused(doc("Sales Invoice", name=self.invoice, company=A, currency="USD"))
			self.refused(doc("Sales Invoice", name=self.paid, company=A, currency="USD"), "before_cancel")
			with mock.patch.object(currency, "today", return_value=str(add_days(today(), 31))):
				self.refused(self._payment(self.invoice))
				self.refused(doc("Sales Invoice", name=self.invoice, company=A, currency="USD"), "before_cancel")

	def test_existing_foreign_account_keeps_working(self):
		account = doc("Account", company=A, account_currency="USD", account_name="WP USD")
		account.is_new = lambda: False
		account.has_value_changed = lambda field: False
		with helpers.use_plan(OFF):
			currency.validate(account)

	def test_accounts_settings_switch_forced_off(self):
		self.assertIn(
			("erp.multi_currency", "allow_multi_currency_invoices_against_single_party_account", 0),
			registry.SETTINGS_OWNED["Accounts Settings"],
		)

	def test_every_guarded_doctype_is_wired(self):
		hooks = frappe.get_hooks("doc_events")
		for doctype in currency.GUARDED:
			with self.subTest(doctype=doctype):
				self.assertIn(
					"frappe_ticktix.plugins.entitlements.guards.currency.validate", hooks[doctype]["validate"]
				)
