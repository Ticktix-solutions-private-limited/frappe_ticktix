"""The WP7 §0 field check, run on every site by bench migrate (D83).

Before WP7 a site may already have a hand-made field that means the same as one of ours, for
example an "Asset" link on HD Ticket. For each of our WP7 link fields this looks at the
Custom Fields on the same doctype that frappe_ticktix did not make:

- **One clear match** (same type, same linked doctype, and its name or label speaks of the same
  thing): its values are copied into ours where ours is empty, the old field is hidden (never
  deleted) and its row leaves the Default HD Ticket Template (ours is added by WP7's set-up).
- **Not clear** (more than one match, or a field about the same thing that links elsewhere, such
  as a "Site" link to Location): nothing changes; it is listed for the team.

Both lists go into one Error Log entry titled "WP7 field check". Nothing found, nothing logged.
"""

from __future__ import annotations

import frappe

TITLE = "WP7 field check"
LAYOUT = ("Section Break", "Column Break", "Tab Break", "HTML", "Heading", "Button", "Fold")

# our WP7 link fields: (doctype, fieldname, field type, linked doctype, words that mean the same)
OURS = (
    ("HD Ticket", "work_site", "Link", "Work Site", ("site",)),
    ("HD Ticket", "asset", "Link", "Asset", ("asset",)),
    ("HD Ticket", "about_employee", "Link", "Employee", ("employee", "staff", "complaint", "guard")),
    ("Asset", "ticktix_work_site", "Link", "Work Site", ("site",)),
    ("Asset", "ticktix_amc_contract", "Link", "Contract", ("amc", "maintenance")),
    ("Contract", "ticktix_work_site", "Link", "Work Site", ("site",)),
    ("Shift Assignment", "ticktix_work_site", "Link", "Work Site", ("site",)),
)


def _ours(doctype: str) -> set[str]:
    """Every field frappe_ticktix defines on the doctype (ours are never candidates)."""
    import importlib
    import pkgutil

    from frappe_ticktix.custom import custom_field

    names = {fieldname for dt, fieldname, *_ in OURS if dt == doctype}
    for module in pkgutil.iter_modules(custom_field.__path__):
        mod = importlib.import_module(f"{custom_field.__name__}.{module.name}")
        for attr in dir(mod):
            if attr.startswith("get_") and attr.endswith("custom_fields"):
                try:
                    names |= {f["fieldname"] for f in getattr(mod, attr)().get(doctype, [])}
                except Exception:
                    pass
    return names


def _hand_made(doctype: str) -> list[dict]:
    ours = _ours(doctype)
    return [f for f in frappe.get_all("Custom Field", filters={"dt": doctype},
                                       fields=["name", "fieldname", "label", "fieldtype", "options", "hidden"])
            if f.fieldname not in ours and not f.fieldname.startswith("ticktix_") and f.fieldtype not in LAYOUT]


def _speaks_of(field: dict, words: tuple[str, ...]) -> bool:
    text = f"{field.fieldname} {field.label or ''}".lower()
    return any(w in text for w in words)


def _ensure_ours(doctype: str) -> None:
    from frappe_ticktix.custom.custom_field import asset, contract, hd_ticket, shift_assignment

    {"HD Ticket": hd_ticket, "Asset": asset, "Contract": contract,
     "Shift Assignment": shift_assignment}[doctype].create_custom_fields()


def _merge(doctype: str, theirs: dict, ours: str, label: str) -> int:
    _ensure_ours(doctype)
    if not frappe.db.has_column(doctype, ours) or not frappe.db.has_column(doctype, theirs.fieldname):
        return 0
    table, a, b = f"`tab{doctype}`", f"`{ours}`", f"`{theirs.fieldname}`"
    count = frappe.db.sql(f"select count(*) from {table} where coalesce({a}, '') = '' and coalesce({b}, '') != ''")[0][0]
    frappe.db.sql(f"update {table} set {a} = {b} where coalesce({a}, '') = '' and coalesce({b}, '') != ''")
    frappe.db.set_value("Custom Field", theirs.name, {
        "hidden": 1, "description": f"Replaced by {label} (frappe_ticktix, D83). Its values were copied there."})
    if doctype == "HD Ticket" and frappe.db.exists("DocType", "HD Ticket Template Field"):
        frappe.db.delete("HD Ticket Template Field", {"parenttype": "HD Ticket Template", "parent": "Default",
                                                      "fieldname": theirs.fieldname})
    frappe.clear_cache(doctype=doctype)
    return count


def check() -> dict[str, list[str]]:
    """Run the check; returns what was merged and what the team should look at."""
    merged, review = [], []
    for doctype, ours, fieldtype, target, words in OURS:
        if not frappe.db.exists("DocType", doctype) or not frappe.db.exists("DocType", target):
            continue
        about = [f for f in _hand_made(doctype) if _speaks_of(f, words)]
        same = [f for f in about if f.fieldtype == fieldtype and f.options == target and not f.hidden]
        label = f"{doctype}.{ours}"
        if len(same) == 1:
            rows = _merge(doctype, same[0], ours, label)
            merged.append(f"{doctype}.{same[0].fieldname} -> {label}: {rows} values copied; old field hidden")
            about = [f for f in about if f.name != same[0].name]
        elif len(same) > 1:
            review.append(f"{label}: more than one hand-made match ({', '.join(f.fieldname for f in same)}); none copied")
            about = [f for f in about if f not in same]
        for f in about:
            if f.hidden:
                continue
            what = f"{f.fieldtype} to {f.options}" if f.options else f.fieldtype
            review.append(f"{doctype}.{f.fieldname} ({f.label}, {what}) may mean the same as {label}; left as it is")
    return {"merged": merged, "review": sorted(set(review))}


def execute():
    result = check()
    if result["merged"] or result["review"]:
        lines = ["Copied into our fields:", *(result["merged"] or ["(none)"]), "",
                 "For the team to look at (nothing changed):", *(result["review"] or ["(none)"])]
        frappe.log_error(title=TITLE, message="\n".join(lines))
