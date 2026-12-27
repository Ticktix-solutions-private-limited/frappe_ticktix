// WP7 §3.5: the Shift Location picker leaves out inactive work sites.
frappe.ui.form.on("Shift Assignment", {
	setup(frm) {
		frm.set_query("shift_location", () => ({ query: "frappe_ticktix.plugins.work_site.sync.shift_location_query" }));
	},
});
