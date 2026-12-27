// WP7 §6.3: the assets this contract covers.
frappe.ui.form.on("Contract", {
	refresh(frm) {
		const features = (frappe.boot.ticktix_entitlements || {}).features || [];
		if (frm.is_new() || !features.includes("asset.client_site")) return;
		frm.add_custom_button(__("Assets under this contract"), () =>
			frappe.set_route("List", "Asset", { ticktix_amc_contract: frm.doc.name })
		);
	},
});
