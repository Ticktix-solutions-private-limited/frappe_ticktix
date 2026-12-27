"""Bench commands of frappe_ticktix."""

import json
import sys

import click
from frappe.commands import get_site, pass_context


@click.command("ticktix-unassigned")
@click.option("--json", "as_json", is_flag=True, default=False, help="Print the findings as JSON.")
@pass_context
def ticktix_unassigned(context, as_json=False):
	"""List doctypes and endpoints placed against no feature key, and registry entries that point
	at something gone (plan restrictions WP2 §11, BRL-14). Exits 1 when anything is listed."""
	import frappe

	from frappe_ticktix.plugins.entitlements import upgrade_check

	site = get_site(context)
	frappe.init(site=site)
	frappe.connect()
	try:
		if as_json:
			found = upgrade_check.find()
			click.echo(json.dumps(found, indent=1, default=str))
		else:
			found = upgrade_check.report()
	finally:
		frappe.destroy()

	if any(found.values()):
		sys.exit(1)


commands = [ticktix_unassigned]
