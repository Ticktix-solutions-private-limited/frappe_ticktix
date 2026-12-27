// WP7 §5.5: complaints about this employee, for HR. HR users cannot open the ticket itself.
frappe.ui.form.on("Employee", {
	refresh(frm) {
		const features = (frappe.boot.ticktix_entitlements || {}).features || [];
		if (frm.is_new() || !features.includes("helpdesk.staff_on_ticket")) return;
		if (!frappe.user.has_role("HR Manager") && !frappe.user.has_role("HR User")) return;
		frappe
			.call({
				method: "frappe_ticktix.plugins.work_site.on_duty.complaint_history",
				args: { employee: frm.doc.name },
				type: "GET",
			})
			.then((r) => {
				const rows = r.message || [];
				if (!rows.length) return;
				const esc = frappe.utils.escape_html;
				const html = rows
					.map(
						(t) => `<div>${esc(t.opening_date ? moment(t.opening_date).format("D MMMM YYYY") : "")} · ${esc(t.subject || "")}
						${t.work_site ? "· " + esc(t.work_site) : ""} · ${esc(__(t.status || ""))}</div>`
					)
					.join("");
				frm.dashboard.add_section(html, __("Complaints"));
			});
	},
});
