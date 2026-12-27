"""Switch the WP7 pieces on and off with the plan (WP7 §8). Idempotent; nothing is deleted."""

from __future__ import annotations

import frappe

from frappe_ticktix.plugins.work_site import has_feature, installed


def apply(old_plan=None, new_plan=None) -> None:
    from frappe_ticktix.plugins.work_site import setup, sync
    from frappe_ticktix.plugins.work_site.on_duty import staff_panel_allowed

    if not frappe.db.exists("DocType", "Work Site"):
        return
    if installed("helpdesk"):
        setup.ensure_template_rows()
        setup.set_form_script(setup.ON_DUTY, staff_panel_allowed())
        setup.set_form_script(setup.ASSET_FILTER, has_feature("asset.register"))
    sync.sync_every_site()
    from frappe_ticktix.plugins.whatsapp import setup as whatsapp

    if whatsapp.installed():
        whatsapp.ensure_whatsapp_setup()
