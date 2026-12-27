"""Give the CRM Agent seat to the people who already use the CRM (WP5 §6.5, D4, D57).

Granted: enabled System Users, not staff and not Administrator, holding Sales User or Sales
Manager, who created or were assigned a CRM Lead, CRM Deal or CRM Task in the last 180 days.
No cap during the migration; on CRM Free the next reconcile freezes the extras by the normal
rule. The list goes into one Ticktix Plan Change row and email E13 to the Company Admins.
"""

import frappe
from frappe.utils import add_days, nowdate

DOCTYPES = ("CRM Lead", "CRM Deal", "CRM Task")
DAYS = 180


def candidates() -> list[str]:
    from frappe_ticktix.plugins.entitlements import checks

    since = add_days(nowdate(), -DAYS)
    active: set[str] = set()
    for doctype in DOCTYPES:
        if not frappe.db.exists("DocType", doctype):
            continue
        active |= set(frappe.get_all(doctype, filters={"creation": (">=", since)}, pluck="owner"))
        for row in frappe.get_all(
            "ToDo",
            filters={"reference_type": doctype, "creation": (">=", since), "status": ("!=", "Cancelled")},
            pluck="allocated_to",
        ):
            active.add(row)
    staff = checks.staff_user_ids()
    sales = set(
        frappe.get_all(
            "Has Role", filters={"parenttype": "User", "role": ("in", ("Sales User", "Sales Manager"))}, pluck="parent"
        )
    )
    users = []
    for user in sorted(active & sales):
        if user in ("Administrator", "Guest") or user in staff:
            continue
        enabled, user_type = frappe.db.get_value("User", user, ["enabled", "user_type"]) or (0, None)
        if enabled and user_type == "System User":
            users.append(user)
    return users


def execute():
    if "crm" not in frappe.get_installed_apps():
        return
    from frappe_ticktix.plugins.limits.crm_roles import grant_crm_agent
    from frappe_ticktix.plugins.limits.downgrade import log
    from frappe_ticktix.plugins.limits.install import after_migrate

    after_migrate()  # roles and fields exist before the grant
    if frappe.db.exists("Ticktix Plan Change", {"kind": "crm_agent_migration"}):
        return
    users = [u for u in candidates() if "CRM Agent" not in frappe.get_roles(u)]
    previous = frappe.flags.ticktix_limits_system
    frappe.flags.ticktix_limits_system = True
    try:
        for user in users:
            grant_crm_agent(user)
    finally:
        frappe.flags.ticktix_limits_system = previous
    log("crm_agent_migration", product="crm", n=len(users), details={"users": users})
    if users:
        send_e13(users)


def send_e13(users: list[str]) -> None:
    from frappe_ticktix.plugins.entitlements import messages, registry

    admins = frappe.get_all("User", filters={"enabled": 1, "ticktix_company_admin": 1}, fields=["name", "first_name"])
    product = registry.PRODUCTS_BY_CODE.get("crm")
    names = ", ".join(frappe.db.get_value("User", u, "full_name") or u for u in users)
    for admin in admins:
        try:
            email = messages.render_email(
                "E13", first_name=admin.first_name, user_list=names, product=product.label if product else "CRM"
            )
            frappe.sendmail(recipients=[admin.name], subject=email["subject"], message=email["body"], delayed=True)
        except Exception:
            frappe.log_error(frappe.get_traceback(), "Limits: E13 could not be sent")
