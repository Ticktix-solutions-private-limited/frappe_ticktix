# Copyright (c) 2026, Ticktix Solutions private limited and contributors
# For license information, please see license.txt

"""A client's site (D39, WP7 §3): where staff are posted, tickets are raised and assets sit."""

import frappe
from frappe import _
from frappe.model.document import Document


class WorkSite(Document):
	def validate(self):
		self._fill_customers()
		self._check_unique_name()
		self._check_contract()
		self._check_place()

	def _fill_customers(self):
		if not (self.customer or self.hd_customer):
			frappe.throw(_("Please set the customer or the Helpdesk customer of this site."))
		has_link = frappe.db.exists("DocType", "HD Customer") and frappe.get_meta("HD Customer").has_field(
			"erpnext_customer"
		)
		if not has_link:
			return
		if self.customer and not self.hd_customer:
			self.hd_customer = frappe.db.get_value("HD Customer", {"erpnext_customer": self.customer})
		elif self.hd_customer and not self.customer:
			self.customer = frappe.db.get_value("HD Customer", self.hd_customer, "erpnext_customer")
		elif self.customer and self.hd_customer:
			linked = frappe.db.get_value("HD Customer", self.hd_customer, "erpnext_customer")
			if linked and linked != self.customer:
				frappe.throw(_("The Helpdesk customer belongs to another customer."))

	def _check_unique_name(self):
		filters = {"site_name": self.site_name, "name": ("!=", self.name or "")}
		if self.customer:
			filters["customer"] = self.customer
		else:
			filters["hd_customer"] = self.hd_customer
		if frappe.db.exists("Work Site", filters):
			frappe.throw(_("This customer already has a site named {0}.").format(self.site_name))

	def _check_contract(self):
		if not self.contract:
			return
		row = frappe.db.get_value("Contract", self.contract, ["party_type", "party_name", "docstatus"], as_dict=True)
		if not row or row.party_type != "Customer" or row.party_name != self.customer or row.docstatus != 1:
			frappe.throw(_("The contract must be a submitted contract with this site's customer."))

	def _check_place(self):
		if self.latitude and not -90 <= self.latitude <= 90:
			frappe.throw(_("Latitude must be between -90 and 90."))
		if self.longitude and not -180 <= self.longitude <= 180:
			frappe.throw(_("Longitude must be between -180 and 180."))
		if (self.checkin_radius or 0) < 0:
			frappe.throw(_("The check-in radius cannot be negative."))
		for field, doctype in (("shift_location", "Shift Location"), ("location", "Location")):
			value = self.get(field)
			if value and frappe.db.exists("Work Site", {field: value, "name": ("!=", self.name or "")}):
				frappe.throw(_("{0} {1} already belongs to another work site.").format(_(doctype), value))

	def on_update(self):
		from frappe_ticktix.plugins.work_site.sync import sync_all

		sync_all(self)

	def on_trash(self):
		for doctype, field in (("HD Ticket", "work_site"), ("Shift Assignment", "ticktix_work_site"), ("Asset", "ticktix_work_site")):
			if frappe.db.exists("DocType", doctype) and frappe.get_meta(doctype).has_field(field):
				if frappe.db.exists(doctype, {field: self.name}):
					frappe.throw(_("This site is used by a {0} and cannot be deleted.").format(_(doctype)))


@frappe.whitelist(methods=["POST"])
def link_existing(work_site: str, shift_location: str | None = None, location: str | None = None) -> None:
	"""Use a Shift Location or Location the client already has (WP7 §3.3 "Link existing")."""
	doc = frappe.get_doc("Work Site", work_site)
	doc.check_permission("write")
	if shift_location:
		doc.shift_location = shift_location
	if location:
		doc.location = location
	doc.save()
