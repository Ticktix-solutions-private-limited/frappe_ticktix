"""
WP0 tests W0-1 to W0-12 (build spec WP0 §10): hooks, the registry and the three WP0 gates.

W0-12 differs from the spec as written: Administrator is refused too, because the product
owner decided Administrator is gated by the plan like a client user (PO-4, 13 Dec 2026).
"""

from __future__ import annotations

import ast
import os
import re
from collections import Counter
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase

import frappe_ticktix
from frappe_ticktix import hooks
from frappe_ticktix.api import pos_menu
from frappe_ticktix.api.v1 import payments
from frappe_ticktix.custom import feature_fields
from frappe_ticktix.demo import api as demo_api
from frappe_ticktix.plugins.entitlements import checks, registry
from frappe_ticktix.plugins.entitlements.tests import helpers
from frappe_ticktix.plugins.entitlements.tests.test_security_fixes import signed_in_as

APP_DIR = os.path.dirname(frappe_ticktix.__file__)

#: every event a doc_events handler can listen to in Frappe v16 (WP0 §3.1)
FRAPPE_EVENTS = {
    "before_insert", "after_insert", "before_validate", "validate", "before_save",
    "before_submit", "before_cancel", "before_update_after_submit", "on_update", "on_submit",
    "on_cancel", "on_update_after_submit", "on_change", "before_change", "before_discard",
    "on_discard", "on_trash", "after_delete", "before_rename", "after_rename",
    # frappe/desk/form/load.py run_onload: doc.run_method("onload") runs doc_events too (D69)
    "onload",
}

#: the keys WP0 §7.2 registers for frappe_ticktix's own features (D18)
WP0_KEYS = (
    "platform.sso", "platform.mobile_app", "platform.data_export", "platform.storage",
    "platform.branding_basic", "platform.custom_branding", "platform.integrations",
    "platform.demo_data", "platform.staff_approval", "hr.core", "hr.recruitment",
    "hr.gps_checkin", "hr.live_tracking", "hr.client_site_posting", "helpdesk.core",
    "ops.canteen", "crm.lending_fields",
)

CLIENT_ADMIN = "w0.client.admin@example.com"
SUBJECT = "w0-staff-subject"


def _dotted_paths(value):
    """Every string in a hook value, however deeply nested in dicts and lists."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _dotted_paths(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _dotted_paths(v)


def _canteen_plan():
    return helpers.build_plan(
        products={"hr": {"plan": "free", "plan_label": "Free", "meter": "hr.employees", "hard_cap": 10}},
        features=["hr.core", "ops.canteen"],
    )


def _ensure_client_admin():
    """A client's System Manager who can also read customers. Not Ticktix staff."""
    if frappe.db.exists("User", CLIENT_ADMIN):
        frappe.get_doc("User", CLIENT_ADMIN).add_roles("System Manager", "Sales Manager")
    else:
        user = frappe.get_doc(
            {
                "doctype": "User",
                "email": CLIENT_ADMIN,
                "first_name": "W0 Client Admin",
                "send_welcome_email": 0,
                "user_type": "System User",
            }
        )
        for role in ("System Manager", "Sales Manager"):
            user.append("roles", {"role": role})
        user.insert(ignore_permissions=True)
    return CLIENT_ADMIN


# --------------------------------------------------------------------------------------
# W0-1 to W0-5: hooks
# --------------------------------------------------------------------------------------


class TestHooks(UnitTestCase):
    def test_w0_1_no_dict_in_hooks_repeats_a_key(self):
        tree = ast.parse(open(os.path.join(APP_DIR, "hooks.py"), encoding="utf-8").read())
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                keys = [k.value for k in node.keys if isinstance(k, ast.Constant)]
                repeated = [k for k, n in Counter(keys).items() if n > 1]
                self.assertEqual(repeated, [], f"repeated keys in the dict at line {node.lineno}")

    def test_w0_2_every_doc_event_is_one_frappe_fires(self):
        for doctype, events in hooks.doc_events.items():
            for event in events:
                self.assertIn(event, FRAPPE_EVENTS, f"{doctype}: {event} is never fired")

    def test_w0_3_every_handler_path_resolves(self):
        values = [
            hooks.doc_events,
            hooks.scheduler_events,
            getattr(hooks, "before_request", []),
            getattr(hooks, "extend_bootinfo", []),
            hooks.override_doctype_class,
            list(hooks.override_whitelisted_methods.values()),
        ]
        for value in values:
            for path in _dotted_paths(value):
                with self.subTest(path=path):
                    self.assertTrue(callable(frappe.get_attr(path)))

    def test_w0_4_required_apps_and_the_merged_file_events(self):
        self.assertEqual(hooks.required_apps, ["erpnext", "hrms"])
        file_events = hooks.doc_events["File"]
        # One File key, with the S3 upload once and first (WP3 §11 adds the meter after it)
        after_insert = file_events["after_insert"]
        after_insert = [after_insert] if isinstance(after_insert, str) else after_insert
        s3 = "frappe_ticktix.plugins.storage.s3_attachment.file_upload_to_s3"
        self.assertEqual(after_insert.count(s3), 1)
        self.assertEqual(after_insert[0], s3)
        # the two S3 handlers, then WP5's storage figure (wp5 §10)
        self.assertEqual(
            file_events["on_trash"],
            [
                "frappe_ticktix.plugins.storage.s3_attachment.delete_from_cloud",
                "frappe_ticktix.plugins.storage.s3_attachment.clear_attach_fields",
                "frappe_ticktix.plugins.limits.storage.on_trash",
            ],
        )


class TestCustomFieldSync(IntegrationTestCase):
    """W0-5: a mandatory HD Ticket field syncs once on insert and once on each edit."""

    def setUp(self):
        if not frappe.db.exists("DocType", "HD Ticket"):
            self.skipTest("Helpdesk is not installed")
        self.created = []

    def tearDown(self):
        # Adding a Data field adds a column (DDL commits), so remove both by hand.
        for name in self.created:
            fieldname = frappe.db.get_value("Custom Field", name, "fieldname")
            frappe.delete_doc("Custom Field", name, force=True, ignore_permissions=True)
            if fieldname and frappe.db.has_column("HD Ticket", fieldname):
                frappe.db.sql_ddl(f"alter table `tabHD Ticket` drop column `{fieldname}`")
        frappe.clear_cache(doctype="HD Ticket")

    def _field(self, fieldname, reqd):
        doc = frappe.get_doc(
            {
                "doctype": "Custom Field",
                "dt": "HD Ticket",
                "fieldname": fieldname,
                "label": fieldname,
                "fieldtype": "Data",
                "reqd": reqd,
            }
        ).insert(ignore_permissions=True)
        self.created.append(doc.name)
        return doc

    def test_w0_5_sync_runs_once_on_insert_and_once_on_edit(self):
        from frappe_ticktix.plugins.helpdesk.template_sync import HelpdeskTemplateSyncManager

        with mock.patch.object(HelpdeskTemplateSyncManager, "sync_custom_fields", return_value={}) as sync:
            self._field(f"ticktix_w0_new_{frappe.generate_hash(length=6)}", 1)
            self.assertEqual(sync.call_count, 1, "insert syncs once, not twice")

            other = self._field(f"ticktix_w0_edit_{frappe.generate_hash(length=6)}", 0)
            self.assertEqual(sync.call_count, 1, "a field that is not mandatory does not sync")

            other.reqd = 1
            other.save(ignore_permissions=True)
            self.assertEqual(sync.call_count, 2, "editing a field to mandatory syncs")


# --------------------------------------------------------------------------------------
# W0-6 to W0-8: the registry
# --------------------------------------------------------------------------------------


class TestRegistry(UnitTestCase):
    def test_w0_6_every_wp0_key_is_registered_with_a_product_and_label(self):
        products = {p.code for p in registry.PRODUCTS} | {"platform", "ops"}
        for key in WP0_KEYS:
            with self.subTest(key=key):
                feature = registry.FEATURES_BY_KEY.get(key)
                self.assertIsNotNone(feature, f"{key} is not in the registry")
                self.assertIn(feature.product, products)
                self.assertTrue(feature.label)

    def test_w0_7_our_doctypes_exist_and_our_methods_resolve(self):
        """Our own doctypes (WP0 §7.2) exist and are placed under the key the spec names."""
        ours = {
            "TickTix Demo Data": "platform.demo_data",
            "TickTix Demo Record": "platform.demo_data",
            "Candidate": "hr.recruitment",
            "Live GEO Tracking": "hr.live_tracking",
            "Daily Travel Summary": "hr.live_tracking",
            "Geo Tracking Settings": "hr.live_tracking",
            "Location Tracking Settings": "hr.live_tracking",
            "POS Menu": "ops.canteen",
            "CustomerEmployee": "ops.canteen",  # PO-6: canteen only, not HR
        }
        for doctype, key in ours.items():
            with self.subTest(doctype=doctype):
                self.assertTrue(frappe.db.exists("DocType", doctype))
                self.assertIn(doctype, registry.FEATURES_BY_KEY[key].doctypes)
        for method in registry.METHOD_KEYS:
            if method.startswith("frappe_ticktix."):
                with self.subTest(method=method):
                    self.assertTrue(callable(frappe.get_attr(method)))

    def test_w0_7_customer_employee_is_canteen_only(self):
        """PO-6: CustomerEmployee is the canteen's, and no HR key covers it."""
        self.assertEqual(registry.keys_for_doctype("CustomerEmployee"), ("ops.canteen",))

    def test_w0_7_the_canteen_and_demo_endpoints_are_gated(self):
        self.assertIn("ops.canteen", registry.METHOD_KEYS["frappe_ticktix.api.pos_menu.get_pos_menu"])
        for name in ("get_status", "load_demo_data", "clear_demo_data", "check_clear"):
            self.assertIn("platform.demo_data", registry.METHOD_KEYS[f"frappe_ticktix.demo.api.{name}"])

    def test_w0_8_every_key_named_in_code_is_registered(self):
        literal = re.compile(r"""(?:has_feature|require_feature)\(\s*["']([a-z_]+\.[a-z_]+)["']""")
        for root, _dirs, files in os.walk(APP_DIR):
            if "node_modules" in root or "__pycache__" in root:
                continue
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(root, name)
                for key in literal.findall(open(path, encoding="utf-8").read()):
                    with self.subTest(file=os.path.relpath(path, APP_DIR), key=key):
                        self.assertIn(key, registry.FEATURES_BY_KEY)


# --------------------------------------------------------------------------------------
# W0-9 and W0-10: field visibility
# --------------------------------------------------------------------------------------


class TestFeatureFieldVisibility(IntegrationTestCase):
    def setUp(self):
        self.saved = {}
        for by_doctype in feature_fields.feature_fields().values():
            for doctype, fieldnames in by_doctype.items():
                for row in frappe.get_all(
                    "Custom Field",
                    filters={"dt": doctype, "fieldname": ["in", fieldnames]},
                    fields=["name", "hidden", "permlevel"],
                ):
                    self.saved[row.name] = {"hidden": row.hidden, "permlevel": row.permlevel}
        if not self.saved:
            self.skipTest("the lending and canteen custom fields are not on this site")

    def tearDown(self):
        # setup.run() and the field changes commit, so clean up by hand, not by rollback.
        frappe.set_user("Administrator")
        if frappe.db.exists("Customer", "W0 Lending Test"):
            frappe.delete_doc("Customer", "W0 Lending Test", force=True, ignore_permissions=True)
        for name, values in self.saved.items():
            frappe.db.set_value("Custom Field", name, values, update_modified=False)
        for doctype in ("Customer", "Contact", "Address", "Sales Order"):
            frappe.clear_cache(doctype=doctype)
        frappe.db.commit()

    def _field(self, doctype, fieldname):
        return frappe.db.get_value(
            "Custom Field", {"dt": doctype, "fieldname": fieldname}, ["hidden", "permlevel"], as_dict=True
        )

    def _assert_off(self):
        self.assertEqual(self._field("Customer", "custom_monthly_net_salary"), {"hidden": 1, "permlevel": 9})
        self.assertEqual(self._field("Contact", "custom_pan"), {"hidden": 1, "permlevel": 9})
        self.assertEqual(self._field("Address", "custom_residence_type"), {"hidden": 1, "permlevel": 9})
        canteen = self._field("Sales Order", "custom_customer_employee")
        if canteen:
            self.assertEqual(canteen.hidden, 1)
            self.assertEqual(canteen.permlevel, 0, "canteen fields are hidden, not made unreadable")

    def test_w0_9_keys_off_hide_the_fields_and_lending_data_cannot_be_read(self):
        if frappe.db.exists("Customer", "W0 Lending Test"):
            frappe.delete_doc("Customer", "W0 Lending Test", force=True, ignore_permissions=True)
        with helpers.use_plan(helpers.hr_free()):
            feature_fields.apply_feature_field_visibility()
        self._assert_off()

        customer = frappe.get_doc(
            {"doctype": "Customer", "customer_name": "W0 Lending Test", "custom_monthly_net_salary": 50000}
        ).insert(ignore_permissions=True)
        _ensure_client_admin()
        frappe.set_user(CLIENT_ADMIN)
        read = frappe.client.get("Customer", customer.name)
        frappe.set_user("Administrator")
        # Frappe blanks a field the user may not read (apply_fieldlevel_read_permissions).
        self.assertFalse(read.get("custom_monthly_net_salary"))
        self.assertEqual(
            frappe.db.get_value("Customer", customer.name, "custom_monthly_net_salary"), 50000,
            "the data stays in the table",
        )

    def test_w0_9_still_hidden_after_migrate_recreates_the_fields(self):
        from frappe_ticktix import install
        from frappe_ticktix.plugins.entitlements import setup

        with helpers.use_plan(helpers.hr_free()):
            with mock.patch.object(frappe.db, "commit"):
                install.setup_hr_customizations()
                setup.run()
        self._assert_off()

    def test_w0_10_keys_on_show_the_fields_again(self):
        with helpers.use_plan(helpers.hr_free()):
            feature_fields.apply_feature_field_visibility()
        with mock.patch.object(checks, "is_control_plane", return_value=True):
            feature_fields.apply_feature_field_visibility()
        self.assertEqual(self._field("Customer", "custom_monthly_net_salary"), {"hidden": 0, "permlevel": 0})
        self.assertEqual(self._field("Contact", "custom_pan"), {"hidden": 0, "permlevel": 0})
        canteen = self._field("Sales Order", "custom_customer_employee")
        if canteen:
            self.assertEqual(canteen.hidden, 0)


# --------------------------------------------------------------------------------------
# W0-11 and W0-12: the canteen and demo gates
# --------------------------------------------------------------------------------------


class TestCanteenGate(UnitTestCase):
    def test_w0_11_canteen_off_refuses_before_any_payment_call(self):
        with helpers.use_plan(helpers.hr_free()), mock.patch("razorpay.Client") as client:
            with self.assertRaises(frappe.PermissionError):
                payments.create_order("SO-W0")
            with self.assertRaises(frappe.PermissionError):
                payments.verify_payment("order", "payment", "signature")
            with self.assertRaises(frappe.PermissionError):
                pos_menu.get_pos_menu("Menu")
            client.assert_not_called()

    def test_w0_11_canteen_on_passes_the_gate(self):
        with helpers.use_plan(_canteen_plan()):
            payments._require_canteen()
            pos_menu._require_canteen()


class TestDemoDataGate(IntegrationTestCase):
    def test_w0_12_a_client_system_manager_is_refused(self):
        _ensure_client_admin()
        with helpers.use_plan(helpers.hr_free()), mock.patch.object(frappe, "enqueue") as enqueue:
            with signed_in_as(CLIENT_ADMIN, in_request=True):
                with self.assertRaises(frappe.PermissionError):
                    demo_api.load_demo_data()
            enqueue.assert_not_called()

    def test_w0_12_administrator_is_refused_too(self):
        """PO-4: Administrator is not Ticktix staff, so demo data is closed to it."""
        with helpers.use_plan(helpers.hr_free()), mock.patch.object(frappe, "enqueue") as enqueue:
            with signed_in_as("Administrator", in_request=True):
                with self.assertRaises(frappe.PermissionError):
                    demo_api.load_demo_data()
            enqueue.assert_not_called()

    def test_w0_12_verified_staff_pass_the_check(self):
        with helpers.use_plan(helpers.hr_free(staff=[f"zitadel:{SUBJECT}"])):
            with signed_in_as(CLIENT_ADMIN, staff_subject=SUBJECT, in_request=True):
                demo_api._require_staff()
