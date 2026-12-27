"""
Layer 1: what a client can see on their menus (D19).

The decision this implements, from the navigation document of 5 December 2026:

* a **product the client has not bought** is hidden everywhere — apps screen, desktop,
  sidebar and search;
* a **higher-tier feature of a product they have bought** is shown **locked, to client
  administrators only**, and hidden from everyone else, because only an administrator can
  do anything about it;
* access is decided **per sidebar item and per doctype, never per Frappe app**.

That last line is the whole point, and it is why the first build was wrong. A Frappe app is
not one of our products. ERPNext carries Asset Management, the quoted ERP modules and
Manufacturing, so blocking "ERPNext" for a client who bought only assets takes their assets
away with it: ``get_desktop_icons`` keeps a child icon only while its parent label survives
(``frappe/desk/doctype/desktop_icon/desktop_icon.py``), and the Assets icon is a child of the
ERPNext app icon. An app's icon stays while **any** product inside it is bought.

**None of this is a gate.** Frappe says so itself about the mechanism underneath —
``is_module_visible`` is "navigation reach only… never a security boundary"
(``frappe/utils/modules.py``) — and the requirements say a feature that is off must be
genuinely unavailable, not merely hidden (BR-5). Everything here is about not walking a
client into a wall. The walls are layers 2 to 5: the request guard, the write guard, the
document permission and the query condition, none of which this file can weaken.

Navigation document §2, §6. Technical notes §5 layer 5.
"""

from __future__ import annotations

from typing import Any

import frappe

from frappe_ticktix.plugins.entitlements import cache, checks, registry
from frappe_ticktix.plugins.entitlements.guards import frontend

# --------------------------------------------------------------------------------------
# D19: the three states a thing can be in
# --------------------------------------------------------------------------------------

#: In the plan. Shown and it opens.
VISIBLE = "visible"
#: Not in the plan, but it belongs to something the client has. Shown to administrators with
#: a lock, which opens M2 and an upgrade route; hidden from everyone else.
LOCKED = "locked"
#: Not shown at all.
HIDDEN = "hidden"


def visibility(key: str, *, is_admin: bool | None = None) -> str:
    """What this user should see of ``key``, under D19.

    Worked out from the plan rather than stored per feature, so it stays right as a client
    buys and drops products. The rule reads as the decision does:

    * on → :data:`VISIBLE`;
    * closed for everyone, or ours alone → :data:`HIDDEN`, for administrators too. There is
      no tier that has it, so a lock would be an invitation to buy something that does not
      exist (D9, D18);
    * off, in a product they have not bought → :data:`HIDDEN`. They are not a customer of
      that product and should not be shown its furniture;
    * off, in a product they do have → :data:`LOCKED` for an administrator, :data:`HIDDEN`
      for everyone else.

    A key outside the six sellable products — ``platform``, ``custom``, ``ops`` — is never
    "a product not bought": it is a tier of what everyone has, so it locks rather than
    hides.
    """
    feature = registry.FEATURES_BY_KEY.get(key)
    if feature is None:
        # Not ours to hide. An unplaced key gates nothing, so it must not take a menu item
        # away either (BRL-14).
        return VISIBLE

    if checks.has_feature(key):
        return VISIBLE

    if feature.staff_only or feature.not_published:
        return HIDDEN

    if is_admin is None:
        is_admin = _is_admin()

    if not is_admin:
        return HIDDEN

    if _is_unsold_product(feature.product):
        return HIDDEN

    return LOCKED


def _is_unsold_product(product: str) -> bool:
    """True when ``product`` is one we sell and this client has not bought it."""
    if product not in registry.PRODUCTS_BY_CODE:
        return False
    return product not in (checks.get_plan().products or {})


def _is_admin() -> bool:
    cached = cache.get("nav_is_admin")
    if cached is not cache.MISSING:
        return cached
    result = checks.is_staff() or "System Manager" in frappe.get_roles()
    return cache.set("nav_is_admin", result)


def _worst(states: list[str]) -> str:
    """The state a thing takes from the keys that cover it.

    Any key on makes it visible, because a screen that does one thing out of three is still
    worth opening. Failing that a lock beats a hide, so an administrator is told something
    exists rather than left wondering.
    """
    if not states or VISIBLE in states:
        return VISIBLE
    if LOCKED in states:
        return LOCKED
    return HIDDEN


# --------------------------------------------------------------------------------------
# What covers a sidebar
# --------------------------------------------------------------------------------------

#: Sidebars whose module name says nothing about what they are, so the keys are named here.
#:
#: Most sidebars need no entry: ERPNext names its modules after our products closely enough
#: that the module index already covers Selling, Buying, Stock, Accounts, Projects, Quality
#: and Manufacturing. HRMS does not, because our HR tiers cut across its modules rather than
#: along them — Payroll is a tier, "Shift and Attendance" is partly Free and partly
#: Workforce — so its features are placed per doctype and the sidebars are named here
#: instead (navigation document §3.2).
#:
#: Frappe's own sidebars are here where a customisation right governs them (§3.5); the rest
#: are covered by the administrators-only rule below.
SIDEBAR_KEYS: dict[str, tuple[str, ...]] = {
    # HR and Payroll (§3.2). The sidebar opens if the tier owns anything on it; the items
    # inside it are still decided one at a time.
    "HR Setup": ("hr.core",),
    "Leaves": ("hr.core",),
    "Shift & Attendance": ("hr.core", "hr.shift_roster"),
    "Payroll": ("payroll.core",),
    "Tax & Benefits": ("payroll.core", "payroll.statutory"),
    "India Payroll": ("payroll.statutory",),
    "Expenses": ("hr.expenses",),
    "Performance": ("hr.performance",),
    "Recruitment": ("hr.recruitment",),
    "Tenure": ("hr.lifecycle",),
    # Frappe's own, governed by the customisation ladder (D15, §3.5).
    "Build": ("custom.configure",),
    "Workflow": ("custom.build",),
    "Automation": ("custom.build",),
    "Integrations": ("platform.integrations",),
}

#: The app whose sidebars only a client administrator sees (§3.5): "Default for ordinary
#: users: the Framework app icon is hidden". An ordinary user has no business in Users,
#: Build, Data, Email, Integrations or System, and the test matrix says so outright.
FRAMEWORK_APP = "frappe"

#: Sidebars that are an app's shared plumbing rather than one of our products: ERPNext's
#: "Setup" holds Company, Fiscal Year and ERPNext Settings, which §4 lists as needed by
#: everything.
#:
#: They follow the rest of their app instead of standing on their own. Without this, a
#: client who bought only HR kept the ERPNext icon on their apps screen — nothing they had
#: bought was in it, but its Setup sidebar was enough to make it look occupied, and the
#: test matrix says that icon must not be there.
SHARED_SIDEBARS = frozenset({"Setup"})


def sidebar_state(sidebar: dict[str, Any], name: str) -> str:
    """The D19 state of a whole sidebar, used as the fallback for items on it.

    Looked for in three places, most specific first: the name it is listed under here, the
    workspaces it resolves to, and its module. A sidebar none of those place is not ours and
    stays (BRL-14).
    """
    if sidebar.get("app") == FRAMEWORK_APP and not _is_admin():
        return HIDDEN

    if name in SHARED_SIDEBARS:
        return VISIBLE if _app_has_a_product(sidebar.get("app")) else HIDDEN

    keys: tuple[str, ...] = SIDEBAR_KEYS.get(name, ())

    if not keys:
        for workspace in sidebar.get("workspaces") or ():
            keys = registry.WORKSPACE_KEYS.get(workspace) or frontend.WORKSPACE_FEATURES.get(
                workspace, ()
            )
            if keys:
                break

    if not keys:
        keys = registry.MODULE_KEYS.get(sidebar.get("module") or name, ())

    if not keys:
        return VISIBLE

    return _worst([visibility(key) for key in keys])


# --------------------------------------------------------------------------------------
# What covers a sidebar item
# --------------------------------------------------------------------------------------


def item_state(
    item: dict[str, Any], module: str | None = None, fallback: str = VISIBLE
) -> str:
    """The D19 state of one sidebar item.

    Read from the item's own ``link_type`` and ``link_to`` rather than from a list of item
    labels kept by hand. Frappe builds every sidebar item as a link to a doctype, a report,
    a page, a dashboard or a workspace, so the thing it points at is already the thing the
    registry knows about. A hand-written list would have to be revisited every time an
    upstream release adds an item; this does not, which is what BRL-14 asks for.
    """
    link_type = (item.get("link_type") or "").lower()
    link_to = item.get("link_to")

    # A plain URL, or a link type a later release adds. Nothing to resolve, so it goes with
    # the sidebar it is on. Letting these through unexamined is what kept Recruitment and
    # Shift & Attendance standing for a client who had bought only Asset Management: two
    # bare URLs apiece were enough to make the sidebar look occupied.
    if not link_to:
        return fallback

    if link_type == "doctype":
        return _state_for_doctype(link_to, sidebar_module=module, fallback=fallback)

    if link_type == "report":
        return _state_for_report(link_to, sidebar_module=module, fallback=fallback)

    if link_type == "page":
        keys = registry.PAGE_KEYS.get(link_to)
        return _worst([visibility(key) for key in keys]) if keys else fallback

    if link_type == "workspace":
        return _state_for_workspace(link_to, module, fallback=fallback)

    # A dashboard or a chart: Frappe's "Selling" dashboard is a Dashboard record, not the
    # Selling doctype, so looking it up as one found nothing and left the whole Selling
    # sidebar standing.
    return fallback


def _state_for_doctype(
    doctype: str, sidebar_module: str | None = None, fallback: str = VISIBLE, *, kept_open: bool = True
) -> str:
    """The state of a doctype, in the place the user is meeting it.

    Its own placement decides first. Where the registry has placed nothing, the sidebar it
    is sitting on does, and that fallback is the difference between this working and not:
    ERPNext keeps ``Customer Group``, ``Territory`` and ``Sales Person`` in its **Setup**
    module while showing them on the **Selling** sidebar. Judged by their own module they
    are unplaced, so they stayed, and three stray links kept the whole Selling sidebar
    standing for a client who had bought only Asset Management.

    A link on the Selling sidebar is Selling navigation whatever module the doctype is
    filed under. This changes nothing about whether the record can be *reached*: the gates
    in layers 2 to 5 use the doctype's own placement, so a shared setup record stays
    openable, and it still appears on any sidebar that survives.
    """
    keys = registry.keys_for_navigation(doctype, _module_of(doctype))
    if not keys and sidebar_module:
        keys = registry.MODULE_KEYS.get(sidebar_module, ())
    if not keys:
        return fallback
    state = _worst([visibility(key) for key in keys])
    if state == LOCKED and kept_open:
        # D69: the admin opens the records already there, read-only, from the locked item
        from frappe_ticktix.plugins.entitlements.guards import kept_records

        if kept_records.readable(doctype, _module_of(doctype)):
            return VISIBLE
    return state


def _state_for_report(
    report: str, sidebar_module: str | None = None, fallback: str = VISIBLE
) -> str:
    """A report follows the doctype it reports on, which is where its data lives.

    Unless it has been placed by name, which is for the reports that read something more
    open than they are: ``Audit System Hooks`` reports on ``Property Setter`` but §3.5 keeps
    the report itself to Ticktix staff.
    """
    if report in registry.REPORT_KEYS:
        return _worst([visibility(key) for key in registry.REPORT_KEYS[report]])

    reference = _report_doctype(report)
    if not reference:
        return fallback
    # D69 keeps the records readable, not the feature's reports: a report on them stays
    # locked (browser check, 14 Dec 2026: Salary Register showed no lock on HR Starter).
    return _state_for_doctype(reference, sidebar_module=sidebar_module, fallback=fallback, kept_open=False)


def _state_for_workspace(
    workspace: str, module: str | None = None, fallback: str = VISIBLE
) -> str:
    keys = registry.WORKSPACE_KEYS.get(workspace) or frontend.WORKSPACE_FEATURES.get(workspace)
    if keys:
        return _worst([visibility(key) for key in keys])
    if module and module in registry.MODULE_KEYS:
        return _worst([visibility(key) for key in registry.MODULE_KEYS[module]])
    return fallback


def _module_of(doctype: str) -> str | None:
    cache_key = f"module:{doctype}"
    cached = cache.get(cache_key)
    if cached is not cache.MISSING:
        return cached or None
    try:
        module = frappe.get_meta(doctype).module
    except Exception:
        module = ""
    return cache.set(cache_key, module or "") or None


def _report_doctype(report: str) -> str | None:
    cache_key = f"report_ref:{report}"
    cached = cache.get(cache_key)
    if cached is not cache.MISSING:
        return cached or None
    try:
        reference = frappe.get_cached_value("Report", report, "ref_doctype")
    except Exception:
        reference = ""
    return cache.set(cache_key, reference or "") or None


# --------------------------------------------------------------------------------------
# Pruning the boot payload
# --------------------------------------------------------------------------------------

#: Link types that are furniture rather than a destination: a sidebar's own "Home" entry and
#: its section headings. They are kept while anything below them is kept, and go when the
#: sidebar goes, so they are not counted when deciding whether a sidebar still has content.
FURNITURE = ("spacer", "section break", "card break")


def prune(bootinfo) -> None:
    """Take out of the boot payload everything this user should not see (D19).

    Called from ``extend_bootinfo``, which runs **after** Frappe has built the sidebars and
    the desktop icons (``frappe/sessions.py`` then ``frappe/boot.py``), so what we prune here
    is the finished lists. That ordering is why the icons are pruned separately below
    instead of being left to follow the sidebars: by the time we run, they have already been
    worked out from the unpruned ones.
    """
    if checks.enforcement_suspended():
        return

    locked: list[str] = []
    kept_sidebars = _prune_sidebars(bootinfo, locked)
    _prune_desktop_icons(bootinfo, kept_sidebars)
    _prune_app_data(bootinfo, kept_sidebars)
    _seed_the_apps_list()
    _prune_search(bootinfo)
    _prune_create(bootinfo)

    # What the desk draws a padlock on. Told to the front end rather than worked out there,
    # so the desk and the mobile app cannot disagree about it (BR-16). An item left looking
    # ordinary is an administrator clicking it and meeting a refusal, which is the wall D19
    # exists to stop them walking into.
    entitlements = bootinfo.get("ticktix_entitlements")
    if isinstance(entitlements, dict):
        entitlements["locked_items"] = sorted(set(locked))


def _prune_sidebars(bootinfo, locked: list[str]) -> set[str]:
    """Drop gated items, mark locked ones, and drop a sidebar left with nothing.

    Returns the modules whose sidebars survived, which is what the icons and the apps screen
    are then decided from.
    """
    sidebars = bootinfo.get("module_sidebars")
    if not isinstance(sidebars, dict):
        return set()

    kept: set[str] = set()

    for name, sidebar in list(sidebars.items()):
        if not isinstance(sidebar, dict):
            continue

        module = sidebar.get("module") or name

        # What the sidebar as a whole is worth, which every item on it that cannot be
        # resolved on its own then inherits.
        whole = sidebar_state(sidebar, name)
        if whole == HIDDEN:
            del sidebars[name]
            continue

        items = sidebar.get("items")
        if not isinstance(items, list):
            kept.add(module)
            continue

        surviving = []
        real_content = False

        for item in items:
            if not isinstance(item, dict):
                surviving.append(item)
                continue

            if (item.get("type") or "").lower() in FURNITURE:
                surviving.append(item)
                continue

            state = item_state(item, module, fallback=whole)
            if state == HIDDEN:
                continue

            if state == LOCKED:
                # Shown, with a lock. Clicking it meets M2 from the request guard, which is
                # the message that names the plan and offers the route (BR-5.5). The lock is
                # a hint, not the refusal.
                #
                # The flag on the item is what the desk draws from. The summary below is for a
                # front end with no render of ours to hook, such as the mobile app, and it
                # only takes items that name something: an item with no ``link_to`` is a bare
                # URL, and ``str(None)`` put a literal "None" in the list every client was
                # sent.
                item = {**item, "ticktix_locked": 1}
                if item.get("link_to"):
                    locked.append(item["link_to"])

            surviving.append(item)
            if (item.get("link_type") or "").lower() != "workspace":
                real_content = True

        if not real_content:
            # Nothing left but the sidebar's own Home link and its headings. Showing that is
            # how a client ends up opening an empty screen.
            del sidebars[name]
            continue

        sidebar["items"] = surviving
        kept.add(module)

    return kept


def _prune_desktop_icons(bootinfo, kept_sidebars: set[str]) -> None:
    """Drop icons whose sidebar has gone, then tidy up the parents.

    Two passes, in this order, because the parent rule runs both ways:

    * an **app or folder** icon stays while any child of it stays. This is the Assets case:
      ERPNext's icon must survive for a client who bought only assets, because the Assets
      icon hangs off it;
    * a **child** icon goes when its parent has gone, which is Frappe's own rule
      (``permitted_parent_labels``) and would otherwise leave an orphan the desk cannot
      place.
    """
    icons = bootinfo.get("desktop_icons")
    if not isinstance(icons, list):
        return

    containers, children = [], []
    for icon in icons:
        if not isinstance(icon, dict):
            continue
        if (icon.get("icon_type") or "") in ("App", "Folder"):
            containers.append(icon)
        else:
            children.append(icon)

    kept_children = [icon for icon in children if _icon_survives(icon, kept_sidebars)]

    # An app or folder is worth showing while something inside it is.
    parents_with_content = {icon.get("parent_icon") for icon in kept_children}
    kept_containers = [
        icon
        for icon in containers
        if icon.get("label") in parents_with_content or not _container_is_empty(icon, icons)
    ]

    kept_labels = {icon.get("label") for icon in kept_containers}
    kept = [
        icon
        for icon in kept_containers + kept_children
        if not icon.get("parent_icon") or icon.get("parent_icon") in kept_labels
    ]

    kept.sort(key=lambda icon: icon.get("idx") or 0)
    bootinfo.desktop_icons = kept


def _container_is_empty(container: dict, icons: list) -> bool:
    """True when an app or folder icon had children to begin with.

    A container that never had any is a link in its own right — Helpdesk and CRM are their
    own front ends — so it is judged on its own, not on children it does not have.
    """
    label = container.get("label")
    return any(
        isinstance(icon, dict) and icon.get("parent_icon") == label for icon in icons
    )


def _icon_survives(icon: dict, kept_sidebars: set[str]) -> bool:
    module = icon.get("module") or icon.get("link_to") or icon.get("label")
    if module in kept_sidebars:
        return True
    # An icon that points at no module of ours is not ours to remove.
    return module not in _all_gated_modules()


def _all_gated_modules() -> frozenset[str]:
    cached = cache.get("nav_gated_modules")
    if cached is not cache.MISSING:
        return cached
    modules = frozenset(registry.MODULE_KEYS) | frozenset(frontend.WORKSPACE_FEATURES)
    return cache.set("nav_gated_modules", modules)


def _prune_app_data(bootinfo, kept_sidebars: set[str]) -> None:
    """Drop an app from the rail whose every sidebar has gone.

    Decided from what survived, never from the app's name, which is the rule that keeps
    ERPNext on the rail for an assets-only client.

    ``app_data`` is the rail, and it is ours to prune. Do not confuse it with ``apps_data``,
    which is a different key holding the apps screen's list: ``frappe/sessions.py`` sets
    that one **after** the ``extend_bootinfo`` hooks and from its own direct import, so
    anything we did to it here would be overwritten and the override would not apply either.
    The apps screen is held instead by :func:`get_apps`, which Frappe does call through the
    override. What is left reading the unpruned ``apps_data`` is Frappe's two promotional
    banners for its own CRM and Helpdesk (``ui/sidebar/sidebar.js``), which carry no access.
    """
    app_data = bootinfo.get("app_data")
    if not isinstance(app_data, list):
        return

    kept = []
    for app in app_data:
        if not isinstance(app, dict):
            continue
        dock = app.get("dock")
        if not isinstance(dock, list) or not dock:
            kept.append(app)
            continue

        surviving = [
            entry
            for entry in dock
            if not isinstance(entry, dict)
            or (entry.get("module") or entry.get("name")) in kept_sidebars
            or (entry.get("module") or entry.get("name")) not in _all_gated_modules()
        ]
        if not surviving:
            continue

        app["dock"] = surviving
        kept.append(app)

    bootinfo.app_data = kept


def _seed_the_apps_list() -> None:
    """Make the rest of this boot agree with the apps screen.

    ``frappe/sessions.py`` sets ``bootinfo["apps_data"]`` and ``default_path`` **after** the
    ``extend_bootinfo`` hooks, from a module-level ``from frappe.apps import get_apps``. So
    neither pruning that key here nor the whitelisted override reaches them, and three things
    read the result. Two are cosmetic — the apps list the boot carries, and Frappe's own
    promotional banners for its CRM and Helpdesk. One is not: ``get_default_path()`` decides
    where a user lands, so an app the client has nothing in could be where they open.

    Rather than patch anything, this seeds the memo those calls share. ``get_apps`` is
    ``@request_cache``d (``frappe/utils/caching.py``): the cache lives on
    ``frappe.local.request_cache``, keyed on the function that decorator was handed and then,
    for a call with no arguments, on ``()``. We run inside the same request, so every later
    call in it reads what we put there, and nothing outlives the request.

    The key is found by walking ``__wrapped__`` rather than assuming a depth. ``get_apps``
    carries two decorators and ``frappe.whitelist`` turned out to wrap as well, so the key is
    two layers down, not one — and writing to the wrong layer fails silently, which is how
    the first attempt at this looked like it worked. Overwriting whichever layers the memo
    actually holds keeps it right if that stack is ever reordered.

    Fails open in every direction: no cache, no entry, or any error, and the boot keeps
    Frappe's own answer. The apps screen itself does not depend on this — that is
    :func:`get_apps`, which Frappe calls through the override.
    """
    from frappe import apps as frappe_apps

    memo = getattr(frappe.local, "request_cache", None)
    if memo is None:
        return

    try:
        # Asked for first, so the memo holds an entry to overwrite.
        allowed = [app for app in frappe_apps.get_apps() if app_has_content(app.get("name"))]

        seeded = False
        layer = frappe_apps.get_apps
        while layer is not None:
            if layer in memo and () in memo[layer]:
                memo[layer][()] = allowed
                seeded = True
            layer = getattr(layer, "__wrapped__", None)

        if not seeded:
            frappe.log_error(
                "frappe.apps.get_apps is no longer memoised per request, so the boot payload's "
                "apps list and default_path are Frappe's unpruned ones. The apps screen is "
                "unaffected. See navigation.py, _seed_the_apps_list.",
                "Entitlements: apps list not seeded",
            )
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: apps list seeding failed")


def _prune_search(bootinfo) -> None:
    """Take gated doctypes out of the search bar.

    ``can_read`` is what the awesome bar offers, so a doctype left in it is a client typing
    "salary" and being shown a door that will not open. Locked items stay for an
    administrator, for the same reason they stay on the sidebar.
    """
    user = bootinfo.get("user")
    if not isinstance(user, dict):
        return

    can_read = user.get("can_read")
    if not isinstance(can_read, list):
        return

    user["can_read"] = [
        doctype for doctype in can_read if _state_for_doctype(doctype) != HIDDEN
    ]


def _prune_create(bootinfo) -> None:
    """Take doctypes the plan does not let anyone create out of ``can_create``.

    The desk draws "Add" and "New" from it. A doctype whose records are kept readable under
    D69 still had them, which led only to M1 (browser check, 14 Dec 2026). A supporting
    record the plan gives (``records.SUPPORT``) is left to its own rules.
    """
    from frappe_ticktix.plugins.entitlements.guards import records

    user = bootinfo.get("user")
    if not isinstance(user, dict) or not isinstance(user.get("can_create"), list):
        return

    def creatable(doctype: str) -> bool:
        keys = registry.keys_for_doctype(doctype, _module_of(doctype))
        if not keys or any(checks.has_feature(key) for key in keys):
            return True
        return records.has_primary(doctype) or records.support_for(doctype) is not None

    user["can_create"] = [doctype for doctype in user["can_create"] if creatable(doctype)]


# --------------------------------------------------------------------------------------
# Pruning a workspace page
# --------------------------------------------------------------------------------------

#: Where each kind of workspace widget names the thing it points at, in the payload
#: ``frappe.desk.desktop.get_desktop_page`` returns. ``custom_blocks`` is left out because
#: it points at a block of HTML, which we do not place; ``onboardings`` is handled on its
#: own in :func:`prune_workspace_page`, because it is all-or-nothing rather than per tile.
WIDGET_TARGET = {
    "shortcuts": ("type", "link_to"),
    "quick_lists": (None, "document_type"),
    "charts": ("Dashboard Chart", "chart_name"),
    "number_cards": ("Number Card", "number_card_name"),
}


@frappe.whitelist()
def get_desktop_page(page: str) -> dict[str, Any]:
    """``frappe.desk.desktop.get_desktop_page``, pruned to what this client may see.

    The sidebar is not the whole of navigation. A workspace *page* carries its own
    shortcuts, link cards, charts, number cards and quick lists, and Frappe builds those
    from the workspace record without any idea of what the client bought. So a sidebar the
    plan includes can open onto tiles pointing at features it does not — **Shift &
    Attendance** on HR Professional opens onto a **Shift Request** shortcut, and Shift
    Request is Workforce-only.

    D19 settles what to do with each tile by the same rule as a sidebar item: hidden for
    everyone where the product was never bought or the user is not an admin, and marked
    locked for a client admin looking at a higher tier of something they do have.

    This is navigation only. Taking a tile off a page does not stop the record being
    reached, and leaving one on does not grant anything: layers 2 to 5 decide that.
    """
    from frappe.desk.desktop import get_desktop_page as _frappe_get_desktop_page

    content = _frappe_get_desktop_page(page)

    try:
        if checks.enforcement_suspended() or checks.is_staff():
            return content
        return prune_workspace_page(content)
    except Exception:
        # A workspace the client is entitled to must still open. Report it and show the
        # page whole; the gates behind it are untouched.
        frappe.log_error(frappe.get_traceback(), "Entitlements: workspace page failed")
        return content


def prune_workspace_page(content: dict[str, Any]) -> dict[str, Any]:
    """Take the tiles this user should not see off a workspace page (D19)."""
    if not isinstance(content, dict):
        return content

    is_admin = _is_admin()

    for widget in WIDGET_TARGET:
        container = content.get(widget)
        if isinstance(container, dict):
            container["items"] = _keep_tiles(container.get("items") or [], widget, is_admin)

    # Link cards: a card is a heading over a list of links, so it goes when the last link
    # under it goes. Frappe already drops a card whose links the roles hide; this drops one
    # whose links the plan hides, for the same reason — an empty heading is worse than none.
    cards = content.get("cards")
    if isinstance(cards, dict):
        kept = []
        for card in cards.get("items") or []:
            links = _keep_tiles(card.get("links") or [], "cards", is_admin)
            if links:
                card["links"] = links
                kept.append(card)
        cards["items"] = kept

    # Onboarding blocks. ``Module Onboarding`` is staff-only (§3.5), and the onboarding
    # widget fetches the record by name before it can draw anything — so leaving the block
    # in the payload is a refusal dialog over a workspace the client is entitled to, which
    # is the whole of what D19 line 50 forbids. Nothing is withheld by taking it out: a
    # client was never going to see the steps behind it.
    onboardings = content.get("onboardings")
    if isinstance(onboardings, dict) and _state_for_doctype("Module Onboarding") == HIDDEN:
        onboardings["items"] = []

    return content


def _keep_tiles(items: list, widget: str, is_admin: bool) -> list:
    kept = []
    for item in items:
        # Charts and number cards come back as child documents rather than dicts, and a
        # document drops any attribute that is not one of its fields on the way out. Taking
        # the dict here is what the client would have been sent anyway, and it holds a mark.
        #
        # Asked with ``hasattr``, which is no use here: Frappe's ``_dict`` answers every
        # attribute with ``dict.get``, so ``hasattr`` is true for anything and the shortcut
        # dicts came back as ``None``.
        as_dict = getattr(item, "as_dict", None)
        if callable(as_dict):
            item = as_dict()

        state = _tile_state(item, widget, is_admin)
        if state == HIDDEN:
            continue
        if state == LOCKED:
            item["ticktix_locked"] = 1
        kept.append(item)
    return kept


def _tile_state(item: dict[str, Any], widget: str, is_admin: bool) -> str:
    """The D19 state of one workspace tile."""
    if widget == "cards":
        return item_state(item)

    kind, field = WIDGET_TARGET[widget]
    target = item.get(field)
    if not target:
        return VISIBLE

    if widget == "shortcuts":
        return item_state({"link_type": item.get(kind), "link_to": target})

    if widget == "quick_lists":
        return _state_for_doctype(target)

    # A chart or a number card: what it is about is the doctype it reads, which is on the
    # record it names, not on the tile.
    doctype = _reporting_doctype(kind, target)
    return _state_for_doctype(doctype) if doctype else VISIBLE


def _reporting_doctype(doctype: str, name: str) -> str | None:
    """The ``document_type`` a Dashboard Chart or Number Card reads, cached per request."""
    cache_key = f"reports_on:{doctype}:{name}"
    cached = cache.get(cache_key)
    if cached is not cache.MISSING:
        return cached or None
    try:
        reads = frappe.get_cached_value(doctype, name, "document_type")
    except Exception:
        reads = ""
    return cache.set(cache_key, reads or "") or None


# --------------------------------------------------------------------------------------
# The apps screen
# --------------------------------------------------------------------------------------


@frappe.whitelist()
def get_apps() -> list[dict[str, Any]]:
    """``frappe.apps.get_apps``, with the apps this client has nothing in taken out.

    Whitelisted, and it has to be: Frappe looks the override up and then calls
    ``is_whitelisted`` on it like any other endpoint (``frappe/__init__.py``). Without the
    decorator every desk page answered "Function … is not whitelisted" in a dialog, because
    the app switcher asks for this list on each page load.

    Overridden rather than hooked, because Frappe decides an app's place on the apps screen
    through that app's own ``has_permission``, and ERPNext's says yes to every desk user
    (``erpnext.check_app_permission``). We cannot reach it, and we should not want to: the
    question is not "may you use ERPNext" but "is anything you bought inside it".
    """
    from frappe.apps import get_apps as _frappe_get_apps

    apps = _frappe_get_apps()

    try:
        if checks.enforcement_suspended() or checks.is_staff():
            return apps
        from frappe_ticktix.plugins.limits.crm_access import can_open_crm

        return [
            app
            for app in apps
            if app_has_content(app.get("name"))
            # an ERP clerk with Sales User alone does not open the CRM (WP5 §6.2, D4)
            and (app.get("name") != "crm" or can_open_crm())
        ]
    except Exception:
        # The apps screen is how a client reaches their work. An error here must leave it
        # whole rather than empty.
        frappe.log_error(frappe.get_traceback(), "Entitlements: apps screen failed")
        return apps


def app_has_content(app: str | None) -> bool:
    """Whether anything this client bought lives inside ``app``.

    Answered from the sidebars that survive, which is the same rule the menus are pruned
    by, rather than from a second index of which keys sit in which app. One rule, so the
    apps screen and the sidebar cannot disagree — and it is the rule the decision states:
    ERPNext shows if **any** ERPNext-hosted product is bought.
    """
    if not app:
        return False

    sidebars = _sidebars_by_app().get(app)
    if not sidebars:
        # An app with no desk sidebar of its own — Helpdesk and CRM are their own front
        # ends — is not ours to take off the screen from here. They answer through their
        # own app-permission functions (navigation document §3.3).
        return True

    return _app_has_a_product(app)


def _app_has_a_product(app: str | None) -> bool:
    """Whether any sidebar of ``app`` that is a product of ours survives.

    Shared plumbing is left out of the count, which is what stops ERPNext's Setup sidebar
    keeping the ERPNext icon alive for a client who bought only HR.
    """
    if not app:
        return False

    return any(
        name not in SHARED_SIDEBARS and sidebar_state(sidebar, name) != HIDDEN
        for name, sidebar in _sidebars_by_app().get(app, ())
    )


def _sidebars_by_app() -> dict[str, list[tuple[str, dict]]]:
    cached = cache.get("nav_sidebars_by_app")
    if cached is not cache.MISSING:
        return cached

    by_app: dict[str, list[tuple[str, dict]]] = {}
    try:
        from frappe.boot import get_module_sidebars

        for name, sidebar in (get_module_sidebars() or {}).items():
            if isinstance(sidebar, dict) and sidebar.get("app"):
                by_app.setdefault(sidebar["app"], []).append((name, sidebar))
    except Exception:
        by_app = {}

    return cache.set("nav_sidebars_by_app", by_app)


# --------------------------------------------------------------------------------------
# Keeping the menus in step with the plan
# --------------------------------------------------------------------------------------


def clear_navigation_cache() -> None:
    """Throw away the cached menus for every user, so a plan change shows at once.

    Frappe caches the boot payload and the desktop icons per user, which means a client
    whose plan changed would keep seeing yesterday's menu until their session rolled over.
    Called when the plan materially changes and on "refresh now" (navigation document §6).
    """
    try:
        from frappe.desk.doctype.desktop_icon.desktop_icon import (
            clear_every_users_desktop_icons,
        )

        clear_every_users_desktop_icons()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Entitlements: clearing desktop icons failed")

    try:
        frappe.cache.delete_key("bootinfo")
    except Exception:
        pass
