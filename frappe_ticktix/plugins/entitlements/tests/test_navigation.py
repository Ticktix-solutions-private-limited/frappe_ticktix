"""
D19: what a client can see on their menus.

This is the test matrix from §7 of the navigation document, run against the real boot
payload rather than a fixture, because the whole fault it was written for lived in the gap
between what we assumed Frappe's payload looked like and what it actually holds. Three of
the four bugs found while building this were of exactly that kind:

* Frappe's "Selling" dashboard is a ``Dashboard`` record, not the Selling doctype, so a
  dashboard link resolved to nothing and kept the Selling sidebar standing;
* ERPNext files ``Customer Group``, ``Territory`` and ``Sales Person`` under its **Setup**
  module while showing them on the **Selling** sidebar, so three stray links did the same;
* ERPNext's shared Setup sidebar kept the ERPNext icon on the apps screen for a client who
  had bought only HR.

None of those would have shown up against a payload we wrote ourselves.
"""

from __future__ import annotations

import copy

import frappe
from frappe.tests import UnitTestCase

from frappe_ticktix.plugins.entitlements import registry
from frappe_ticktix.plugins.entitlements.guards import navigation
from frappe_ticktix.plugins.entitlements.tests import helpers

#: ERPNext sidebars that belong to a product, as opposed to its shared setup.
ERPNEXT_PRODUCTS = ("Selling", "Buying", "Stock", "Accounts", "Manufacturing", "Projects", "Quality")

#: Frappe's own menus, which only a client administrator sees (§3.5).
FRAMEWORK = ("Users", "Build", "Data", "Email", "Integrations", "System", "Workflow")


def _plan(products: list[str], features: list[str], **kwargs):
    return helpers.build_plan(
        products={
            code: {"plan": "X", "plan_label": "X", "meter": f"{code}.x"} for code in products
        },
        features=sorted(set(registry.ALWAYS_ON) | set(features)),
        **kwargs,
    )


class _Navigation(UnitTestCase):
    """Builds the real boot payload and prunes it, as a request would."""

    def boot(self, plan, *, admin: bool = True):
        from frappe.boot import build_entity_module_map, get_module_sidebars

        original = navigation._is_admin
        navigation._is_admin = lambda: admin
        try:
            with helpers.use_plan(plan):
                bootinfo = frappe._dict()
                bootinfo.module_sidebars = copy.deepcopy(get_module_sidebars())
                bootinfo.entity_module = build_entity_module_map(bootinfo.module_sidebars)
                bootinfo.user = {
                    "can_read": [
                        "Asset", "Salary Slip", "Sales Invoice", "Employee", "Expense Claim",
                    ]
                }
                bootinfo.ticktix_entitlements = {}
                navigation.prune(bootinfo)
                return bootinfo
        finally:
            navigation._is_admin = original

    def apps(self, plan, app: str, *, admin: bool = True) -> bool:
        original = navigation._is_admin
        navigation._is_admin = lambda: admin
        try:
            with helpers.use_plan(plan):
                return navigation.app_has_content(app)
        finally:
            navigation._is_admin = original


class TestAssetsOnly(_Navigation):
    """The case the document was written for.

    A client who bought only Asset Management opens ERPNext. Assets live inside ERPNext, so
    the app's icon has to stay — ``get_desktop_icons`` drops a child icon whose parent has
    gone — while nothing else in that app may show.
    """

    def setUp(self):
        self.plan = _plan(["asset"], ["asset.register"])

    def test_the_assets_sidebar_is_there(self):
        self.assertIn("Assets", self.boot(self.plan).module_sidebars)

    def test_erpnext_stays_on_the_apps_screen(self):
        """Blocking the app is what took the Assets icon away in the first build."""
        self.assertTrue(self.apps(self.plan, "erpnext"))

    def test_nothing_else_in_erpnext_shows(self):
        kept = self.boot(self.plan).module_sidebars
        for sidebar in ERPNEXT_PRODUCTS:
            self.assertNotIn(sidebar, kept, sidebar)

    def test_no_hr_screens(self):
        kept = self.boot(self.plan).module_sidebars
        for sidebar in ("HR Setup", "Payroll", "Expenses", "Recruitment"):
            self.assertNotIn(sidebar, kept, sidebar)

    def test_the_search_bar_offers_only_what_they_have(self):
        can_read = self.boot(self.plan).user["can_read"]
        self.assertIn("Asset", can_read)
        self.assertNotIn("Sales Invoice", can_read)
        self.assertNotIn("Salary Slip", can_read)


class TestLockedVersusHidden(_Navigation):
    """D19's second half: a higher tier of something they *have* is shown, locked."""

    def setUp(self):
        self.free = _plan(["asset"], ["asset.register"])

    def test_an_admin_sees_the_lock(self):
        locked = self.boot(self.free).ticktix_entitlements["locked_items"]
        self.assertIn("Asset Depreciation Schedule", locked)

    def test_an_ordinary_user_sees_nothing(self):
        items = [
            item["label"]
            for item in self.boot(self.free, admin=False).module_sidebars["Assets"]["items"]
        ]
        self.assertNotIn("Depreciation Schedule", items)
        self.assertIn("Asset", items, "what they do have is still there")

    def test_payroll_on_starter_is_locked_not_gone(self):
        starter = _plan(["hr"], ["hr.core"])
        self.assertIn("Payroll", self.boot(starter).module_sidebars)
        self.assertNotIn("Payroll", self.boot(starter, admin=False).module_sidebars)

    def test_a_product_they_never_bought_is_never_locked(self):
        """A lock is an offer. There is nothing to offer on a product they are not on."""
        hr_only = _plan(["hr"], ["hr.core"])
        with helpers.use_plan(hr_only):
            original = navigation._is_admin
            navigation._is_admin = lambda: True
            try:
                self.assertEqual(navigation.visibility("erp.selling"), navigation.HIDDEN)
                self.assertEqual(navigation.visibility("payroll.core"), navigation.LOCKED)
            finally:
                navigation._is_admin = original


class TestAppsScreen(_Navigation):
    """An app's icon follows what is inside it, never its name (§6)."""

    def test_erpnext_goes_for_a_client_with_nothing_in_it(self):
        hr_only = _plan(["hr"], ["hr.core", "payroll.core"])
        self.assertFalse(self.apps(hr_only, "erpnext"))
        self.assertTrue(self.apps(hr_only, "hrms"))

    def test_shared_setup_does_not_keep_an_app_alive(self):
        """ERPNext's Setup sidebar is Company and Fiscal Year, not a product."""
        hr_only = _plan(["hr"], ["hr.core"])
        self.assertIn("Setup", navigation.SHARED_SIDEBARS)
        self.assertFalse(self.apps(hr_only, "erpnext"))

    def test_an_app_with_no_desk_sidebar_is_left_alone(self):
        """Helpdesk and CRM are their own front ends and answer for themselves (§3.3)."""
        hr_only = _plan(["hr"], ["hr.core"])
        self.assertTrue(self.apps(hr_only, "helpdesk"))


class TestFrameworkMenus(_Navigation):
    """§3.5: Frappe's own menus are for client administrators."""

    def test_an_ordinary_user_sees_none_of_them(self):
        kept = self.boot(_plan(["hr"], ["hr.core"]), admin=False).module_sidebars
        for sidebar in FRAMEWORK:
            self.assertNotIn(sidebar, kept, sidebar)

    def test_an_administrator_does(self):
        kept = self.boot(_plan(["hr"], ["hr.core"]), admin=True).module_sidebars
        self.assertIn("Users", kept)


class TestItIsNotAGate(_Navigation):
    """Hiding is navigation reach only, and must never be mistaken for the lock.

    Frappe says so about the mechanism underneath — ``is_module_visible`` is "navigation
    reach only… never a security boundary" — and BR-5 says a feature that is off has to be
    genuinely unavailable. These two assert that this file cannot be the thing holding.
    """

    def test_pruning_stands_down_with_enforcement(self):
        """Install, migrate and our own ERP: no plan applies, so no menu is touched."""
        plan = _plan(["asset"], ["asset.register"])
        with helpers.use_plan(plan):
            frappe.flags.ticktix_enforce_in_test = False
            bootinfo = frappe._dict({"module_sidebars": {"Selling": {"module": "Selling"}}})
            navigation.prune(bootinfo)
            self.assertIn("Selling", bootinfo.module_sidebars)

    def test_hiding_a_sidebar_does_not_decide_the_doctype(self):
        """The sidebar fallback is for navigation; the gate still reads the real placement.

        ``Sales Person`` is filed under ERPNext's Setup module but shown on the Selling
        sidebar. It is taken off that sidebar for an assets-only client, and that must not
        quietly become a rule about whether the record can be opened.
        """
        plan = _plan(["asset"], ["asset.register"])
        with helpers.use_plan(plan):
            self.assertEqual(registry.keys_for_doctype("Sales Person", "Setup"), ())


class TestUnplacedThingsAreLeftAlone(_Navigation):
    """BRL-14: what we have not placed, we do not hide."""

    def test_an_unknown_key_is_visible(self):
        with helpers.use_plan(_plan(["hr"], ["hr.core"])):
            self.assertEqual(navigation.visibility("nothing.we.know"), navigation.VISIBLE)

    def test_an_unplaced_sidebar_survives(self):
        """An app we have placed nothing in keeps its menus."""
        with helpers.use_plan(_plan(["hr"], ["hr.core"])):
            state = navigation.sidebar_state(
                {"module": "Some Future Module", "app": "some_app"}, "Some Future Module"
            )
            self.assertEqual(state, navigation.VISIBLE)


class TestAWorkspacePageIsNavigationToo(_Navigation):
    """D19 line 50: no popup on opening a product the client bought.

    The sidebar is only half of navigation. The page a sidebar opens onto carries its own
    shortcuts, link cards, charts and quick lists, built from the workspace record with no
    idea of what the client bought, and the shortcut widget **counts the records behind
    every shortcut on load** (``shortcut_widget.js``). So an HR Professional client opening
    **Shift & Attendance** -- a sidebar their plan includes -- met "not permitted", because
    the page carries a **Shift Request** shortcut and Shift Request is Workforce-only.
    """

    def page(self, plan, content, *, admin: bool = True):
        from frappe_ticktix.plugins.entitlements.guards import navigation as nav

        original = nav._is_admin
        nav._is_admin = lambda: admin
        try:
            with helpers.use_plan(plan):
                return nav.prune_workspace_page(copy.deepcopy(content))
        finally:
            nav._is_admin = original

    #: What Frappe hands back for HRMS's Shift & Attendance, in the shape it hands it back.
    SHIFT_PAGE = {
        "shortcuts": {
            "items": [
                {"label": "Roster", "type": "URL", "link_to": None},
                {"label": "Attendance", "type": "DocType", "link_to": "Attendance"},
                {"label": "Shift Request", "type": "DocType", "link_to": "Shift Request"},
            ]
        },
        "cards": {
            "items": [
                {
                    "label": "Shifts",
                    "links": [
                        {"link_type": "DocType", "link_to": "Attendance"},
                        {"link_type": "DocType", "link_to": "Shift Type"},
                    ],
                },
                {
                    "label": "Rostering",
                    "links": [{"link_type": "DocType", "link_to": "Shift Schedule"}],
                },
            ]
        },
        "quick_lists": {"items": [{"document_type": "Shift Assignment"}]},
        "charts": {"items": []},
        "number_cards": {"items": []},
    }

    def test_an_admin_sees_the_higher_tier_tile_locked(self):
        plan = _plan(["hr"], ["hr.core"])
        page = self.page(plan, self.SHIFT_PAGE)

        shortcuts = {s["label"]: s.get("ticktix_locked") for s in page["shortcuts"]["items"]}
        self.assertEqual(shortcuts["Attendance"], None, "a tile they bought is left alone")
        self.assertEqual(shortcuts["Shift Request"], 1, "a higher tier is marked, not removed")

    def test_everybody_else_does_not_see_it_at_all(self):
        plan = _plan(["hr"], ["hr.core"])
        page = self.page(plan, self.SHIFT_PAGE, admin=False)

        labels = [s["label"] for s in page["shortcuts"]["items"]]
        self.assertIn("Attendance", labels)
        self.assertNotIn("Shift Request", labels)
        self.assertEqual(page["quick_lists"]["items"], [])

    def test_a_card_goes_when_its_last_link_goes(self):
        """An empty heading is worse than no heading, which is Frappe's own rule for roles."""
        plan = _plan(["hr"], ["hr.core"])
        page = self.page(plan, self.SHIFT_PAGE, admin=False)

        cards = {c["label"]: c["links"] for c in page["cards"]["items"]}
        self.assertEqual(len(cards["Shifts"]), 1, "Shift Type goes, Attendance stays")
        self.assertNotIn("Rostering", cards, "nothing left under it")

    def test_a_tile_with_nothing_to_resolve_is_left_alone(self):
        """A bare URL shortcut names no doctype, so there is nothing to decide (BRL-14)."""
        plan = _plan(["hr"], ["hr.core"])
        for admin in (True, False):
            page = self.page(plan, self.SHIFT_PAGE, admin=admin)
            labels = [s["label"] for s in page["shortcuts"]["items"]]
            self.assertIn("Roster", labels)

    def test_a_workforce_client_sees_the_whole_page(self):
        plan = _plan(["hr"], ["hr.core", "hr.shift_roster"])
        page = self.page(plan, self.SHIFT_PAGE)

        self.assertEqual(len(page["shortcuts"]["items"]), 3)
        self.assertFalse(any(s.get("ticktix_locked") for s in page["shortcuts"]["items"]))
        self.assertEqual(len(page["cards"]["items"]), 2)

    def test_a_chart_follows_the_doctype_it_reads(self):
        """A chart names a Dashboard Chart, and what it is about is on that record."""
        from frappe_ticktix.plugins.entitlements.guards import navigation as nav

        plan = _plan(["hr"], ["hr.core"])
        original = nav._reporting_doctype
        nav._reporting_doctype = lambda doctype, name: "Shift Request"
        try:
            content = {"charts": {"items": [{"chart_name": "Shift Requests", "label": "x"}]}}
            page = self.page(plan, content, admin=False)
            self.assertEqual(page["charts"]["items"], [])
        finally:
            nav._reporting_doctype = original

    def test_a_failure_leaves_the_page_whole(self):
        """A workspace the client is entitled to must open even if we cannot decide."""
        from frappe_ticktix.plugins.entitlements.guards import navigation as nav

        plan = _plan(["hr"], ["hr.core"])
        original = nav.prune_workspace_page
        nav.prune_workspace_page = lambda content: 1 / 0
        try:
            with helpers.use_plan(plan):
                page = nav.get_desktop_page('{"name": "Shift & Attendance"}')
            self.assertIsInstance(page, dict)
        finally:
            nav.prune_workspace_page = original


class TestRunningTheSiteIsOurs(_Navigation):
    """§3.5, System row: a site's own logs and job queues are Ticktix staff only."""

    def test_the_logs_are_off_a_client_admin_menu(self):
        boot = self.boot(_plan(["hr"], ["hr.core"]))
        items = boot.module_sidebars.get("System", {}).get("items") or []
        shown = {item.get("link_to") for item in items}

        for doctype in ("Error Log", "API Request Log", "View Log", "Scheduled Job Log"):
            self.assertNotIn(doctype, shown, f"{doctype} is ours (§3.5)")

    def test_what_the_client_is_owed_stays(self):
        """Their own activity, their own settings, their own document history."""
        boot = self.boot(_plan(["hr"], ["hr.core"]))
        items = boot.module_sidebars.get("System", {}).get("items") or []
        shown = {item.get("link_to") for item in items}

        for doctype in ("System Settings", "Version", "Activity Log", "Access Log"):
            self.assertIn(doctype, shown, f"{doctype} is theirs (§3.5)")

    def test_it_is_hidden_rather_than_locked(self):
        """Staff-only is not an upgrade path, so there is nothing to offer an admin."""
        with helpers.use_plan(_plan(["hr"], ["hr.core"])):
            self.assertEqual(
                navigation.visibility("platform.running_the_site", is_admin=True),
                navigation.HIDDEN,
            )


class TestTheBootAgreesWithTheAppsScreen(_Navigation):
    """The apps list the boot carries, which Frappe builds after our hook has run.

    ``frappe/sessions.py`` sets ``apps_data`` and ``default_path`` from its own module-level
    import of ``frappe.apps.get_apps``, so the whitelisted override does not reach them.
    ``_seed_the_apps_list`` seeds the per-request memo the three of them share instead.

    Worth its own tests because the first attempt at it wrote to the wrong layer of the
    decorator stack and failed **silently** -- the boot simply kept Frappe's answer.
    """

    #: What Frappe would hand back. Written here rather than read from the site, because the
    #: real list depends on the setup wizard and the signed-in user's roles and comes back
    #: empty under the test runner — which would have made these tests pass on nothing.
    FRAPPE_WOULD_SAY = [
        {"name": "erpnext", "route": "/desk/assets"},
        {"name": "hrms", "route": "/desk/hr-setup"},
        {"name": "frappe_ticktix", "route": "/desk/frappe-ticktix"},
    ]

    def _as_if_frappe_said(self, apps: list) -> None:
        """Put a known answer in the memo ``get_apps`` reads, however deep the key is."""
        from frappe import apps as frappe_apps

        frappe_apps.get_apps()  # make the entry, so there is one to overwrite

        memo = frappe.local.request_cache
        layer, found = frappe_apps.get_apps, False
        while layer is not None:
            if layer in memo and () in memo[layer]:
                memo[layer][()] = apps
                found = True
            layer = getattr(layer, "__wrapped__", None)
        self.assertTrue(found, "get_apps is no longer memoised; the seeding needs revisiting")

    def seed(self, plan, *, allowed_apps):
        from frappe import apps as frappe_apps
        from frappe_ticktix.plugins.entitlements.guards import navigation as nav

        self._as_if_frappe_said(list(self.FRAPPE_WOULD_SAY))

        original = nav.app_has_content
        nav.app_has_content = lambda app: app in allowed_apps
        try:
            with helpers.use_plan(plan):
                nav._seed_the_apps_list()
                return [app.get("name") for app in frappe_apps.get_apps()]
        finally:
            nav.app_has_content = original

    def test_an_app_the_client_has_nothing_in_is_taken_off_the_boot(self):
        apps = self.seed(_plan(["hr"], ["hr.core"]), allowed_apps={"hrms", "frappe_ticktix"})
        self.assertNotIn("erpnext", apps, "nothing they bought lives in it")
        self.assertIn("hrms", apps)
        self.assertIn("frappe_ticktix", apps)

    def test_it_seeds_the_memo_the_landing_path_reads(self):
        """``get_default_path`` calls ``get_apps`` too, so this decides where a user opens.

        This is the part that is not cosmetic, and the reason the gap was worth closing: a
        client left with one app lands inside it, rather than on an apps screen listing one.
        """
        from frappe import apps as frappe_apps

        self.seed(_plan(["hr"], ["hr.core"]), allowed_apps={"hrms"})
        self.assertEqual([app["name"] for app in frappe_apps.get_apps()], ["hrms"])
        self.assertEqual(frappe_apps.get_default_path(), "/desk/hr-setup")

    def test_nothing_is_taken_off_an_app_the_client_does_use(self):
        apps = self.seed(
            _plan(["hr", "asset"], ["hr.core", "asset.register"]),
            allowed_apps={"erpnext", "hrms", "frappe_ticktix"},
        )
        self.assertEqual(apps, [app["name"] for app in self.FRAPPE_WOULD_SAY])

    def test_it_leaves_the_boot_alone_when_it_cannot_seed(self):
        """Fail open: a release that stops memoising must not empty anybody's apps list."""
        from frappe import apps as frappe_apps
        from frappe_ticktix.plugins.entitlements.guards import navigation as nav

        self._as_if_frappe_said(list(self.FRAPPE_WOULD_SAY))
        before = [app.get("name") for app in frappe_apps.get_apps()]

        original = nav.app_has_content
        nav.app_has_content = lambda app: False
        memo, frappe.local.request_cache = frappe.local.request_cache, None
        try:
            with helpers.use_plan(_plan(["hr"], ["hr.core"])):
                nav._seed_the_apps_list()
        finally:
            frappe.local.request_cache = memo
            nav.app_has_content = original

        self.assertEqual(
            [app.get("name") for app in frappe_apps.get_apps()],
            before,
            "with no memo to seed, Frappe's own answer must stand",
        )


class TestAReportCanBeClosedWhileItsDataIsOpen(_Navigation):
    """§3.5: ``Audit System Hooks`` is Ticktix staff only, but reports on Property Setter.

    A report normally follows the doctype it reads, which is right nearly everywhere and
    needs no list kept by hand (BRL-14). This one does not: Property Setter is Configure on
    every plan, so following the doctype handed a staff report to every client.
    """

    def test_the_report_is_hidden_even_though_its_doctype_is_open(self):
        with helpers.use_plan(_plan(["hr"], ["hr.core", "custom.configure"])):
            self.assertEqual(
                navigation._state_for_doctype("Property Setter"),
                navigation.VISIBLE,
                "the doctype it reads is Configure, on every plan",
            )
            self.assertEqual(
                navigation._state_for_report("Audit System Hooks"),
                navigation.HIDDEN,
                "the report itself is ours (§3.5)",
            )

    def test_a_report_with_no_placement_of_its_own_still_follows_its_doctype(self):
        """The exception must not become the rule."""
        with helpers.use_plan(_plan(["asset"], ["asset.register"])):
            self.assertNotIn("Fixed Asset Register", registry.REPORT_KEYS)
            self.assertEqual(
                navigation._state_for_report("Fixed Asset Register"), navigation.VISIBLE
            )

    def test_every_placed_report_exists(self):
        """A name typed wrong gates nothing and says nothing, so it is checked."""
        missing = [
            report
            for report in registry.REPORT_KEYS
            if not frappe.db.exists("Report", report)
        ]
        self.assertEqual(missing, [], f"no such report: {missing}")


class TestWhatTheDeskNeedsToDrawALock(_Navigation):
    """The contract `plan_locks.js` relies on, after it stopped guessing from URLs.

    The first version of that file matched a list of locked doctype names against each
    sidebar link's href, taking the last path segment. ``generate_route`` spells a Single as
    ``navbar-settings/Navbar Settings``, a filtered list as ``shift-request/view/list`` and a
    query report as ``query-report/Audit System Hooks``, so most locked items never matched
    and no padlock was drawn. It now renders the flag the server sets, which is also the shape
    BR-16 asks for — the front end told what to show rather than deciding for itself.

    So these assert the two things the desk reads off each locked item.
    """

    def locked_items(self, plan):
        boot = self.boot(plan)
        return [
            item
            for sidebar in boot.module_sidebars.values()
            for item in sidebar.get("items") or []
            if item.get("ticktix_locked")
        ]

    def test_a_locked_item_says_so_on_itself(self):
        """Not only in the `locked_items` summary: on the item the desk is rendering."""
        items = self.locked_items(_plan(["hr"], ["hr.core"]))
        self.assertTrue(items, "an HR Starter-shaped plan must lock something")

    def test_every_locked_item_carries_a_label(self):
        """The safety sweep matches on `item-name`, which is the label, so it must be there."""
        unlabelled = [
            item for item in self.locked_items(_plan(["hr"], ["hr.core"])) if not item.get("label")
        ]
        self.assertEqual(unlabelled, [], "a locked item with no label cannot be found again")

    def test_the_flag_and_the_summary_agree(self):
        """Two readers, one decision: the desk reads the flag, the mobile app the list."""
        plan = _plan(["hr"], ["hr.core"])
        boot = self.boot(plan)

        flagged = {
            item.get("link_to")
            for sidebar in boot.module_sidebars.values()
            for item in sidebar.get("items") or []
            if item.get("ticktix_locked") and item.get("link_to")
        }
        summarised = set(boot.ticktix_entitlements.get("locked_items") or [])
        self.assertEqual(flagged, summarised)

    def test_nothing_is_flagged_for_a_user_who_should_see_none_of_it(self):
        """Hidden, not locked: an ordinary user is never offered an upgrade."""
        items = self.locked_items(_plan(["hr"], ["hr.core"]))
        self.assertTrue(items)

        boot = self.boot(_plan(["hr"], ["hr.core"]), admin=False)
        still_flagged = [
            item
            for sidebar in boot.module_sidebars.values()
            for item in sidebar.get("items") or []
            if item.get("ticktix_locked")
        ]
        self.assertEqual(still_flagged, [])


class TestADefinitionIsReadableWithoutBeingOnTheMenu(_Navigation):
    """``authoring_only``: an open read must not become an open menu.

    ``Dashboard Chart`` and ``Number Card`` were moved out of ``custom.configure``'s gated
    doctypes so the desk can load a chart's own record while drawing a workspace the client
    is entitled to. Navigation follows the *write*, not the read: a client who cannot build
    a chart has no use for ``Dashboard Chart`` on their Build sidebar, and leaving it there
    would be an item that opens onto a refusal.
    """

    def page(self, plan, content, *, admin: bool = True):
        from frappe_ticktix.plugins.entitlements.guards import navigation as nav

        original = nav._is_admin
        nav._is_admin = lambda: admin
        try:
            with helpers.use_plan(plan):
                return nav.prune_workspace_page(copy.deepcopy(content))
        finally:
            nav._is_admin = original

    def test_the_registry_agrees_with_itself(self):
        for doctype in registry.AUTHORING_KEYS:
            with self.subTest(doctype=doctype):
                self.assertEqual(
                    registry.keys_for_doctype(doctype), (), "the read is open"
                )
                self.assertTrue(
                    registry.keys_for_writing(doctype), "the write is not"
                )

    def test_it_is_still_off_a_client_admin_menu(self):
        plan = _plan(["hr"], ["hr.core"])
        boot = self.boot(plan)

        for sidebar in boot.module_sidebars.values():
            for item in sidebar.get("items") or []:
                if item.get("link_to") in registry.AUTHORING_KEYS:
                    self.assertTrue(
                        item.get("ticktix_locked"),
                        f"{item['link_to']} must not look ordinary on a plan without it",
                    )

    def test_an_unplaced_doctype_is_unaffected(self):
        """The new lookup must behave exactly as the old one everywhere else (BRL-14)."""
        self.assertEqual(registry.keys_for_writing("Custom HTML Block"), ())
        self.assertEqual(
            registry.keys_for_writing("Salary Slip"), registry.keys_for_doctype("Salary Slip")
        )

    def test_an_onboarding_block_is_taken_off_a_client_page(self):
        """``Module Onboarding`` is staff-only, and its widget fetches the record to draw."""
        plan = _plan(["hr"], ["hr.core"])
        content = {"onboardings": {"items": [{"label": "Let's begin", "steps": []}]}}

        self.assertEqual(self.page(plan, content)["onboardings"]["items"], [])
