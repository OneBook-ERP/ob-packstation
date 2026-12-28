app_name = "ob_packstation"
app_title = "Pack Station"
app_publisher = "Harris2609"
app_description = "Weigh and pack station"
app_email = "harrisfranklin14@gmail.com"
app_license = "mit"

# Apps
# ------------------

# Carton links to Item, Company, Warehouse, Batch and Work Order.
required_apps = ["erpnext"]

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "ob_packstation",
# 		"logo": "/assets/ob_packstation/logo.png",
# 		"title": "Pack Station",
# 		"route": "/ob_packstation",
# 		"has_permission": "ob_packstation.api.permission.has_app_permission",
# 	}
# ]

# The dock, the rail down the left of the desk, is a document rather than a hook. Author it in
# Manage Dock on a developer-mode site and press Export to App, and it is written to
# `ob_packstation/dock/ob_packstation/ob_packstation.json` for git to carry. An app that ships none has no
# rail: its sidebar gets a switcher in the header instead.
#
# A companion app, one that extends a host app rather than standing on its own, says so with
# `mount_on` on that same record, and its entries are appended to the host's rail. Mounting keeps
# the companion off the apps screen, so it takes precedence over any add_to_apps_screen above.

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/ob_packstation/css/ob_packstation.css"
# app_include_js = "/assets/ob_packstation/js/ob_packstation.js"

# include js, css files in header of web template
# web_include_css = "/assets/ob_packstation/css/ob_packstation.css"
# web_include_js = "/assets/ob_packstation/js/ob_packstation.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "ob_packstation/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_kanban_js = {"doctype" : "public/js/doctype_kanban.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "ob_packstation/public/icons.svg"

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

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "ob_packstation.utils.jinja_methods",
# 	"filters": "ob_packstation.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "ob_packstation.install.before_install"
# after_install = "ob_packstation.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "ob_packstation.uninstall.before_uninstall"
# after_uninstall = "ob_packstation.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "ob_packstation.utils.before_app_install"
# after_app_install = "ob_packstation.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "ob_packstation.utils.before_app_uninstall"
# after_app_uninstall = "ob_packstation.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "ob_packstation.build.after_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "ob_packstation.notifications.get_notification_config"

# Awesome Bar
# -----------
# Extra search results: list of dicts with label, description, route, index.
# route: ["List", "ToDo"], "/desk/docs/some/page", or "https://example.com"
# awesomebar_search = ["ob_packstation.search.awesomebar_results"]

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"ob_packstation.tasks.all"
# 	],
# 	"daily": [
# 		"ob_packstation.tasks.daily"
# 	],
# 	"hourly": [
# 		"ob_packstation.tasks.hourly"
# 	],
# 	"weekly": [
# 		"ob_packstation.tasks.weekly"
# 	],
# 	"monthly": [
# 		"ob_packstation.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "ob_packstation.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "ob_packstation.custom.task.CustomTaskMixin"
# }

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "ob_packstation.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "ob_packstation.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["ob_packstation.utils.before_request"]
# after_request = ["ob_packstation.utils.after_request"]

# Job Events
# ----------
# before_job = ["ob_packstation.utils.before_job"]
# after_job = ["ob_packstation.utils.after_job"]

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
# 	"ob_packstation.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

# Stock posting: keep a Carton in step with its Stock Entry, and retry cartons waiting to post.
doc_events = {
	"Purchase Receipt": {
		"on_submit": "ob_packstation.roll_receipt.on_receipt_submit",
		"on_cancel": "ob_packstation.roll_receipt.on_receipt_cancel",
	},
	"Batch": {"validate": "ob_packstation.roll_weights.validate_batch"},
	"Stock Entry": {
		"on_submit": "ob_packstation.stock_posting.on_stock_entry_submit",
		"before_cancel": "ob_packstation.shift_close.before_stock_entry_cancel",
		"on_cancel": "ob_packstation.stock_posting.on_stock_entry_cancel",
		"on_trash": "ob_packstation.stock_posting.on_stock_entry_trash",
		"validate": "ob_packstation.stock_posting.on_stock_entry_validate",
		"after_insert": "ob_packstation.stock_posting.on_stock_entry_after_insert",
	},
	"Work Order": {"before_cancel": "ob_packstation.shift_close.before_work_order_cancel"},
	"Job Card": {"before_cancel": "ob_packstation.shift_close.before_job_card_cancel"},
}

scheduler_events = {
	"daily": ["ob_packstation.telemetry.clear_old_samples"],
	"cron": {
		"*/5 * * * *": [
			"ob_packstation.stock_posting.sweep_pending",
			"ob_packstation.status_log.mark_offline_stations",
		],
	}
}

# Roll fields on Batch (custom fields, so they are created here and by a patch).
after_install = "ob_packstation.roll_fields.setup_roll_fields"
after_migrate = ["ob_packstation.roll_fields.setup_roll_fields"]
