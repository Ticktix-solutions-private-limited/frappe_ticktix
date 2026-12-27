// Work Site (WP7 §3). The server rules are the real check.
frappe.ui.form.on("Work Site", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Link existing"), () => {
			const d = new frappe.ui.Dialog({
				title: __("Link existing records"),
				fields: [
					{ fieldname: "shift_location", fieldtype: "Link", options: "Shift Location", label: __("Shift Location") },
					{ fieldname: "location", fieldtype: "Link", options: "Location", label: __("Asset Location") },
				],
				primary_action(values) {
					frappe
						.call("frappe_ticktix.frappe_ticktix.doctype.work_site.work_site.link_existing", {
							work_site: frm.doc.name,
							...values,
						})
						.then(() => {
							d.hide();
							frm.reload_doc();
						});
				},
			});
			d.show();
		});
	},
	geolocation(frm) {
		const value = frm.doc.geolocation && JSON.parse(frm.doc.geolocation);
		const point = value && value.features && value.features[0];
		if (point && point.geometry && point.geometry.type === "Point") {
			frm.set_value("longitude", point.geometry.coordinates[0]);
			frm.set_value("latitude", point.geometry.coordinates[1]);
		}
	},
});
