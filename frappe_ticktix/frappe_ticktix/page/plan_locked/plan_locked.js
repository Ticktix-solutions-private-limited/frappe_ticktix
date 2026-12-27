// The M1 / M2 page (WP2 §8.4): `/app/plan-locked?key=<feature key>`. The text comes from the
// server, which decides between M1 and M2 and never names another product's plan.

frappe.pages["plan-locked"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Not in your plan"),
		single_column: true,
	});
	wrapper.ticktix_body = $('<div class="ticktix-plan-locked" style="max-width: 640px; padding: 32px 0;"></div>').appendTo(page.main);
};

frappe.pages["plan-locked"].on_page_show = function (wrapper) {
	const key = frappe.utils.get_url_arg("key") || "";
	frappe
		.xcall("frappe_ticktix.plugins.entitlements.api.lock_message", { key })
		.then((message) => {
			wrapper.ticktix_body.empty().append($("<p class='text-muted'></p>").text(message));
		});
};
