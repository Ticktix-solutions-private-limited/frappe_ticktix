"""
Over-cap states (WP5 §7, D13, D25).

When a downgrade or a trial end leaves more records than the new cap, the extra ones are
frozen, never deleted (BRL-8):

| Product | Freeze | Our marker |
| --- | --- | --- |
| hr | status Inactive (through ``save``, so the Version log WP3 reads is kept) | ``Employee.ticktix_plan_frozen`` and ``ticktix_frozen_from_status`` |
| asset | ``ticktix_plan_frozen = 1`` (the asset may be submitted) | the field itself |
| helpdesk | ``HD Agent.is_active = 0`` | ``HD Agent.ticktix_plan_frozen`` |
| crm | the CRM Agent role removed (Sales User kept) | ``User.ticktix_crm_frozen`` |

The marker is what lets an upgrade restore exactly what we froze and nothing the client did.
The admin chooses what stays active (banner B7, the "choose what stays active" page); without
a choice, admin-linked records and then the earliest created stay.
"""

from __future__ import annotations

from typing import Any

import frappe
from frappe import _
from frappe.utils import now_datetime

from frappe_ticktix.plugins.entitlements import audit, checks, messages, registry
from frappe_ticktix.plugins.limits import caps

FROZEN = "ticktix_plan_frozen"
CHOICE = "Ticktix Active Choice"
DOCTYPE = {"hr": "Employee", "asset": "Asset", "helpdesk": "HD Agent", "crm": "User"}


def _company(company: str | None):
    """The filter for a choice's company: the site-wide choice has none."""
    return company if company else ("is", "not set")


class _System:
    """Run our own writes past the caps and the frozen guards."""

    def __enter__(self):
        self.previous = frappe.flags.ticktix_limits_system
        frappe.flags.ticktix_limits_system = True

    def __exit__(self, *exc):
        frappe.flags.ticktix_limits_system = self.previous


# --------------------------------------------------------------------------------------
# What counts, and what we froze
# --------------------------------------------------------------------------------------


def counting(product: str, company: str | None = None) -> list[str]:
    """Records counting against the cap now, oldest first (for CRM: oldest seat first)."""
    if product == "hr":
        filters: dict[str, Any] = {"status": ("in", caps.EMPLOYEE_COUNTS)}
        if company:
            filters["company"] = company
        return frappe.get_all("Employee", filters=filters, pluck="name", order_by="creation asc")
    if product == "asset":
        filters = {"status": ("not in", caps.ASSET_GONE), "docstatus": ("<", 2)}
        if frappe.get_meta("Asset").has_field(FROZEN):
            filters[FROZEN] = 0
        if company:
            filters["company"] = company
        return frappe.get_all("Asset", filters=filters, pluck="name", order_by="creation asc")
    if product == "helpdesk":
        if not frappe.db.exists("DocType", "HD Agent"):
            return []
        staff = checks.staff_user_ids()
        rows = frappe.get_all("HD Agent", filters={"is_active": 1}, fields=["name", "user"], order_by="creation asc")
        return [r.name for r in rows if r.user not in staff and r.user != "Administrator"]
    if product == "crm":
        from frappe_ticktix.plugins.entitlements.meters.counters import crm_seat_users

        seats = crm_seat_users()
        rows = frappe.get_all(
            "Has Role",
            filters={"role": caps.CRM_AGENT, "parenttype": "User", "parent": ("in", list(seats) or [""])},
            fields=["parent", "creation"],
            order_by="creation asc",
        )
        return list(dict.fromkeys(r.parent for r in rows))
    return []


def frozen_by_us(product: str, company: str | None = None) -> list[str]:
    doctype = DOCTYPE[product]
    if not frappe.db.exists("DocType", doctype):
        return []
    field = "ticktix_crm_frozen" if product == "crm" else FROZEN
    if not frappe.get_meta(doctype).has_field(field):
        return []
    filters: dict[str, Any] = {field: 1}
    if company and product in ("hr", "asset"):
        filters["company"] = company
    return frappe.get_all(doctype, filters=filters, pluck="name", order_by="creation asc")


def _admin_linked(product: str, names: list[str]) -> list[str]:
    """Records linked to a System Manager or the Company Admin (§7.1 rule 1)."""
    def is_admin(user):
        if not user:
            return False
        roles = set(frappe.get_roles(user))
        return "System Manager" in roles or bool(frappe.db.get_value("User", user, "ticktix_company_admin"))

    if product == "hr":
        users = dict(frappe.get_all("Employee", filters={"name": ("in", names or [""])}, fields=["name", "user_id"], as_list=True))
    elif product == "helpdesk":
        users = dict(frappe.get_all("HD Agent", filters={"name": ("in", names or [""])}, fields=["name", "user"], as_list=True))
    elif product == "crm":
        users = {n: n for n in names}
    else:
        return []
    return [n for n in names if is_admin(users.get(n))]


def keep_set(product: str, cap: int, company: str | None, candidates: list[str]) -> list[str]:
    """Up to ``cap`` records to keep: the admin's choice, admin-linked, then earliest (§7.2)."""
    chosen = frappe.get_all(
        CHOICE,
        filters={"product": product, "company": _company(company)},
        pluck="ref_name",
        order_by="idx_order asc",
    )
    keep: list[str] = [n for n in chosen if n in candidates][:cap]
    for name in _admin_linked(product, candidates) + candidates:
        if len(keep) >= cap:
            break
        if name not in keep:
            keep.append(name)
    return keep


# --------------------------------------------------------------------------------------
# Freeze and unfreeze one record
# --------------------------------------------------------------------------------------


def freeze_record(product: str, name: str) -> None:
    with _System():
        if product == "hr":
            doc = frappe.get_doc("Employee", name)
            doc.ticktix_frozen_from_status = doc.status
            doc.ticktix_plan_frozen = 1
            doc.status = "Inactive"
            doc.flags.ignore_permissions = True
            doc.save()
            _keep_desk_login(doc.user_id)
        elif product == "asset":
            frappe.db.set_value("Asset", name, FROZEN, 1, update_modified=False)
        elif product == "helpdesk":
            doc = frappe.get_doc("HD Agent", name)
            doc.is_active = 0
            doc.ticktix_plan_frozen = 1
            doc.save(ignore_permissions=True)
        elif product == "crm":
            from frappe_ticktix.plugins.limits.crm_roles import revoke_crm_agent

            revoke_crm_agent(name, frozen=True)


def _keep_desk_login(user: str | None) -> None:
    """ERPNext disables the login of an Inactive employee. A person who also uses another
    product (agent, CRM, any ERP role) keeps their login (D52); HRMS still refuses their HR
    transactions."""
    if not user or frappe.db.get_value("User", user, "enabled"):
        return
    roles = set(frappe.get_roles(user)) - {"Employee", "Employee Self Service", "All", "Guest", "Desk User"}
    if roles:
        frappe.db.set_value("User", user, "enabled", 1, update_modified=False)


def unfreeze_record(product: str, name: str) -> None:
    with _System():
        if product == "hr":
            doc = frappe.get_doc("Employee", name)
            doc.status = doc.ticktix_frozen_from_status or "Active"
            doc.ticktix_plan_frozen = 0
            doc.ticktix_frozen_from_status = None
            doc.flags.ignore_permissions = True
            doc.save()
        elif product == "asset":
            frappe.db.set_value("Asset", name, FROZEN, 0, update_modified=False)
        elif product == "helpdesk":
            doc = frappe.get_doc("HD Agent", name)
            doc.is_active = 1
            doc.ticktix_plan_frozen = 0
            doc.save(ignore_permissions=True)
        elif product == "crm":
            from frappe_ticktix.plugins.limits.crm_roles import grant_crm_agent

            grant_crm_agent(name)


# --------------------------------------------------------------------------------------
# A whole product
# --------------------------------------------------------------------------------------


def _role_only_agents() -> list[str]:
    """Enabled users counted as agents through the role alone (``is_agent``), no HD Agent."""
    from frappe_ticktix.plugins.entitlements.meters.counters import agent_seat_users

    have = set(frappe.get_all("HD Agent", pluck="user"))
    return sorted(u for u in agent_seat_users() if u not in have)


def _give_records(users: list[str]) -> None:
    """A role-only agent gets an HD Agent record, so it can be switched off (§7.1)."""
    with _System():
        for user in users:
            frappe.get_doc(
                {"doctype": "HD Agent", "user": user, "agent_name": frappe.db.get_value("User", user, "full_name") or user,
                 "is_active": 1}
            ).insert(ignore_permissions=True)


def freeze_over_cap(product: str, company: str | None = None, *, hold_back: set[str] | None = None) -> int:
    cap = caps.cap_for(product, company)
    if cap is None:
        return 0
    if product == "helpdesk" and frappe.db.exists("DocType", "HD Agent"):
        role_only = _role_only_agents()
        if role_only and len(counting(product)) + len(role_only) > cap:
            _give_records(role_only)
    active = counting(product, company)
    if len(active) <= cap:
        return 0
    keep = set(keep_set(product, cap, company, active))
    n = 0
    for name in active:
        if name in keep or (hold_back and name in hold_back):
            continue
        freeze_record(product, name)
        n += 1
    return n


def unfreeze(product: str, company: str | None = None) -> int:
    """Give back what we froze, chosen first then earliest, while the count is below the cap."""
    ours = frozen_by_us(product, company)
    if not ours:
        return 0
    cap = caps.cap_for(product, company)
    room = len(ours) if cap is None else max(0, cap - len(counting(product, company)))
    if not room:
        return 0
    order = keep_set(product, len(ours), company, ours)
    for name in order[:room]:
        unfreeze_record(product, name)
    return min(room, len(order))


# --------------------------------------------------------------------------------------
# The "choose what stays active" page (§7.3)
# --------------------------------------------------------------------------------------


def _allowed() -> None:
    from frappe_ticktix.plugins.entitlements.company_admin import is_company_admin

    if not (is_company_admin() or checks.is_staff() or frappe.session.user == "Administrator"):
        frappe.throw(_("Only your administrator can choose what stays active."), frappe.PermissionError)


def _title(product: str, name: str) -> str:
    doctype = DOCTYPE[product]
    field = {"Employee": "employee_name", "Asset": "asset_name", "HD Agent": "agent_name", "User": "full_name"}[doctype]
    return frappe.db.get_value(doctype, name, field) or name


def _cap_ahead(product: str) -> tuple[int | None, str | None]:
    """The cap now; or the cap a trial ending within 7 days, or a booked change, falls back to
    (B7). Returns (cap, deadline).

    The site is told a plan's cap only while it is on it, so the cap ahead is read from the
    row itself (``hard_cap``) when our ERP sends one; without it there is no B7 (see the
    session 7 check, question for the product owner).
    """
    from frappe.utils import add_days, getdate, nowdate

    cap = caps.cap_for(product)
    if cap is not None:
        return cap, None
    soon = getdate(add_days(nowdate(), 7))
    for trial in checks.trials(status="active"):
        if trial.get("product") == product and trial.get("ends_on") and getdate(trial["ends_on"]) <= soon:
            if trial.get("hard_cap"):
                return int(trial["hard_cap"]), str(trial["ends_on"])
    for change in checks.get_plan().pending_changes:
        if change.get("product") == product and change.get("hard_cap"):
            return int(change["hard_cap"]), str(change.get("on"))
    return None, None


def _capped_plan_is_free(product: str, deadline: str | None) -> bool:
    """Whether the plan the cap belongs to is free: today's plan, or with a ``deadline`` the
    one the client falls back to, which reaches the site by name only."""
    if not deadline:
        return messages.is_free(checks.product_plan(product))
    ahead = [t.get("previous_plan") for t in checks.trials(status="active")
             if t.get("product") == product and str(t.get("ends_on")) == deadline]
    ahead += [c.get("plan") for c in checks.get_plan().pending_changes
              if c.get("product") == product and str(c.get("on")) == deadline]
    return ahead[:1] == ["free"]


@frappe.whitelist()
def get_choice(product: str, company: str | None = None) -> dict[str, Any]:
    _allowed()
    cap, deadline = _cap_ahead(product)
    active = counting(product, company)
    frozen = frozen_by_us(product, company)
    chosen = frappe.get_all(CHOICE, filters={"product": product, "company": _company(company)}, pluck="ref_name", order_by="idx_order")
    ticked = [n for n in chosen if n in active + frozen] or (keep_set(product, cap, company, active) if cap else active)
    return {
        "product": product,
        "cap": cap,
        "deadline": deadline,
        "records": [{"name": n, "title": _title(product, n), "frozen": n in frozen} for n in active + frozen],
        "ticked": ticked[: cap or None],
    }


@frappe.whitelist(methods=["POST"])
def save_choice(product: str, keep: list | str, company: str | None = None) -> dict[str, Any]:
    """Store the admin's choice; if over the cap now, swap in one transaction (D13)."""
    _allowed()
    keep = frappe.parse_json(keep) if isinstance(keep, str) else list(keep)
    cap, deadline = _cap_ahead(product)
    if cap is not None and len(keep) > cap:
        label = registry.PRODUCTS_BY_CODE.get(product)
        code = messages.cap_code(_capped_plan_is_free(product, deadline))
        caps.refuse(caps.PRODUCTS[product][0], code, product=_(label.label) if label else product, cap=cap,
                    units=_(caps.PRODUCTS[product][1]))

    frappe.db.delete(CHOICE, {"product": product, "company": _company(company)})
    for i, name in enumerate(keep):
        frappe.get_doc(
            {"doctype": CHOICE, "product": product, "company": company or None, "ref_doctype": DOCTYPE[product],
             "ref_name": name, "idx_order": i, "chosen_by": frappe.session.user, "chosen_on": now_datetime()}
        ).insert(ignore_permissions=True)

    swapped = {"frozen": 0, "unfrozen": 0}
    current_cap = caps.cap_for(product, company)
    if current_cap is not None and len(counting(product, company)) + len(frozen_by_us(product, company)) > current_cap:
        # Freeze first, then unfreeze, so the count never passes the cap.
        for name in counting(product, company):
            if name not in keep:
                freeze_record(product, name)
                swapped["frozen"] += 1
        for name in frozen_by_us(product, company):
            if name in keep:
                unfreeze_record(product, name)
                swapped["unfrozen"] += 1
    return {"ok": True, **swapped}


# --------------------------------------------------------------------------------------
# The asset guard (§7.4, layer 3)
# --------------------------------------------------------------------------------------


def _refuse_frozen(doctype: str) -> None:
    caps.refuse("asset.count", "M5", kind=audit.REFUSAL_FROZEN, doctype=doctype, exc=frappe.PermissionError,
                record=_("asset"))


def asset_guard(doc, method=None) -> None:
    if frappe.flags.ticktix_limits_system or checks.enforcement_suspended():
        return
    if doc.get(FROZEN) and not (method == "validate" and doc.is_new()):
        _refuse_frozen(doc.doctype)


def _linked_assets(doc) -> list[str]:
    names = []
    if doc.doctype == "Asset Movement":
        names = [row.asset for row in doc.get("assets") or []]
    elif doc.doctype == "Asset Maintenance":
        names = [doc.get("asset_name")]
    elif doc.doctype == "Asset Maintenance Log":
        names = [frappe.db.get_value("Asset Maintenance", doc.get("asset_maintenance"), "asset_name")]
    elif doc.doctype == "Asset Capitalization":
        names = [doc.get("target_asset")] + [row.asset for row in doc.get("asset_items") or []]
    else:
        names = [doc.get("asset")]
    return [n for n in names if n]


def linked_asset_guard(doc, method=None) -> None:
    if frappe.flags.ticktix_limits_system or checks.enforcement_suspended():
        return
    if not frappe.get_meta("Asset").has_field(FROZEN):
        return
    for name in _linked_assets(doc):
        if frappe.db.get_value("Asset", name, FROZEN):
            _refuse_frozen(doc.doctype)
