app_name = "frappe_ticktix"
app_title = "Ticktix"
app_publisher = "Ticktix Solutions private limited"
app_description = "Ticktix Custom app"
app_email = "facilitix@ticktix.com"
app_license = "mit"

# Fixtures
# --------
# Exported via: bench --site <site> export-fixtures --app frappe_ticktix
fixtures = [
    {
        "dt": "Custom Field",
        "filters": [
            ["dt", "=", "Shift Assignment"],
            ["fieldname", "=", "custom_enable_live_geo_tracking"]
        ]
    },
    {
        "dt": "Custom Field",
        "filters": [
            ["dt", "=", "Sales Order"],
            ["fieldname", "in", [
                "custom_customer_order_status",
                "custom_payment_gateway_message",
                "custom_payment_gateway_status",
                "custom_customer_employee",
                "custom_payment_gateway_order_id",
                "custom_payment_gateway_payment_id"
            ]]
        ]
    },
    {
        "dt": "Custom Field",
        "filters": [
            ["dt", "=", "Contact"],
            ["fieldname", "in", [
                "custom_kyc_details_section",
                "custom_date_of_birth",
                "custom_pan",
                "custom_column_break_kyc",
                "custom_marital_status"
            ]]
        ]
    },
    {
        "dt": "Custom Field",
        "filters": [
            ["dt", "=", "Address"],
            ["fieldname", "=", "custom_residence_type"]
        ]
    },
    {
        "dt": "Custom Field",
        "filters": [
            ["dt", "=", "Customer"],
            ["fieldname", "in", [
                "custom_employment_tab",
                "custom_employment_type",
                "custom_column_break_employment_type",
                "custom_salaried_details_section",
                "custom_company_name",
                "custom_designation",
                "custom_total_work_experience",
                "custom_column_break_salaried",
                "custom_current_employer_experience",
                "custom_monthly_net_salary",
                "custom_salary_account_bank",
                "custom_self_employed_details_section",
                "custom_business_name",
                "custom_business_type",
                "custom_annual_turnover",
                "custom_column_break_self_employed",
                "custom_annual_income",
                "custom_years_in_business",
                "custom_gst_number",
                "custom_financial_tab",
                "custom_existing_emis",
                "custom_monthly_obligations",
                "custom_primary_bank",
                "custom_column_break_financial",
                "custom_credit_card_holder",
                "custom_number_of_credit_cards",
                "custom_existing_loan_types_section",
                "custom_existing_loan_type_personal_loan",
                "custom_existing_loan_type_home_loan",
                "custom_column_break_loan_types",
                "custom_existing_loan_type_vehicle_loan",
                "custom_existing_loan_type_business_loan",
                "custom_column_break_loan_types_2",
                "custom_existing_loan_type_gold_loan",
                "custom_loan_details_tab",
                "custom_loan_type",
                "custom_required_loan_amount",
                "custom_column_break_loan_details",
                "custom_preferred_tenure",
                "custom_loan_purpose"
            ]]
        ]
    },
    {
        "dt": "Module Onboarding",
        "filters": [
            ["name", "=", "Website"]
        ]
    },
    {
        "dt": "Onboarding Step",
        "filters": [
            ["name", "in", [
                "Add Blog Category",
                "Create Blogger",
                "Enable Website Tracking",
                "Introduction to Website",
                "Web Page Tour"
            ]]
        ]
    },
    {
        "dt": "DocType",
        "filters": [
            ["name", "in", ["Family Details", "Document", "Candidate", "States", "Division", "Branch Location"]]
        ]
    }
]

# App Logo - Set via hooks
# ------------------
# Provide app logo URL through hooks (this will be used as fallback by get_app_logo())
app_logo_url = "frappe_ticktix.plugins.branding.logo_manager.get_company_logo_url"

# Website Context - Will be set dynamically
# ------------------
# website_context will be set dynamically from site configuration
website_context = {
	"favicon": None,  # Will be set dynamically
	"splash_image": None,  # Will be set dynamically  
	"app_name": None,  # Will be set dynamically
	"app_title": None,  # Will be set dynamically
}

# Update website context dynamically from site config
update_website_context = [
	"frappe_ticktix.plugins.branding.logo_manager.update_website_context",
	# Entitlements WP5 §6.2: /crm only for CRM Agent, CRM Viewer or System Manager (D4)
	"frappe_ticktix.plugins.limits.crm_access.guard_crm_page",
]

# Entitlements WP5 §5: the storage ceiling, checked just before a file's bytes are written
before_write_file = ["frappe_ticktix.plugins.limits.storage.before_write_file"]

# Apps
# ------------------

# HRMS and ERPNext are hard dependencies, not optional integrations:
# override_doctype_class replaces Attendance and Salary Slip, and the hr plugins
# import hrms and erpnext at module level. Declaring them makes that explicit and
# stops the app being installed on a site that cannot run it.
#
# Consequence for entitlements (technical notes §9 row 1): every client site has HRMS and
# ERPNext installed, even a Helpdesk-only or CRM-only client. HR and ERP can
# therefore never be gated by "the app is not installed". They need the code
# gates on every site.
required_apps = ["erpnext", "hrms"]

# Each item in the list will be shown as an app in the apps page
add_to_apps_screen = [
	{
		"name": "frappe_ticktix",
		"logo": "/assets/frappe_ticktix/images/ticktix-icon.png",
		"title": "Ticktix",
		"route": "/desk/frappe-ticktix/customeremployee",
		# "has_permission": "frappe_ticktix.api.permission.has_app_permission"
	}
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# Carries the Plan and Usage page's styles and the D19 padlock. Written with the desk's own
# CSS variables, so it follows the theme and dark mode rather than fighting them.
#
# A bundle, not a plain /assets path, and that matters. Frappe serves /assets with
# `Cache-Control: max-age=43200`, so a plain filename is cached for twelve hours and a
# browser that loaded the file once keeps the old copy through a reload — the padlock went
# out, drew nothing, and no amount of reloading fixed it, because the browser was still
# running the version before the fix. A bundle is served from dist/ with a content hash in
# its name, so changing the file changes the URL and no client can be left on a stale copy.
app_include_css = "frappe_ticktix.bundle.css"
app_include_js = [
	"/assets/frappe_ticktix/js/ticktix_logout.js",
	# Candidate is a custom doctype, so doctype_js hooks are ignored for it
	"/assets/frappe_ticktix/js/candidate.js",
	# D19: a padlock on the sidebar items the plan does not reach. Decoration only; the
	# gates are on the server and do not consult it.
	"plan_locks.bundle.js",
	"help_menu.bundle.js",
	# WP6 §6.4: banners B1–B10
	"ticktix_banners.bundle.js",
]

# include js, css files in header of web template
web_include_css = [
	"/assets/frappe_ticktix/css/login_custom.css",
	"/assets/frappe_ticktix/css/helpdesk_custom.css"
]
web_include_js = [
	"/assets/frappe_ticktix/js/login_custom.js",
	"/assets/frappe_ticktix/js/helpdesk_custom.js"
]

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "frappe_ticktix/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# WP7 §3.5, §5.5, §6.3
doctype_js = {
	"Employee": "public/js/employee.js",
	"Contract": "public/js/contract.js",
	"Shift Assignment": "public/js/shift_assignment.js",
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "frappe_ticktix/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "frappe_ticktix.utils.jinja_methods",
# 	"filters": "frappe_ticktix.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "frappe_ticktix.install.before_install"
after_install = "frappe_ticktix.install.after_install"

# Migration
# ---------

after_migrate = [
	"frappe_ticktix.install.after_migrate",
	# Entitlements: seat events in line with the database after a migrate (WP3 §6.3)
	"frappe_ticktix.plugins.entitlements.meters.seats.after_migrate",
	# Entitlements WP5: CRM roles and the frozen markers
	"frappe_ticktix.plugins.limits.install.after_migrate",
]

# Uninstallation
# ------------

before_uninstall = "frappe_ticktix.install.before_uninstall"
# after_uninstall = "frappe_ticktix.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "frappe_ticktix.utils.before_app_install"
# after_app_install = "frappe_ticktix.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "frappe_ticktix.utils.before_app_uninstall"
# after_app_uninstall = "frappe_ticktix.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "frappe_ticktix.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways
#
# ENTITLEMENTS layers 4 and 5. Both hooks accept a "*" wildcard, which is what makes one
# central registry workable instead of 217 per-doctype entries: see
# frappe/permissions.py has_controller_permissions and frappe/model/db_query.py
# get_permission_query_conditions.
#
# Neither of these is the lock, for two reasons found while reading Frappe 16.56:
#   - has_permission fires only with a document in hand, so it cannot stop a list view or
#     a new document; and
#   - Administrator returns True before any hook runs, and our Press hands a site's
#     Administrator sign-in to the site's owner.
# The request guard and the write guard are what hold. These two make lists come back
# empty and refuse opening a gated or frozen document, which is most of what a user sees.

has_permission = {
	"*": "frappe_ticktix.plugins.entitlements.guards.docs.has_permission",
	# Ticktix staff: a client cannot open, change or delete a staff user (WP1 §7.8, D20)
	"User": "frappe_ticktix.plugins.entitlements.staff.user_has_permission",
	# Written by the system only; the client reads them (WP1 §6)
	"Ticktix Support Access Log": "frappe_ticktix.plugins.entitlements.access_log.log_has_permission",
	"Ticktix Access Request": "frappe_ticktix.plugins.entitlements.access_log.log_has_permission",
	# Written only by the meters (WP3 §2)
	"Ticktix Usage Snapshot": "frappe_ticktix.plugins.entitlements.access_log.log_has_permission",
	"Ticktix Seat Event": "frappe_ticktix.plugins.entitlements.access_log.log_has_permission",
	# Written only by limit behaviour (WP5 §9)
	"Ticktix Plan Change": "frappe_ticktix.plugins.entitlements.access_log.log_has_permission",
	"Ticktix Active Choice": "frappe_ticktix.plugins.entitlements.access_log.log_has_permission",
	# Written only by lifecycle (WP6 §2); a user reads their own dismissals
	"Ticktix Banner Dismissal": "frappe_ticktix.plugins.lifecycle.banners.dismissal_permission",
	"Ticktix Paused Automation": "frappe_ticktix.plugins.entitlements.access_log.log_has_permission",
}
# Entitlements WP5 §6.3: only a CRM Agent creates, edits or deletes CRM records (D4)
for _crm_doctype in ("CRM Lead", "CRM Deal", "CRM Organization", "CRM Task", "FCRM Note", "CRM Call Log"):
	has_permission[_crm_doctype] = "frappe_ticktix.plugins.limits.crm_access.has_crm_permission"

permission_query_conditions = {
	"*": "frappe_ticktix.plugins.entitlements.guards.docs.permission_query_conditions",
	# Ticktix staff are left out of the client's user lists and pickers (WP1 §7.8, D20)
	"User": "frappe_ticktix.plugins.entitlements.staff.user_query_conditions",
	# and out of the Helpdesk agent list (WP2 §9)
	"HD Agent": "frappe_ticktix.plugins.entitlements.guards.staff_lists.hd_agent_query_conditions",
	# a user's own banner dismissals only (WP6 §2.1)
	"Ticktix Banner Dismissal": "frappe_ticktix.plugins.lifecycle.banners.dismissal_query",
	# WP7 §3.4: customers never read Work Site directly
	"Work Site": "frappe_ticktix.plugins.work_site.permissions.query_conditions",
}

# Scheduler Events
# ----------------
# NOTE: Only ONE scheduler_events dict is allowed — the second definition
# below (lines ~251) has been merged here and removed to prevent silent override.

# DocType Class
# ---------------
# Override standard doctype classes

override_doctype_class = {
	"Attendance": "frappe_ticktix.plugins.hr.attendance.attendance_class_override.CustomAttendance",
	"Salary Slip": "frappe_ticktix.plugins.hr.payroll.salary_slip_class_override.CustomSalarySlip",
	"File": "frappe_ticktix.plugins.storage.file_class_override.TickTixFile"
}

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
	# Delete the File doc (and S3 object) when its Attach field / child row is removed
	#
	# ENTITLEMENTS: the write guard is added to THESE lists, not to a second "*" key.
	# Python keeps only the last copy of a duplicate dict key, so a second "*" would
	# silently discard everything above it. This is the gate that holds against a client
	# administrator, because it does not go through Frappe's permission system, which
	# Administrator short-circuits (TN §5 layer 3).
	"*": {
		# WP6 §3.4: the lifecycle write guard (read-only, suspended, closed), with the D28 inbound
		# channels. One function on every write event; returns at once while the account is active.
		"before_cancel": "frappe_ticktix.plugins.lifecycle.guard.check_write",
		"before_update_after_submit": "frappe_ticktix.plugins.lifecycle.guard.check_write",
		"before_rename": "frappe_ticktix.plugins.lifecycle.guard.check_write",
		# D69: a record of a feature no longer on the plan opens read-only, with M5
		"onload": "frappe_ticktix.plugins.entitlements.guards.kept_records.onload",
		"on_update": [
			"frappe_ticktix.plugins.storage.s3_attachment.delete_removed_attachments",
			# Entitlements: the support access log the client sees (WP1 §6.1, D20).
			# Returns at once unless Ticktix staff, or Administrator in a signed-in request.
			"frappe_ticktix.plugins.entitlements.access_log.log_staff_action",
		],
		"after_insert": [
			# while demo data loads, remember every document created (incl. side effects)
			"frappe_ticktix.demo.utils.track_insert",
			"frappe_ticktix.plugins.entitlements.access_log.log_staff_action",
		],
		"before_insert": [
			"frappe_ticktix.plugins.entitlements.guards.docs.before_insert",
			"frappe_ticktix.plugins.lifecycle.guard.check_write",
		],
		"validate": [
			"frappe_ticktix.plugins.entitlements.guards.docs.validate",
			"frappe_ticktix.plugins.lifecycle.guard.check_write",
		],
		"before_submit": [
			"frappe_ticktix.plugins.entitlements.guards.docs.before_submit",
			"frappe_ticktix.plugins.lifecycle.guard.check_write",
		],
		"on_trash": [
			"frappe_ticktix.plugins.entitlements.guards.docs.on_trash",
			"frappe_ticktix.plugins.entitlements.access_log.log_staff_action",
			"frappe_ticktix.plugins.lifecycle.guard.check_write",
		],
	},
	# IdP provisioning - push new users on creation, re-provision if a user
	# gains/changes an email later (e.g. Website Users created blank), and
	# sync a changed password to the IdP. "on_update" is the correct event
	# name (see zitadel_provisioner.provision_on_email_update's docstring -
	# this was wired to "after_save" until 2026-09-10, which is not a real
	# Frappe lifecycle event, so that hook never actually fired).
	"User": {
		# Entitlements: only our code links a user to Ticktix staff or marks a Company
		# Admin; Data Import, the REST API and the desk all pass through validate (WP1 §7.1).
		# An API key needs platform.integrations (WP2 W-20).
		"validate": [
			"frappe_ticktix.plugins.entitlements.staff.guard_staff_fields",
			"frappe_ticktix.plugins.entitlements.guards.write_guards.api_key",
			# Entitlements WP5 §3.4: a CRM Agent or agent role given within the cap
			"frappe_ticktix.plugins.limits.caps.user_validate",
		],
		"after_insert": [
			"frappe_ticktix.plugins.authentication.zitadel_provisioner.auto_provision_user",
			# Entitlements: seat events for helpdesk agents and CRM users (WP3 §6.2). Each
			# compares the user's seat with their last event, so firing twice writes once.
			"frappe_ticktix.plugins.entitlements.meters.hooks.user_changed",
		],
		"on_update": [
			"frappe_ticktix.plugins.authentication.zitadel_provisioner.provision_on_email_update",
			"frappe_ticktix.plugins.authentication.zitadel_provisioner.sync_password_change",
			"frappe_ticktix.plugins.entitlements.meters.hooks.user_changed",
		],
		"on_trash": "frappe_ticktix.plugins.entitlements.meters.hooks.user_deleted",
		"after_rename": "frappe_ticktix.plugins.entitlements.meters.hooks.user_renamed",
	},
	# Entitlements: a seat role disabled deletes its Has Role rows directly (WP3 §6.2)
	"Role": {"on_update": "frappe_ticktix.plugins.entitlements.meters.hooks.role_changed"},
	# Entitlements: helpdesk agents are billed on their peak at the same moment (D5). No-op
	# when Helpdesk is not installed, because the doctype never fires.
	"HD Agent": {
		# WP5 §3.3: the free cap on agents
		"before_insert": "frappe_ticktix.plugins.limits.caps.hd_agent_before_insert",
		"validate": "frappe_ticktix.plugins.limits.caps.hd_agent_validate",
		"after_insert": "frappe_ticktix.plugins.entitlements.meters.hooks.agent_changed",
		"on_update": "frappe_ticktix.plugins.entitlements.meters.hooks.agent_changed",
		"on_trash": "frappe_ticktix.plugins.entitlements.meters.hooks.agent_changed",
	},
	# Entitlements: the day's highest asset count, and the asset thresholds (WP3 §4.4, §10.4)
	"Asset": {
		"after_insert": "frappe_ticktix.plugins.entitlements.meters.hooks.asset_inserted",
		# WP5 §3.2, §7.4: the free cap, and a frozen asset is read-only (cancel stays open)
		"before_insert": "frappe_ticktix.plugins.limits.caps.asset_before_insert",
		"validate": [
			"frappe_ticktix.plugins.limits.freeze.asset_guard",
			"frappe_ticktix.plugins.limits.caps.asset_validate",
			"frappe_ticktix.plugins.assets.client_site.validate_asset",
		],
		"before_submit": "frappe_ticktix.plugins.limits.freeze.asset_guard",
		"on_update_after_submit": "frappe_ticktix.plugins.limits.freeze.asset_guard",
		"on_trash": "frappe_ticktix.plugins.limits.freeze.asset_guard",
		# WP7 §6.3: the work site the asset sits at, and its AMC contract
		"before_validate": "frappe_ticktix.plugins.assets.client_site.set_work_site",
	},
	# WP5 §7.4: nothing moves or is worked on for a frozen asset
	**{
		_dt: {
			"validate": "frappe_ticktix.plugins.limits.freeze.linked_asset_guard",
			"before_submit": "frappe_ticktix.plugins.limits.freeze.linked_asset_guard",
		}
		for _dt in ("Asset Movement", "Asset Maintenance", "Asset Repair", "Asset Value Adjustment",
			"Asset Shift Allocation", "Asset Capitalization")
	},
	"Asset Maintenance Log": {
		# WP5 §8.3: no new maintenance task without asset.maintenance
		"before_insert": "frappe_ticktix.plugins.limits.downgrade.maintenance_log_guard",
		"validate": "frappe_ticktix.plugins.limits.freeze.linked_asset_guard",
		"before_submit": "frappe_ticktix.plugins.limits.freeze.linked_asset_guard",
	},
	# WP6 §8.1: B10 to the Company Admins at once
	"Ticktix Access Request": {"after_insert": "frappe_ticktix.plugins.lifecycle.approval.on_request_created"},
	# WP5 §6.4: an accepted CRM invitation gets the CRM Agent seat
	"CRM Invitation": {"on_update": "frappe_ticktix.plugins.limits.crm_roles.on_invitation_update"},
	# ENTITLEMENTS layer 7: settings the plan owns.
	#
	# A client's System Manager can edit all of these, so a restriction that lived in one of
	# them would be a restriction the client could undo (F4, BR-15.2). Rather than take the
	# screens away — most of what is on them is genuinely theirs — the plan's values are put
	# back whenever they change one.
	#
	# The worked scenario is BRD §10.10: a client on Professional re-enables GPS tracking in
	# HR Settings, check-ins still store no location, and the attempt is logged. The real
	# defence there is the field strip in the write guard; this makes the screen tell the
	# truth as well.
	#
	# These run on `validate`, so the correction happens before the save and the client sees
	# the value they are left with rather than a silent revert on reload.
	"HR Settings": {
		"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"
	},
	"Location Tracking Settings": {
		"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"
	},
	"Geo Tracking Settings": {
		"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"
	},
	# Shift Type is a real doctype rather than a single, so its auto-attendance switch is
	# forced per record, which catches every save including an import.
	"Shift Type": {
		"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"
	},
	# No-ops when Helpdesk is not installed.
	"HD Settings": {
		"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"
	},
	# The rest of the settings the plan owns (WP2 §7.3). Each no-ops when its app is not
	# installed. Payroll Settings: india_payroll's statutory switches (C-1).
	# Entitlements write guards that depend on more than the doctype (WP2 §6)
	"Attendance Request": {"before_insert": "frappe_ticktix.plugins.entitlements.guards.write_guards.self_service"},
	"Compensatory Leave Request": {"before_insert": "frappe_ticktix.plugins.entitlements.guards.write_guards.self_service"},
	"HD Team": {"before_insert": "frappe_ticktix.plugins.entitlements.guards.write_guards.hd_team", "validate": "frappe_ticktix.plugins.entitlements.guards.write_guards.hd_team"},
	"DocType": {"before_insert": "frappe_ticktix.plugins.entitlements.guards.write_guards.custom_doctype"},
	"Assignment Rule": {"validate": "frappe_ticktix.plugins.entitlements.guards.write_guards.assignment_rule"},

	# Entitlements: nothing new in another currency without erp.multi_currency; open

	# foreign-currency invoices can be settled for 30 days (PO-10)

	"Quotation": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Sales Order": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Delivery Note": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Sales Invoice": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"POS Invoice": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Supplier Quotation": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Purchase Order": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Purchase Receipt": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Purchase Invoice": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Dunning": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Payment Entry": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Journal Entry": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Exchange Rate Revaluation": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Account": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Customer": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},

	"Supplier": {"validate": "frappe_ticktix.plugins.entitlements.guards.currency.validate", "before_cancel": "frappe_ticktix.plugins.entitlements.guards.currency.before_cancel"},
	"ERPNext HD Settings": {"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"},
	"FCRM Settings": {"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"},
	"ERPNext CRM Settings": {"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"},
	"CRM Twilio Settings": {"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"},
	"CRM Exotel Settings": {"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"},
	"CRM Enrichment Settings": {"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"},
	"Payroll Settings": {"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"},
	"Webhook": {"validate": "frappe_ticktix.plugins.entitlements.guards.settings.enforce"},
	# S3 attachment storage - no-ops unless enabled in TickTix S3 Settings
	"File": {
		# Entitlements: the storage ceiling. Refuses a new upload once the plan's ceiling is
		# full, warns the administrator at 80%, and never deletes anything (D16, message M6).
		# Export is exempt, so a client at their ceiling can still get their data out.
		"before_insert": "frappe_ticktix.plugins.entitlements.limits.check_storage",
		# Entitlements: a file's size is its real content, never the form's value (WP3 §4.10)
		"validate": "frappe_ticktix.plugins.entitlements.meters.hooks.file_true_size",
		"after_insert": [
			"frappe_ticktix.plugins.storage.s3_attachment.file_upload_to_s3",
			"frappe_ticktix.plugins.entitlements.meters.hooks.file_inserted",
			# WP5 §5: keep the cached storage figure current between counts
			"frappe_ticktix.plugins.limits.storage.after_insert",
		],
		"on_trash": [
			"frappe_ticktix.plugins.storage.s3_attachment.delete_from_cloud",
			"frappe_ticktix.plugins.storage.s3_attachment.clear_attach_fields",
			"frappe_ticktix.plugins.limits.storage.on_trash",
		]
	},
	# Entitlements: fair use on location points, which cost us database growth and count
	# towards the client's storage (F5, D6). Only the point is dropped; the person's shift,
	# check-in and travel summary are untouched.
	"Live GEO Tracking": {
		"before_insert": "frappe_ticktix.plugins.entitlements.limits.check_geo_points"
	},
	# Entitlements: a free plan's monthly ticket and lead figures WARN and never block
	# (D11). Hooked after_insert on purpose: a guard that runs once the record exists
	# cannot refuse it, and raising a ticket is the client's daily work (BRL-6).
	"HD Ticket": {
		# WP5 §8.3, D53: while helpdesk.teams is off, a new ticket goes to the default team
		"before_insert": "frappe_ticktix.plugins.limits.downgrade.default_team",
		"after_insert": "frappe_ticktix.plugins.entitlements.limits.check_soft_volume",
		# WP7 §4.2: work site, asset and "Complaint about"
		"validate": "frappe_ticktix.plugins.work_site.ticket.validate_ticket",
	},
	# WP7 §3.5: the Work Site next to the Shift Location
	"Shift Assignment": {"before_validate": "frappe_ticktix.plugins.work_site.sync.set_assignment_work_site"},
	# WP7 §6.3: a contract's end date is the AMC date of the assets it covers
	"Contract": {
		"on_submit": "frappe_ticktix.plugins.assets.client_site.contract_changed",
		"on_update_after_submit": "frappe_ticktix.plugins.assets.client_site.contract_changed",
	},
	# WP7 §7.2, §7.3: outgoing WhatsApp messages need the plan's key (incoming always stored)
	"WhatsApp Message": {"before_insert": "frappe_ticktix.plugins.whatsapp.guards.before_insert"},
	"CRM Lead": {
		"after_insert": "frappe_ticktix.plugins.entitlements.limits.check_soft_volume"
	},
	# Entitlements: no email limit by default, because clients send through their own mail
	# account and it costs us nothing. This bites only on a site put on a mail service we
	# pay for, and sign-in and password-reset email always goes out (D16, D11).
	"Email Queue": {
		"before_insert": "frappe_ticktix.plugins.entitlements.limits.check_email"
	},
	# HR Plugin - Employee Checkin
	"Employee Checkin": {
		"validate": "frappe_ticktix.plugins.hr.checkin.checkin_manager.validate",
		"before_insert": "frappe_ticktix.plugins.hr.checkin.checkin_manager.before_insert",
		"after_insert": "frappe_ticktix.plugins.hr.checkin.checkin_manager.after_insert"
	},
	# HR Plugin - Attendance
	"Attendance": {
		"validate": [
			"frappe_ticktix.plugins.hr.attendance.attendance_manager.validate",
			"frappe_ticktix.plugins.hr.attendance.attendance_status_override.override_attendance_validate"
		],
		"before_save": "frappe_ticktix.plugins.hr.attendance.attendance_manager.before_save",
		"after_insert": "frappe_ticktix.plugins.hr.attendance.attendance_manager.after_insert",
		"on_submit": "frappe_ticktix.plugins.hr.attendance.attendance_manager.on_submit"
	},
	# HR Plugin - Salary Slip (Payroll)
	"Salary Slip": {
		"validate": "frappe_ticktix.plugins.hr.payroll.salary_slip_override.override_salary_slip_validate"
	},
	# Helpdesk Plugin - Auto-sync custom fields to templates.
	# on_update only: it runs on insert and on every save, so an after_insert entry as well
	# would sync a new field twice. Frappe has no after_save event (WP0 §3, code review C-2).
	"Custom Field": {
		"on_update": "frappe_ticktix.plugins.helpdesk.template_sync.auto_sync_on_custom_field_change"
	},
	# HR Employee ID Generator Plugin - Auto-generate employee IDs
	"Employee": {
		"before_insert": [
			"frappe_ticktix.plugins.hr.employee_id_generator.hooks.before_insert_employee",
			# Entitlements WP5 §3.1: the free cap on employees
			"frappe_ticktix.plugins.limits.caps.employee_before_insert",
		],
		"validate": [
			"frappe_ticktix.plugins.hr.employee_id_generator.hooks.validate_employee",
			# Entitlements: an employee editing their own profile needs self-service (W-6)
			"frappe_ticktix.plugins.entitlements.guards.write_guards.self_service_profile",
			# WP5 §3.1: reactivating or moving company counts as adding
			"frappe_ticktix.plugins.limits.caps.employee_validate",
		],
		# Entitlements: an employee added or its status changed: check the thresholds (WP3 §10.4)
		"after_insert": "frappe_ticktix.plugins.entitlements.meters.hooks.employee_changed",
		"on_update": "frappe_ticktix.plugins.entitlements.meters.hooks.employee_changed",
	}
}

# Scheduled Tasks
# ---------------
scheduler_events = {
	# Runs once per day at the system-scheduler cadence (midnight)
	"daily": [
		"frappe_ticktix.plugins.hr.attendance.attendance_manager.mark_absent_for_missing_checkins",
		"frappe_ticktix.plugins.hr.attendance.attendance_manager.mark_attendance_for_unscheduled_employees",
		"frappe_ticktix.plugins.hr.attendance.attendance_manager.remark_for_active_employees",
		# Raw location points are kept for the number of days the plan sets, 90 by default.
		# Daily travel summaries are kept for the whole subscription (D6).
		"frappe_ticktix.plugins.entitlements.retention.purge_location_history",
		# WP5 §8.5: freeze or give back what a missed plan change left, close repair windows;
		# freeze the employees held back for the trial's last payroll
		"frappe_ticktix.plugins.limits.jobs.daily_reconcile",
		"frappe_ticktix.plugins.limits.jobs.deferred_hr_freeze",
	],
	"hourly": [
		# Staff no longer on the list, or past their dates, are disabled and signed out
		# (WP1 §7.7). Also run after every successful plan fetch.
		"frappe_ticktix.plugins.entitlements.staff.staff_expiry_job",
		# Entitlements: seat events for changes no hook saw, and a usage report not yet
		# accepted by our ERP (WP3 §6.3, §9.2)
		"frappe_ticktix.plugins.entitlements.meters.seats.reconcile",
		"frappe_ticktix.plugins.entitlements.meters.reporter.retry_job",
		# WP6 §4.3: pause or resume automations if a plan change was missed
		"frappe_ticktix.plugins.lifecycle.automations.reconcile",
		# WP7 §7.1: a frappe_whatsapp install by Press that ran no migrate
		"frappe_ticktix.plugins.whatsapp.setup.hourly",
	],
	# Cron-based jobs for precise timing
	"cron": {
		# -----------------------------------------------------------------
		# Runs at 00:30 daily so we process the full previous day window
		# (00:00:00 to 23:59:59) after data for that day has settled.
		# then restart bench.
		# -----------------------------------------------------------------
		"30 0 * * *": [
			"frappe_ticktix.services.geo_processing.run_daily_travel_summary",
		],
		# Entitlements: fetch the plan from our ERP. This is only the safety net — an ops
		# change arrives in seconds through the signed "refresh now" call (TN §7.4).
		"*/5 * * * *": [
			"frappe_ticktix.plugins.entitlements.plan.fetch",
			# A staff access request not answered in 60 minutes expires (WP1 §6.2)
			"frappe_ticktix.plugins.entitlements.staff.expire_access_requests",
		],
		# Entitlements meters (WP3 §8, §9): seat baselines on the 1st at 00:05, the daily
		# reading of yesterday at 00:20, the weekly report on Monday at 02:30, and the month
		# just ended on the 1st at 03:00, after that day's reading is in.
		"5 0 1 * *": ["frappe_ticktix.plugins.entitlements.meters.snapshot.month_start_job"],
		"20 0 * * *": ["frappe_ticktix.plugins.entitlements.meters.snapshot.daily_snapshot_job"],
		"30 2 * * 1": ["frappe_ticktix.plugins.entitlements.meters.reporter.weekly_report_job"],
		"0 3 1 * *": ["frappe_ticktix.plugins.entitlements.meters.reporter.month_report_job"],
	},
}

# Testing
# -------

# before_tests = "frappe_ticktix.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "frappe_ticktix.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "frappe_ticktix.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["frappe_ticktix.utils.before_request"]
# after_request = ["frappe_ticktix.utils.after_request"]

# Job Events
# ----------
# before_job = ["frappe_ticktix.utils.before_job"]
# after_job = ["frappe_ticktix.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"frappe_ticktix.auth.validate"
# ]

# Override /login to redirect to TickTix OAuth (Zitadel)
override_whitelisted_methods = {
	"login": "frappe_ticktix.api.ticktix_login",
	"logout": "frappe_ticktix.api.ticktix_logout"
}

# Expose TickTix as a social login provider
override_whitelisted_methods["frappe.integrations.oauth2_logins.get_social_login_providers"] = "frappe_ticktix.plugins.authentication.oauth_provider.get_social_login_providers"

# Override login callback path if needed (frappe uses /api/method/frappe.integrations.oauth2_logins.custom/<provider>)
# We provide a custom handler for OAuth callbacks that properly handles TickTix user ID mapping
override_whitelisted_methods["frappe.integrations.oauth2_logins.custom"] = "frappe_ticktix.plugins.authentication.login_callback.custom_oauth_handler"


# Mobile app support endpoints
override_whitelisted_methods["frappe_ticktix.api.mobile_login"] = "frappe_ticktix.api.mobile_login"
override_whitelisted_methods["frappe_ticktix.api.mobile_logout"] = "frappe_ticktix.api.mobile_logout"

# Entitlements (WP2 §8.3, §9): Ticktix staff left out of the Helpdesk and CRM user lists, and
# CRM's WhatsApp and calling tabs answered by the plan. Each wraps the app's own method.
override_whitelisted_methods["helpdesk.api.session.get_users"] = "frappe_ticktix.plugins.entitlements.guards.staff_lists.helpdesk_get_users"
override_whitelisted_methods["crm.api.session.get_users"] = "frappe_ticktix.plugins.entitlements.guards.staff_lists.crm_get_users"
# WP5 §6.4 wraps WP2's staff-list wrappers: the CRM Agent seat, within the cap
override_whitelisted_methods["crm.api.user.add_existing_users"] = "frappe_ticktix.plugins.limits.crm_roles.add_existing_users"
override_whitelisted_methods["crm.api.user.update_user_role"] = "frappe_ticktix.plugins.limits.crm_roles.update_user_role"
override_whitelisted_methods["crm.api.user.remove_crm_roles_from_user"] = "frappe_ticktix.plugins.limits.crm_roles.remove_crm_roles_from_user"
override_whitelisted_methods["crm.api.whatsapp.is_whatsapp_enabled"] = "frappe_ticktix.plugins.entitlements.guards.spa.crm_whatsapp_enabled"
# WP7 §7.3
override_whitelisted_methods["crm.api.whatsapp.is_whatsapp_installed"] = "frappe_ticktix.plugins.whatsapp.guards.crm_whatsapp_installed"
override_whitelisted_methods["crm.integrations.api.is_call_integration_enabled"] = "frappe_ticktix.plugins.entitlements.guards.spa.crm_calls_enabled"

# Company logo utility endpoint
override_whitelisted_methods["frappe_ticktix.plugins.branding.logo_manager.get_company_logo"] = "frappe_ticktix.plugins.branding.logo_manager.get_company_logo"

# JWT Authentication API endpoints
override_whitelisted_methods["frappe_ticktix.plugins.authentication.user_mapper.get_jwt_user_info"] = "frappe_ticktix.plugins.authentication.user_mapper.get_jwt_user_info"
override_whitelisted_methods["frappe_ticktix.plugins.authentication.user_mapper.sync_jwt_user_data"] = "frappe_ticktix.plugins.authentication.user_mapper.sync_jwt_user_data" 
override_whitelisted_methods["frappe_ticktix.plugins.authentication.jwt_validator.test_jwt_config"] = "frappe_ticktix.plugins.authentication.jwt_validator.test_jwt_config"
override_whitelisted_methods["frappe_ticktix.plugins.authentication.jwt_validator.clear_jwks_cache"] = "frappe_ticktix.plugins.authentication.jwt_validator.clear_jwks_cache"

# HR Plugin - Attendance Status API endpoint
override_whitelisted_methods["frappe_ticktix.plugins.hr.attendance.attendance_status_override.get_status_options_for_client"] = "frappe_ticktix.plugins.hr.attendance.attendance_status_override.get_status_options_for_client"

# HR Plugin - Attendance Manager API endpoints
override_whitelisted_methods["frappe_ticktix.plugins.hr.attendance.attendance_manager.mark_attendance"] = "frappe_ticktix.plugins.hr.attendance.attendance_manager.mark_attendance"
override_whitelisted_methods["frappe_ticktix.plugins.hr.attendance.attendance_manager.mark_bulk_attendance"] = "frappe_ticktix.plugins.hr.attendance.attendance_manager.mark_bulk_attendance"
override_whitelisted_methods["frappe_ticktix.plugins.hr.attendance.attendance_manager.get_attendance_summary"] = "frappe_ticktix.plugins.hr.attendance.attendance_manager.get_attendance_summary"

# JWT API test endpoints  
override_whitelisted_methods["frappe_ticktix.api.v1.jwt_api.test_jwt_auth"] = "frappe_ticktix.api.v1.jwt_api.test_jwt_auth"
override_whitelisted_methods["frappe_ticktix.api.v1.jwt_api.get_user_profile"] = "frappe_ticktix.api.v1.jwt_api.get_user_profile"
override_whitelisted_methods["frappe_ticktix.api.v1.jwt_api.mobile_api_info"] = "frappe_ticktix.api.v1.jwt_api.mobile_api_info"
override_whitelisted_methods["frappe_ticktix.api.v1.jwt_api.health_check"] = "frappe_ticktix.api.v1.jwt_api.health_check"

# Session diagnostic endpoint (moved to tests/diagnostics)
override_whitelisted_methods["frappe_ticktix.tests.diagnostics.session_check.check_session_state"] = "frappe_ticktix.tests.diagnostics.session_check.check_session_state"

# HR Plugin - Employee Checkin API
override_whitelisted_methods["frappe_ticktix.plugins.hr.checkin.checkin_manager.get_current_shift_for_employee"] = "frappe_ticktix.plugins.hr.checkin.checkin_manager.get_current_shift_for_employee"
override_whitelisted_methods["frappe_ticktix.plugins.hr.checkin.checkin_manager.create_checkin"] = "frappe_ticktix.plugins.hr.checkin.checkin_manager.create_checkin"

# Daily Travel Summary API endpoints
override_whitelisted_methods["frappe_ticktix.api.geo_tracking.get_employee_travel_summary"] = "frappe_ticktix.api.geo_tracking.get_employee_travel_summary"
override_whitelisted_methods["frappe_ticktix.api.geo_tracking.get_team_travel_summary"] = "frappe_ticktix.api.geo_tracking.get_team_travel_summary"
override_whitelisted_methods["frappe_ticktix.api.geo_tracking.reprocess_travel_summary"] = "frappe_ticktix.api.geo_tracking.reprocess_travel_summary"
override_whitelisted_methods["frappe_ticktix.api.geo_tracking.trigger_batch_processing"] = "frappe_ticktix.api.geo_tracking.trigger_batch_processing"

# Payment Gateway API endpoints
override_whitelisted_methods["frappe_ticktix.api.v1.payments.create_order"] = "frappe_ticktix.api.v1.payments.create_order"
override_whitelisted_methods["frappe_ticktix.api.v1.payments.verify_payment"] = "frappe_ticktix.api.v1.payments.verify_payment"

# Helpdesk Plugin - Template field sync API endpoints
override_whitelisted_methods["frappe_ticktix.plugins.helpdesk.template_sync.sync_helpdesk_template_fields"] = "frappe_ticktix.plugins.helpdesk.template_sync.sync_helpdesk_template_fields"
override_whitelisted_methods["frappe_ticktix.plugins.helpdesk.template_sync.get_helpdesk_template_info"] = "frappe_ticktix.plugins.helpdesk.template_sync.get_helpdesk_template_info"

# Entitlements API endpoints
#
# refresh is called by our ERP, signed with this site's secret, and is how an ops change
# reaches a client in seconds rather than waiting out the five-minute fetch (TN §7.4).
# Ticktix staff sign-in (WP1 §7.2): the short name is what "Open as staff" in our ERP links to.
override_whitelisted_methods["frappe_ticktix.staff_login"] = "frappe_ticktix.plugins.entitlements.staff.staff_login"
override_whitelisted_methods["frappe_ticktix.plugins.entitlements.api.refresh"] = "frappe_ticktix.plugins.entitlements.api.refresh"

# The client's own Plan and Usage page: every meter with its live count, its allowance and
# its written definition, which is the same wording the invoice uses (BR-9, BRL-12).
override_whitelisted_methods["frappe_ticktix.plugins.entitlements.api.plan_and_usage"] = "frappe_ticktix.plugins.entitlements.api.plan_and_usage"
override_whitelisted_methods["frappe_ticktix.plugins.entitlements.api.monthly_history"] = "frappe_ticktix.plugins.entitlements.api.monthly_history"

# Which views the mobile app may show. Closes the F4 back door where the HR app's salary
# slip, expense claim and advance screens would otherwise be visible on a plan without them.
override_whitelisted_methods["frappe_ticktix.plugins.entitlements.guards.frontend.mobile_app_views"] = "frappe_ticktix.plugins.entitlements.guards.frontend.mobile_app_views"

# "Choose what stays active", for a client whose plan now includes less than they are using.
# Nothing is ever deleted: what is over the cap is read-only and exportable, and the client
# can swap which records are active at any time (D13, banner B7).
override_whitelisted_methods["frappe_ticktix.plugins.limits.freeze.get_choice"] = "frappe_ticktix.plugins.limits.freeze.get_choice"
override_whitelisted_methods["frappe_ticktix.plugins.limits.freeze.save_choice"] = "frappe_ticktix.plugins.limits.freeze.save_choice"

# D19: the apps screen. Frappe asks each app's own has_permission, and ERPNext's says yes to
# every desk user, so there is no hook to answer from. The question is not "may you use
# ERPNext" but "is anything you bought inside it" -- ERPNext stays for a client who bought
# only Asset Management, and goes for one who bought only HR (navigation document §6).
override_whitelisted_methods["frappe.apps.get_apps"] = "frappe_ticktix.plugins.entitlements.guards.navigation.get_apps"

# D19: a workspace page's own tiles. extend_bootinfo prunes the sidebars, but the page a
# sidebar opens onto carries its own shortcuts, link cards, charts and quick lists, built
# from the workspace record with no idea of the plan. That is why Shift & Attendance -- a
# sidebar HR Professional includes -- opened with a "not permitted" dialog: the page carries
# a Shift Request shortcut, Workforce-only, and the shortcut widget counts its records on
# load. D19 line 50: no popup on opening a product the client bought.
override_whitelisted_methods["frappe.desk.desktop.get_desktop_page"] = "frappe_ticktix.plugins.entitlements.guards.navigation.get_desktop_page"

# Intercept website requests so that visiting /login redirects to TickTix
# Add JWT middleware for API authentication (runs before TickTix redirect)
before_request = [
	"frappe_ticktix.plugins.authentication.jwt_middleware.jwt_auth_middleware",  # JWT auth for API requests
	"frappe_ticktix.api.force_ticktix_login",  # TickTix redirect for browser requests
	# Entitlements: end a staff session whose person is no longer staff (WP1 §7.6)
	"frappe_ticktix.plugins.entitlements.staff.check_staff_request",
	# Entitlements: /helpdesk, /crm and /hrms for a product the plan does not carry (WP2 §8.3)
	"frappe_ticktix.plugins.entitlements.guards.spa.route_guard",
	# WP6 §3.3, §4.4: a manual email pull is the email channel; refuse direct-write methods
	"frappe_ticktix.plugins.lifecycle.actors.set_request_context",
	# WP6 §5: a paused account sends the client's users to the contact page
	"frappe_ticktix.plugins.lifecycle.suspended.check_request",
]

# WP6 §3.3: the email pull job is the email channel
before_job = ["frappe_ticktix.plugins.lifecycle.actors.set_job_context"]

# Entitlements: the HR app's tabs for features the plan does not include are hidden (WP2 §8.3)
after_request = [
	"frappe_ticktix.plugins.entitlements.guards.spa.inject_script",
	# WP6 §6.5: banners in the Helpdesk, CRM and HR apps
	"frappe_ticktix.plugins.lifecycle.spa_inject.add_banner_script",
]

# ENTITLEMENTS layer 2, the request guard. Registered in auth_hooks, NOT before_request:
# Frappe runs before_request before it signs in an API-key, OAuth or token caller
# (frappe/app.py init_request, then validate_auth), so in before_request those callers are
# still Guest and staff or per-user rules come out wrong. validate_auth runs auth_hooks
# after the cookie session, the JWT middleware above, API keys and OAuth have all set the
# user, so every channel, the mobile app included, reaches the guard as its real user
# (WP2 §4.5, code review CS-5, BR-16).
auth_hooks = [
	# The staff check again, after Frappe has signed in API-key and token callers (WP1 §7.6)
	"frappe_ticktix.plugins.entitlements.staff.check_staff_request",
	"frappe_ticktix.plugins.entitlements.guards.request.guard"
]


# Add company logo to boot information
extend_bootinfo = [
	"frappe_ticktix.plugins.branding.logo_manager.extend_bootinfo",
	# ENTITLEMENTS layer 6: the plan, the features that are on, and the banners, worked out
	# on the server so the desk, the mobile app and the portals cannot disagree (BR-16).
	"frappe_ticktix.plugins.entitlements.guards.frontend.extend_bootinfo",
	# ENTITLEMENTS D19: take off the menus what this client has not bought, and mark what
	# their plan does not reach as locked for administrators. Last, so it prunes the
	# finished sidebars, icons and apps rather than ones still being built.
	"frappe_ticktix.plugins.entitlements.guards.navigation.prune",
]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

default_log_clearing_doctypes = {
	# The client's record of Ticktix support access: kept 3 years (WP1 §6)
	"Ticktix Support Access Log": 1095,
	"Ticktix Access Request": 1095,
	# Meter readings and seat events: 25 months (WP3 §2)
	"Ticktix Usage Snapshot": 761,
	"Ticktix Seat Event": 761,
	# What the site did on a plan change: 3 years (WP5 §9.1)
	"Ticktix Plan Change": 1095,
	# WP6 §2.1
	"Ticktix Banner Dismissal": 365,
}

