"""
D70: where an upstream whitelisted method belongs, worked out from where it lives (BRL-14).

The request guard and the upgrade check use the same rules, so a method the check counts as
placed is also refused when its key is off:

1. a method a key names (``Feature.methods``, exact path or ``.*`` prefix) follows that key;
2. a shared utility that open screens of every product call is open (:data:`SHARED_PREFIXES`,
   each with its reason): the explicit exceptions D70 allows for;
3. a method in a doctype's own file (``<app>.<module>.doctype.<folder>.<file>``) follows that
   doctype, so it is open exactly when the doctype is;
4. a method in a module a key gates follows that key; one in a platform module
   (``registry.UNGATED_MODULES``) is open;
5. Helpdesk and CRM methods follow their product (``helpdesk.core``, ``crm.core``), and
   Frappe's own framework is platform, on every plan.

What none of these place is unplaced: the guard lets it through, and the upgrade check lists
it unless it is on the frozen known list (``known_unplaced_methods.json``).
"""

from __future__ import annotations

from dataclasses import dataclass

import frappe

from frappe_ticktix.plugins.entitlements import registry

#: Shared utilities called by open screens of every product, which would be refused by rule 4
#: on a plan without the module they sit in. Prefix -> reason.
SHARED_PREFIXES: dict[str, str] = {
	"erpnext.controllers.": "link queries and form helpers every ERPNext screen uses",
	"erpnext.stock.get_item_details.": "item details on Asset and every item table",
	"erpnext.stock.utils.": "item and barcode helpers on Asset and every item table",
	# Read only; disable_dimension in the same file changes data and stays with ERP. Found by
	# the browser click-through (14 Dec 2026): Payroll Entry, Expense Claim and Asset call it on load.
	"erpnext.accounts.doctype.accounting_dimension.accounting_dimension.get_dimensions":
		"lists the accounting dimensions on every form with a company",
	"erpnext.accounts.utils.": "fiscal year, balance and company helpers used by HR and Assets forms",
	"erpnext.accounts.party.": "party details used by Expense Claim and Asset forms",
	"erpnext.setup.utils.": "exchange rate and company defaults",
	"erpnext.utilities.": "shared ERPNext utilities",
	"erpnext.public.": "shared ERPNext front-end helpers",
}

#: Apps placed as a whole when nothing narrower places a method (rule 5).
PRODUCT_APPS = {"helpdesk": ("helpdesk.core",), "crm": ("crm.core",)}
PLATFORM_APPS = frozenset({"frappe"})

#: The apps whose whitelisted methods the upgrade check walks.
WALKED_APPS = ("frappe", "erpnext", "hrms", "helpdesk", "crm", "telephony", "india_payroll", "frappe_whatsapp")

_FOLDERS_CACHE = "ticktix:placement:doctype_folders"
_MODULES_CACHE = "ticktix:placement:module_folders"


@dataclass(frozen=True)
class Placement:
	#: "keys", "doctype", "open" or "unplaced"
	kind: str
	keys: tuple[str, ...] = ()
	doctype: str | None = None
	module: str | None = None
	reason: str = ""

	@property
	def placed(self) -> bool:
		return self.kind != "unplaced"


def place(method: str) -> Placement:
	keys = registry.keys_for_method(method)
	if keys:
		return Placement("keys", keys=keys, reason="named by a key")

	for prefix, reason in SHARED_PREFIXES.items():
		if method.startswith(prefix):
			return Placement("open", reason=reason)

	parts = method.split(".")
	app = parts[0]

	if "doctype" in parts[1:-1]:
		index = parts.index("doctype", 1)
		if index + 1 < len(parts):
			found = _doctype_folders().get(parts[index + 1])
			if found:
				doctype, module = found
				return Placement("doctype", doctype=doctype, module=module, reason=f"in {doctype}'s own file")

	if len(parts) > 2:
		module = _module_folders().get(f"{app}.{parts[1]}")
		if module:
			module_keys = registry.MODULE_KEYS.get(module)
			if module_keys:
				return Placement("keys", keys=module_keys, module=module, reason=f"in the {module} module")
			if module in registry.UNGATED_MODULES:
				return Placement("open", module=module, reason=f"in the platform module {module}")

	if app in PRODUCT_APPS:
		return Placement("keys", keys=PRODUCT_APPS[app], reason=f"part of {app}")
	if app in PLATFORM_APPS:
		return Placement("open", reason="Frappe's own framework, on every plan")

	return Placement("unplaced")


def _doctype_folders() -> dict[str, tuple[str, str]]:
	"""Folder name -> (doctype, module), for every doctype on the site."""

	def build():
		rows = frappe.get_all("DocType", fields=["name", "module"])
		return {frappe.scrub(r.name): (r.name, r.module) for r in rows}

	return frappe.cache.get_value(_FOLDERS_CACHE, build)


def _module_folders() -> dict[str, str]:
	"""``<app>.<module folder>`` -> module name."""

	def build():
		rows = frappe.get_all("Module Def", fields=["name", "app_name"])
		return {f"{r.app_name}.{frappe.scrub(r.name)}": r.name for r in rows}

	return frappe.cache.get_value(_MODULES_CACHE, build)


def clear_cache() -> None:
	"""After migrate, when doctypes and modules may have changed."""
	frappe.cache.delete_value(_FOLDERS_CACHE)
	frappe.cache.delete_value(_MODULES_CACHE)
