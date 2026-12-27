"""
The endpoints, actually called.

The scenario and channel suites test what the gates *decide*. These call the whitelisted
endpoints end to end and check the shape of what comes back, which is a different kind of
fault: the Plan and Usage page broke in front of a user on

    TypeError: '<' not supported between instances of 'dict' and 'dict'

— a bare ``sorted()`` over a list of dicts. Nothing about that is an entitlement decision,
and no amount of testing the decisions would have found it. A test that simply runs the
endpoint would have.

So each test here does the least interesting thing possible: call it with a plan in force,
and assert the result is the shape the front end expects and survives being turned into
JSON. That last part matters because every one of these is read over HTTP.
"""

from __future__ import annotations

import json

import frappe
from frappe.tests import UnitTestCase

from frappe_ticktix.plugins.entitlements import api, checks, registry
from frappe_ticktix.plugins.limits import freeze
from frappe_ticktix.plugins.entitlements.guards import frontend
from frappe_ticktix.plugins.entitlements.tests import helpers


def _json_safe(value) -> None:
    """Every one of these is read over HTTP, so it has to serialise."""
    json.dumps(value, default=str)


class TestPlanAndUsage(UnitTestCase):
    """BR-9: what the client's administrators see."""

    def test_it_runs_and_returns_the_expected_keys(self):
        with helpers.use_plan(helpers.facility_company()):
            result = api.plan_and_usage()

        _json_safe(result)
        for key in (
            "brand", "provisioned", "plan_ref", "subscription", "products", "limits",
            "features", "banners", "plan_fetched_at", "plan_is_stale",
        ):
            self.assertIn(key, result, key)

    def test_every_product_carries_its_written_definition(self):
        """BR-3: the same wording on the page, the invoice and the contract."""
        with helpers.use_plan(helpers.facility_company()):
            result = api.plan_and_usage()

        self.assertTrue(result["products"], "the facility company has four products")
        for product in result["products"]:
            self.assertTrue(product["meter_definition"], product["product"])
            self.assertIn("used", product)
            self.assertIn("allowance", product)

    def test_the_feature_list_is_sorted_and_serialisable(self):
        """The regression: these are dicts, so they cannot be sorted without a key."""
        with helpers.use_plan(helpers.facility_company()):
            features = api.plan_and_usage()["features"]

        _json_safe(features)
        self.assertTrue(features)
        for entry in features:
            self.assertEqual(set(entry), {"key", "label", "product", "product_label"})

        # Grouped by the heading the page shows (browser check, 14 Dec 2026), then by label
        ordered = [(f["product_label"], f["label"]) for f in features]
        self.assertEqual(ordered, sorted(ordered), "grouped by product, then by label")

    def test_it_carries_no_prices(self):
        """§16: a site receives only what it enforces.

        Checked on the structure rather than by searching the prose. A meter's definition
        legitimately contains the word "costs" — "swapping one person for another costs
        nothing" is the promise the meter exists to keep — so a substring search finds that
        and calls it a price leak.
        """
        with helpers.use_plan(helpers.facility_company()):
            result = api.plan_and_usage()

        forbidden = {"price", "cost", "rate", "amount", "discount", "subscription_plan",
                     "currency", "list_price"}

        def check(node, path=""):
            if isinstance(node, dict):
                for key, value in node.items():
                    self.assertNotIn(
                        key.lower(), forbidden, f"{path}.{key} looks like a price"
                    )
                    check(value, f"{path}.{key}")
            elif isinstance(node, list):
                for i, value in enumerate(node):
                    check(value, f"{path}[{i}]")

        check(result)

    def test_an_unprovisioned_site_still_answers(self):
        """A site being set up has to be able to say so, rather than fail.

        Built from the contract's own empty plan, which is what a site that has never
        fetched one actually holds — not a real plan with its flag flipped, which is a shape
        the system never produces.
        """
        from frappe_ticktix.plugins.entitlements import contract
        from frappe_ticktix.plugins.entitlements.plan import Plan

        blank = Plan(payload=contract.empty_plan(), fetched_at=None, provisioned=False)

        with helpers.use_plan(blank):
            result = api.plan_and_usage()

        _json_safe(result)
        self.assertFalse(result["provisioned"])
        self.assertEqual(result["products"], [])
        self.assertEqual([b["code"] for b in result["banners"]], ["B8"])

    def test_an_ordinary_user_is_refused(self):
        """BR-9.4: ordinary users see nothing about billing."""
        with helpers.use_plan(helpers.hr_professional()):
            original = frappe.get_roles
            frappe.get_roles = lambda *a, **kw: ["Employee"]
            try:
                with self.assertRaises(frappe.PermissionError):
                    api.plan_and_usage()
            finally:
                frappe.get_roles = original


class TestBanners(UnitTestCase):
    """Appendix B.3, worked out on the server so every channel says the same thing."""

    def test_banners_run_for_each_lifecycle_state(self):
        for state in ("active", "grace", "read_only", "suspended"):
            with self.subTest(state=state):
                with helpers.use_plan(helpers.hr_professional(state=state)):
                    result = api.banners()
                _json_safe(result)
                for banner in result:
                    self.assertEqual(
                        set(banner), {"code", "message", "action_label", "action_route"}
                    )
                    self.assertTrue(banner["message"].strip())

    def test_grace_shows_the_payment_banner(self):
        with helpers.use_plan(helpers.hr_professional(state="grace")):
            codes = [b["code"] for b in api.banners()]
        self.assertIn("B4", codes)

    def test_read_only_tells_every_user_and_the_admin_separately(self):
        plan = helpers.hr_professional(state="read_only")
        plan.payload["subscription"]["invoice"] = {
            "number": "ACC-SINV-2026-00042", "amount": 4950, "currency": "INR",
            "due_date": "2026-11-30", "pay_url": "https://example.com/pay",
        }
        with helpers.use_plan(plan):
            codes = [b["code"] for b in api.banners()]
        self.assertIn("B5", codes, "the message every user sees")
        self.assertIn("B5a", codes, "and the one with the payment link, for admins")

    def test_read_only_with_no_invoice_says_so_without_blanks(self):
        """D78: no invoice to name, so B5b in place of B5 and B5a, for every user."""
        plan = helpers.hr_professional(state="read_only")
        plan.payload["subscription"]["invoice"] = None
        with helpers.use_plan(plan):
            shown = api.banners()
        codes = [b["code"] for b in shown]
        self.assertEqual([c for c in codes if c.startswith("B5")], ["B5b"])
        text = next(b["message"] for b in shown if b["code"] == "B5b")
        self.assertIn("a payment is overdue", text)
        self.assertNotIn("{", text)

    def test_b6_shows_in_the_last_seven_days_without_notice_due(self):
        """Browser check, 14 Dec 2026: the ERP never sends notice_due, so B6 never showed."""
        from frappe.utils import add_days, nowdate

        for days, shown in ((5, True), (0, True), (8, False)):
            plan = helpers.hr_professional()
            plan.payload["trials"] = [{"product": "hr", "plan": "workforce", "previous_plan": "professional",
                                       "status": "active", "ends_on": add_days(nowdate(), days)}]
            with self.subTest(days=days), helpers.use_plan(plan):
                b6 = [b for b in api.banners() if b["code"] == "B6"]
                self.assertEqual(bool(b6), shown)
                if b6:
                    self.assertIn("Your Workforce trial ends on", b6[0]["message"])
                    self.assertIn("returns to Professional", b6[0]["message"])

    def test_b1_counts_whole_people_and_names_the_plan(self):
        """Browser check, 14 Dec 2026: "You are using 8.0 of the 10 … in your free plan"."""
        from unittest import mock

        with helpers.use_plan(helpers.hr_free()), mock.patch.object(api.counters, "count", return_value=8.0):
            b1 = next(b for b in api.banners() if b["code"] == "B1")
        self.assertIn("using 8 of the 10", b1["message"])
        self.assertIn("your Free plan", b1["message"])

    def test_b9_drops_the_read_only_sentence_when_nothing_was_frozen(self):
        """D79: "Nothing has been deleted. are read-only on this plan" (browser check)."""
        for frozen, expect in ((None, False), (3, True)):
            plan = helpers.hr_professional()
            trial = {"product": "hr", "plan": "workforce", "previous_plan": "professional",
                     "status": "ended", "ends_on": "2026-12-14"}
            if frozen:
                trial.update(frozen_count=frozen, frozen_units="employees")
            plan.payload["trials"] = [trial]
            with self.subTest(frozen=frozen), helpers.use_plan(plan):
                b9 = next(b for b in api.banners() if b["code"] == "B9")
            self.assertIn("now on Professional. Nothing has been deleted.", b9["message"])
            self.assertEqual("are read-only on this plan" in b9["message"], expect, b9["message"])
            if frozen:
                self.assertIn("3 employees are read-only", b9["message"])

    def test_b3_shows_in_the_month_a_new_asset_block_is_crossed(self):
        """Browser check, 14 Dec 2026: B3 waited for a band_changed_to the ERP never sends.
        The site detects the block itself (WP5) against last month's stored peak, not the
        Redis notices a deploy clears, and the text is the BRD's (Appendix B)."""
        from unittest import mock

        from frappe_ticktix.plugins.entitlements.meters import snapshot, thresholds

        plan = helpers.hr_professional()
        plan.payload["products"]["asset"] = {"plan": "starter", "plan_label": "Starter",
                                              "meter": "asset.count", "included": 100, "block": 100}
        # last month's peak -> B3 at 130 assets (1 block) now
        for last_month, expect in ((90, True), (100, True), (120, False), (0, True)):
            frappe.cache.delete_value(thresholds.NOTICES)  # B3 must not depend on it
            with self.subTest(last_month=last_month), helpers.use_plan(plan), \
                    mock.patch.object(api.counters, "count", return_value=130.0), \
                    mock.patch.object(thresholds.counters, "count", return_value=130.0), \
                    mock.patch.object(snapshot, "monthly_value", return_value=float(last_month)):
                b3 = [b for b in api.banners() if b["code"] == "B3"]
            self.assertEqual(bool(b3), expect)
            if b3:
                self.assertIn("You now track 130 assets, which adds a block of 100 assets to your "
                              "plan from 1 ", b3[0]["message"])

    def b2(self, plan, counts):
        from unittest import mock

        with helpers.use_plan(plan), mock.patch.object(api.counters, "count",
                                                       side_effect=lambda k, *a, **kw: counts.get(k, 0)):
            return {"asset" if "assets" in b["message"] else "hr": b for b in api.banners() if b["code"] == "B2"}

    def test_b2_never_states_a_price_and_links_to_the_prices(self):
        """D84: no amount in B2; See prices opens the published prices (plans_link)."""
        plan = helpers.hr_professional()
        plan.payload.setdefault("contacts", {})["plans_link"] = "https://www.ticktix.com/pricing"
        plan.payload["products"]["asset"] = {"plan": "starter", "plan_label": "Starter", "meter": "asset.count",
                                              "included": 100, "block": 100}
        shown = self.b2(plan, {"asset.count": 130.0, "hr.employees": 21.0})
        self.assertRegex(shown["hr"]["message"], r"^You now have 21 [a-z ]*employees, 1 more than the 20 in your "
                                                 r"plan\. Extra [a-z ]*employees are charged from your next invoice\.$")
        self.assertRegex(shown["asset"]["message"], r"^You now have 130 assets[a-z ]*, 30 more than the 100 in your plan\. "
                                                    r"Extra assets[a-z ]* are charged in blocks of 100 from your next invoice\.$")
        for b in shown.values():
            self.assertNotRegex(b["message"], r"[₹£$]|\d+\.\d\d")
            self.assertEqual((b["action_label"], b["action_route"]), ("See prices", "https://www.ticktix.com/pricing"))

    def test_b2_on_a_contract_plan_points_to_the_contract(self):
        plan = helpers.hr_professional()
        plan.payload.setdefault("contacts", {})["plans_link"] = "https://www.ticktix.com/pricing"
        plan.payload["products"]["hr"]["contract_price"] = True
        b2 = self.b2(plan, {"hr.employees": 21.0})["hr"]
        self.assertTrue(b2["message"].endswith("employees are charged as agreed in your contract, from your "
                                               "next invoice."), b2["message"])
        self.assertEqual(b2["action_label"], "See usage")

    def test_b2_without_a_prices_link_offers_usage(self):
        plan = helpers.hr_professional()
        plan.payload.setdefault("contacts", {})["plans_link"] = None
        b2 = self.b2(plan, {"hr.employees": 21.0})["hr"]
        self.assertEqual(b2["action_label"], "See usage")

    def test_pay_now_uses_the_invoice_link_and_never_says_none(self):
        """Browser check, 14 Dec 2026: [Pay now] linked to "None"."""
        plan = helpers.hr_professional(state="grace")
        plan.payload["subscription"]["invoice"] = {
            "number": "ACC-SINV-2026-00042", "amount": 4950, "currency": "INR",
            "due_date": "2026-11-30", "pay_url": "https://example.com/pay/42",
        }
        plan.payload.setdefault("contacts", {})["pay_link"] = None
        with helpers.use_plan(plan):
            b4 = next(b for b in api.banners() if b["code"] == "B4")
        self.assertEqual(b4["action_route"], "https://example.com/pay/42")

        plan.payload["subscription"]["invoice"]["pay_url"] = None
        with helpers.use_plan(plan):
            b4 = next(b for b in api.banners() if b["code"] == "B4")
        self.assertIsNone(b4["action_route"], "no link, no button, never 'None'")

    def test_an_unprovisioned_site_shows_b8_and_nothing_else(self):
        blank = helpers.hr_free()
        blank.provisioned = False
        blank.payload["provisioned"] = False

        with helpers.use_plan(blank):
            banners = api.banners()

        self.assertEqual([b["code"] for b in banners], ["B8"])

    def test_a_trial_ending_shows_b6(self):
        plan = helpers.hr_workforce(
            trial={
                "product": "hr",
                "plan": "Workforce",
                "previous_plan": "Free",
                "ends_on": "2026-12-31",
                "status": "active",
                "notice_due": True,
            }
        )
        with helpers.use_plan(plan):
            codes = [b["code"] for b in api.banners()]
        self.assertIn("B6", codes)

    def test_no_banner_leaves_an_empty_placeholder_showing(self):
        """Appendix B.1: a message with a missing value should still read."""
        with helpers.use_plan(helpers.hr_professional(state="grace")):
            for banner in api.banners():
                self.assertNotIn("{", banner["message"], banner["code"])
                self.assertNotIn("  ", banner["message"], banner["code"])


class TestTheHooksAreWiredRight(UnitTestCase):
    """Every endpoint we name in a hook has to be callable.

    This is here because of a fault that reached a user's screen: ``navigation.get_apps``
    was wired as an override of ``frappe.apps.get_apps`` without ``@frappe.whitelist()``.
    Frappe resolves the override and then runs ``is_whitelisted`` on it like any other
    endpoint, so **every desk page** answered "Function … is not whitelisted" in a dialog —
    the app switcher asks for that list on each page load.

    Nothing about it was an entitlement decision, and it never reached a line of our logic.
    One line of configuration, wrong, and the desk broke everywhere.
    """

    #: Overrides that are already dead on this branch, found by this test and left alone.
    #: Neither is whitelisted, so Frappe refuses them and the override never takes effect:
    #: the sign-in page gets Frappe's own provider list rather than ours. Both are on the
    #: authentication path, so adding the decorator would *start* running code that has
    #: been dormant, which is not a change to make in passing. Named here so a new one
    #: still fails this test.
    KNOWN_DEAD = {
        "frappe_ticktix.plugins.authentication.oauth_provider.get_social_login_providers",
        "frappe_ticktix.plugins.authentication.jwt_validator.clear_jwks_cache",
    }

    def test_every_override_we_point_at_is_whitelisted(self):
        overrides = frappe.get_hooks("override_whitelisted_methods") or {}
        ours = {
            original: targets
            for original, targets in overrides.items()
            if any(str(t).startswith("frappe_ticktix.") for t in _as_list(targets))
        }
        self.assertTrue(ours, "we should be overriding something")

        missing = []
        for original, targets in ours.items():
            for target in _as_list(targets):
                if not str(target).startswith("frappe_ticktix."):
                    continue
                if target in self.KNOWN_DEAD:
                    continue
                try:
                    method = frappe.get_attr(target)
                except Exception as error:  # noqa: BLE001
                    missing.append(f"{target} (overriding {original}): {error}")
                    continue
                if method not in frappe.whitelisted:
                    missing.append(f"{target} (overriding {original}): not whitelisted")

        # Listed by name, because printing the whole whitelist tells nobody anything.
        self.assertEqual(missing, [], "\n".join(["", *missing]))


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value]


class TestRefusalWording(UnitTestCase):
    """Appendix B.1: a refusal has to read as a sentence, whatever ops named the plan."""

    def test_a_plan_named_after_its_product_does_not_stutter(self):
        """M2 says "your {product} {plan} plan", which doubles up on a quoted product.

        A quoted ERP plan is naturally called something like "ERP (quoted)", and the
        message then came out as "your ERP ERP (quoted) plan".
        """
        from frappe_ticktix.plugins.entitlements import messages

        self.assertTrue(messages._names_its_product("ERP (quoted)", "ERP"))
        self.assertTrue(messages._names_its_product("CRM Standard", "CRM"))
        self.assertFalse(messages._names_its_product("Professional", "HR and Payroll"))

    def test_a_closed_screen_is_not_found_rather_than_an_upgrade(self):
        """D9 and D63: the ERP's own CRM is closed for every client, CRM buyers included.

        M2 says "it is part of {higher_plan}", a promise we cannot keep for these. D63
        decided against a message of its own (the old M8): the screen answers "not found",
        as if it did not exist.
        """
        with helpers.use_plan(helpers.facility_company()):
            for key in sorted(registry.CLOSED_D9):
                with self.subTest(key=key), self.assertRaises(frappe.DoesNotExistError):
                    checks.refuse_feature(key)

    def test_a_closed_screen_reads_the_same_for_everyone(self):
        """Should a closed key ever reach the message layer, it offers no upgrade to anyone."""
        from frappe_ticktix.plugins.entitlements import messages

        with helpers.use_plan(helpers.facility_company()):
            admin = messages.feature_refused("erp.legacy_support", is_admin=True)
            user = messages.feature_refused("erp.legacy_support", is_admin=False)

        self.assertEqual(admin, user)
        self.assertNotIn("higher plan", admin)

    def test_a_quote_only_feature_still_gets_a_plan_message(self):
        """ops.canteen is not on a published plan but is sold by quote (D18): M1, not 404."""
        self.assertNotIn("ops.canteen", registry.CLOSED_D9)
        with helpers.use_plan(helpers.facility_company()):
            with self.assertRaises(checks.FeatureNotInPlan):
                checks.refuse_feature("ops.canteen")

    def test_every_closed_key_is_one_no_plan_should_carry(self):
        """The flag and the requirements have to agree, or a message lies either way."""
        self.assertEqual(
            registry.NOT_PUBLISHED,
            frozenset(
                {
                    "erp.legacy_crm",
                    "erp.legacy_support",
                    "erp.legacy_telephony",
                    "ops.canteen",
                }
            ),
        )

    def test_a_product_inside_another_word_is_not_a_match(self):
        """"ERP" sits inside "Enterprise", and dropping it there loses the product."""
        from frappe_ticktix.plugins.entitlements import messages

        self.assertFalse(messages._names_its_product("Enterprise", "ERP"))
        self.assertFalse(messages._names_its_product("Superseded", "ERP"))


class TestMobileAppViews(UnitTestCase):
    """The app asks this on start-up (BR-16, F4)."""

    def test_it_runs_and_names_allowed_and_withheld(self):
        with helpers.use_plan(helpers.hr_free()):
            result = frontend.mobile_app_views()

        _json_safe(result)
        for key in ("allowed", "withheld", "state", "read_only", "brand", "banners"):
            self.assertIn(key, result, key)

        self.assertIn("salary-slip", result["withheld"])
        self.assertFalse(set(result["allowed"]) & set(result["withheld"]))


class TestBootinfo(UnitTestCase):
    """The desk reads the plan from the boot payload."""

    def test_it_never_raises_and_fills_the_payload(self):
        with helpers.use_plan(helpers.facility_company()):
            bootinfo = frappe._dict()
            frontend.extend_bootinfo(bootinfo)

        entitlements = bootinfo.get("ticktix_entitlements")
        self.assertIsNotNone(entitlements, "the desk needs this to show anything")
        _json_safe(entitlements)
        for key in ("provisioned", "state", "features", "products", "banners", "is_staff"):
            self.assertIn(key, entitlements, key)


class TestChooseWhatStaysActive(UnitTestCase):
    """D13: the page a client uses after a downgrade (WP5 §7.3, ``limits.freeze``)."""

    def test_get_choice_runs_and_is_serialisable(self):
        with helpers.use_plan(helpers.hr_free()):
            result = freeze.get_choice("hr")

        _json_safe(result)
        for key in ("product", "cap", "deadline", "records", "ticked"):
            self.assertIn(key, result, key)
        self.assertEqual(result["cap"], 10)

    def test_no_cap_on_a_metered_plan(self):
        """A metered plan has no cap, so there is nothing to choose between."""
        with helpers.use_plan(helpers.hr_professional()):
            self.assertIsNone(freeze.get_choice("hr")["cap"])

    def test_an_ordinary_user_is_refused(self):
        with helpers.use_plan(helpers.hr_free()):
            frappe.set_user("Guest")
            try:
                with self.assertRaises(frappe.PermissionError):
                    freeze.get_choice("hr")
            finally:
                frappe.set_user("Administrator")


class TestMonthlyHistory(UnitTestCase):
    """BR-9.2: the last twelve months of billable counts."""

    def test_it_runs_and_is_serialisable(self):
        with helpers.use_plan(helpers.hr_professional()):
            result = api.monthly_history(months=3)

        _json_safe(result)
        self.assertIsInstance(result, list)
        for month in result:
            self.assertIn("month", month)
            for meter in month["meters"]:
                for key in ("meter", "label", "basis", "value"):
                    self.assertIn(key, meter, key)
