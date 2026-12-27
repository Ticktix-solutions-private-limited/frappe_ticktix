"""
The BRL-14 upgrade check: find anything new that no plan has placed yet.

Every feature that is not assigned to a plan is off for every client, including features that
arrive in a future Frappe, ERPNext, HRMS, Helpdesk or CRM upgrade (BRL-14). That rule only
works if we notice the new arrivals, so this runs at migrate and reports what it finds.

It never changes anything. An unplaced doctype is already off, because no key covers it and
therefore no plan can include it. This tells us to go and place it.

Run it by hand with::

    bench --site <site> execute frappe_ticktix.plugins.entitlements.upgrade_check.report
"""

from __future__ import annotations

import json
import os

import frappe

from frappe_ticktix.plugins.entitlements import placement, registry


def find() -> dict[str, list]:
    """Return everything we ought to have placed against a feature key but have not."""
    upstream, stale = upstream_methods()
    return {
        "doctypes": registry.unplaced_doctypes(),
        "methods": unplaced_methods(),
        "broken": broken_references(),
        # D70: upstream whitelisted methods no rule places and the known list does not name
        "upstream": [{"method": m} for m in upstream],
        # D70: names on the known list that are now placed or gone. The list may only shrink,
        # so they are taken off it.
        "known_stale": [{"method": m} for m in stale],
    }


# --------------------------------------------------------------------------------------
# D70: upstream whitelisted methods
# --------------------------------------------------------------------------------------

KNOWN_FILE = os.path.join(os.path.dirname(__file__), "known_unplaced_methods.json")


def walk_whitelisted() -> list[str]:
    """Every whitelisted function of the walked apps that are installed, by dotted path.

    Importing a module registers its whitelisted functions, so every module is imported (test
    and patch modules left out).
    """
    import importlib
    import pkgutil

    installed = set(frappe.get_installed_apps())
    apps = [app for app in placement.WALKED_APPS if app in installed]
    for app in apps:
        try:
            package = importlib.import_module(app)
        except Exception:
            continue
        for info in pkgutil.walk_packages(package.__path__, app + ".", onerror=lambda _name: None):
            name = info.name
            if ".test" in name or ".patches" in name or name.endswith(".conftest"):
                continue
            try:
                importlib.import_module(name)
            except BaseException:
                continue
    names = {f"{f.__module__}.{f.__name__}" for f in frappe.whitelisted}
    return sorted(n for n in names if n.split(".")[0] in apps)


def known_unplaced() -> list[str]:
    try:
        with open(KNOWN_FILE) as handle:
            return json.load(handle)
    except FileNotFoundError:
        return []


def upstream_methods() -> tuple[list[str], list[str]]:
    """(new unplaced methods, known-list entries that are now placed or gone)."""
    walked = walk_whitelisted()
    unplaced = {m for m in walked if not placement.place(m).placed}
    known = set(known_unplaced())
    return sorted(unplaced - known), sorted(known - unplaced)


def write_known() -> int:
    """Freeze today's unplaced upstream methods as the known list (D70). Run by hand once on
    the pinned versions; afterwards the list is only ever made shorter."""
    walked = walk_whitelisted()
    unplaced = sorted(m for m in walked if not placement.place(m).placed)
    with open(KNOWN_FILE, "w") as handle:
        json.dump(unplaced, handle, indent=1)
        handle.write("\n")
    return len(unplaced)


def broken_references() -> list[dict[str, str]]:
    """Registry entries that point at something no longer there (WP2 §11).

    Only for apps that are installed: a CRM key on a site without CRM is not broken.
    """
    installed = set(frappe.get_installed_apps())
    broken = []

    def note(kind, name, key):
        broken.append({"kind": kind, "name": name, "key": key})

    for feature in registry.FEATURES:
        if feature.requires_app and feature.requires_app not in installed:
            continue
        for page in feature.pages:
            if not frappe.db.exists("Page", page):
                note("page", page, feature.key)
        for report in feature.reports:
            if not frappe.db.exists("Report", report):
                note("report", report, feature.key)
        for doctype, fieldname, _value in feature.settings:
            if not frappe.db.exists("DocType", doctype):
                note("settings doctype", doctype, feature.key)
            elif not frappe.get_meta(doctype).has_field(fieldname):
                note("settings field", f"{doctype}.{fieldname}", feature.key)
        for method in feature.methods:
            if method.split(".")[0] not in installed:
                continue
            if method.endswith(".*"):
                try:
                    frappe.get_module(method[:-2])
                except Exception:
                    note("method module", method, feature.key)
                continue
            try:
                frappe.get_attr(method)
            except Exception:
                note("method", method, feature.key)
    return broken


def unplaced_methods() -> list[dict[str, str]]:
    """Whitelisted methods this app exposes that no key covers.

    Our own endpoints are the ones we can be held to. An endpoint with no key is reachable by
    anyone who can sign in, which is right for some (the health check) and wrong for others,
    so the list is reported rather than guessed at.
    """
    try:
        exposed = frappe.get_hooks("override_whitelisted_methods") or {}
    except Exception:
        return []

    if not isinstance(exposed, dict):
        return []

    # get_hooks collapses each key to a list, so the last app wins but every value is a list.
    targets: set[str] = set()
    for value in exposed.values():
        for method in value if isinstance(value, list | tuple) else [value]:
            if isinstance(method, str) and method.startswith("frappe_ticktix."):
                targets.add(method)

    unplaced = [
        {"method": method}
        for method in targets
        if not registry.keys_for_method(method) and not _is_entitlement_machinery(method)
    ]
    return sorted(unplaced, key=lambda row: row["method"])


def _is_entitlement_machinery(method: str) -> bool:
    """True for the entitlement system's own endpoints, which are not gated features.

    These have to answer on any plan and in any state, because they are how a client learns
    what their plan is and why something is unavailable. Gating the Plan and Usage page
    behind a plan would be circular: a client whose account had lapsed could not find out
    that it had lapsed.

    The signed refresh endpoint is here for the same reason: it does not authenticate by
    login at all, it is how our ERP reaches the site, and a site that could not be refreshed
    could never be un-gated.
    """
    # limits (WP5) is part of the same machinery: the "choose what stays active" page has to
    # answer on a capped plan, and its CRM user-screen wrappers keep CRM's own checks.
    # WP7's WhatsApp guards are gates themselves: they answer False unless crm.whatsapp is on.
    return method.startswith((
        "frappe_ticktix.plugins.entitlements.",
        "frappe_ticktix.plugins.limits.",
        "frappe_ticktix.plugins.whatsapp.guards.",
    ))


def report() -> dict[str, list]:
    """Print the check's findings, and return them.

    Printed rather than raised: an upgrade must not be blocked by this, and whoever runs the
    upgrade is the person who needs to read it.
    """
    found = find()

    doctypes = found["doctypes"]
    methods = found["methods"]
    broken = found.get("broken") or []

    if broken:
        print(f"\nEntitlements: {len(broken)} registry entries point at something that is gone.\n")
        for row in broken:
            print(f"  {row['kind']:18s} {row['name']}  ({row['key']})")

    upstream = found.get("upstream") or []
    stale = found.get("known_stale") or []
    if upstream:
        print(f"\nEntitlements: {len(upstream)} upstream methods are new and placed by no rule (D70).")
        print("Place each against a key, or add a shared exception with its reason.\n")
        for row in upstream:
            print(f"  {row['method']}")
    if stale:
        print(f"\nEntitlements: {len(stale)} names on the known list are now placed or gone. "
              "Take them off known_unplaced_methods.json.\n")
        for row in stale:
            print(f"  {row['method']}")

    if not doctypes and not methods:
        if not (upstream or stale or broken):
            print("Entitlements: every doctype and endpoint is placed against a feature key.")
        return found

    if doctypes:
        print(f"\nEntitlements: {len(doctypes)} doctypes are not placed against a feature key.")
        print("They are off for every client until placed (BRL-14).\n")
        print(f"  {'app':16s} {'module':24s} doctype")
        print(f"  {'-' * 16} {'-' * 24} {'-' * 40}")
        for row in doctypes:
            print(f"  {row['app']:16s} {row['module']:24s} {row['doctype']}")

    if methods:
        print(f"\nEntitlements: {len(methods)} of our endpoints are not placed against a key.\n")
        for row in methods:
            print(f"  {row['method']}")

    print("")
    return found


def on_migrate() -> None:
    """Run the check after a migrate, and log anything unplaced.

    Logged as well as printed, because a migrate during a deployment has nobody watching the
    output.
    """
    placement.clear_cache()
    found = find()
    count = len(found["doctypes"]) + len(found["methods"]) + len(found["upstream"])
    if not count:
        return

    lines = [f"{r['app']} / {r['module']} / {r['doctype']}" for r in found["doctypes"]]
    lines += [r["method"] for r in found["methods"]]
    lines += [r["method"] for r in found["upstream"]]

    frappe.log_error(
        "These are off for every client until a feature key covers them (BRL-14):\n\n"
        + "\n".join(lines),
        f"Entitlements: {count} items are not placed against a feature key",
    )
