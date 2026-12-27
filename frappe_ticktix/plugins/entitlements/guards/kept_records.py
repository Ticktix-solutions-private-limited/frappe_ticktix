"""
D69: records of a feature no longer on the plan stay readable (BR-7.3, BRL-8).

When a key is off, the records already on the site in its doctypes can be listed, opened,
printed and exported. Creating, editing, submitting, cancelling and deleting stay refused, and
the feature's reports, dashboards and actions stay locked. Opening one shows M5.

No downgrade date is stored. A client who never had the feature has no records of it,
because the gate stopped them being made, so "there are records" is the whole test, and a
client who never had the feature still meets the M1 / M2 page.

Scope: every key that holds business records. Not settings-type keys (which keep their D43
handling), not staff-only keys, not keys no plan carries (the D63 screens stay hidden, PO-9),
and not the platform, customisation and ops keys. Technical notes §6.2b.
"""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.entitlements import cache, checks, messages, registry

#: The products whose keys hold the client's business records.
RECORD_PRODUCTS = frozenset({"hr", "asset", "helpdesk", "crm", "erp", "mfg"})

#: Keys of those products that are settings, not records. They keep their D43 handling: teams
#: and rules are switched off, custom fields and the stage list go read-only (WP5 §8).
SETTINGS_TYPE_KEYS = frozenset(
	{
		"helpdesk.assignment",
		"helpdesk.teams",
		"helpdesk.custom_fields",
		"helpdesk.feedback_branding",
		"crm.assignment",
		"crm.custom_pipeline",
		"crm.sales_hierarchy",
	}
)

#: Permission types that only read the records themselves. Not "report": Frappe asks for it
#: before running a query or script report on the doctype (``query_report.run``), and D69
#: keeps the feature's reports locked. Found by the browser check on 14 Dec 2026: Salary
#: Register ran on HR Starter. The list's report view reads through "read".
READ_PTYPES = frozenset({"read", "print", "export", "select"})

#: Whitelisted methods that only read a list or a record (the request guard, layer 4), and
#: ones that change nothing but the user's own view of the list.
READ_METHODS = frozenset(
	{
		# the list's column widths and last filter, per user (browser check, 14 Dec 2026)
		"frappe.model.utils.user_settings.save",
		"frappe.desk.form.load.getdoctype",
		"frappe.desk.form.load.getdoc",
		"frappe.desk.form.load.get_docinfo",
		"frappe.desk.form.utils.get_next",
		"frappe.desk.reportview.get",
		"frappe.desk.reportview.get_list",
		"frappe.desk.listview.get_list_settings",
		"frappe.desk.search.search_link",
		"frappe.desk.search.search_widget",
		"frappe.client.get",
		"frappe.client.get_list",
		"frappe.client.get_value",
	}
)

#: HR mobile app views that show an employee their own records of a gated key (D69).
PWA_VIEW_DOCTYPES = {"salary-slip": "Salary Slip", "salary-slips": "Salary Slip"}


def keeps_records(key: str) -> bool:
	"""Whether a key's records stay readable once the key is off."""
	feature = registry.FEATURES_BY_KEY.get(key)
	if feature is None or feature.product not in RECORD_PRODUCTS:
		return False
	if key in SETTINGS_TYPE_KEYS or feature.staff_only or feature.not_published:
		return False
	return True


def readable(doctype: str, module: str | None = None, keys: tuple[str, ...] | None = None) -> bool:
	"""True when ``doctype`` is gated by keys that are all off, every one of them keeps its
	records, and the site has at least one record of it."""
	if keys is None:
		if module is None:
			try:
				module = frappe.get_meta(doctype).module
			except Exception:
				module = None
		keys = registry.keys_for_doctype(doctype, module)
	if not keys or not all(keeps_records(key) for key in keys):
		return False
	if any(checks.has_feature(key) for key in keys):
		return False
	return has_records(doctype)


def has_records(doctype: str) -> bool:
	"""At least one record of a non-single doctype, cached for the request."""
	cache_key = f"kept_records:{doctype}"
	cached = cache.get(cache_key)
	if cached is not cache.MISSING:
		return cached
	try:
		meta = frappe.get_meta(doctype)
		found = (not meta.issingle) and bool(frappe.db.sql(f"select 1 from `tab{doctype}` limit 1"))
	except Exception:
		found = False
	return cache.set(cache_key, found)


def allows_request(doctype: str, method: str | None, module: str | None, keys: tuple[str, ...]) -> bool:
	"""The request guard's answer: a read of a readable doctype passes, anything else does not."""
	if not readable(doctype, module, keys):
		return False
	if method:
		return method in READ_METHODS
	request = getattr(frappe.local, "request", None)
	return (getattr(request, "method", None) or "GET").upper() == "GET"


def m5(doctype: str) -> str:
	return messages.render("M5", record=frappe._(doctype).lower())


def onload(doc, method=None) -> None:
	"""``doc_events["*"]["onload"]``: tell the form it is read-only on this plan (M5)."""
	try:
		if checks.enforcement_suspended() or checks.is_staff():
			return
		if doc.is_new():
			return
		if readable(doc.doctype, frappe.get_meta(doc.doctype).module):
			doc.set_onload("ticktix_read_only", m5(doc.doctype))
	except Exception:
		frappe.log_error(frappe.get_traceback(), "Entitlements: kept-records onload failed")
