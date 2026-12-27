// Banners B1–B10 on the desk (WP6 §6.4). The rules are on the server
// (frappe_ticktix.plugins.lifecycle.banners.get_banners); this only draws them.
// At most two at once; "+n more" opens Plan and Usage.

frappe.provide("frappe.ticktix");

frappe.ticktix.banners = {
	method: "frappe_ticktix.plugins.lifecycle.banners",

	load() {
		if (!frappe.boot || !frappe.boot.ticktix_entitlements) return;
		frappe
			.call({ method: `${this.method}.get_banners`, type: "GET" })
			.then((r) => this.draw(r.message || []))
			.catch(() => {});
	},

	draw(banners) {
		$(".ticktix-banners").remove();
		if (!banners.length) return;
		const bar = $('<div class="ticktix-banners">');
		const esc = frappe.utils.escape_html;
		banners.slice(0, 2).forEach((b) => {
			const row = $(`<div class="ticktix-banner" style="padding:8px 16px;background:var(--alert-bg-${b.level});
				display:flex;gap:12px;align-items:center;">
				<span style="flex:1">${esc(b.text)}</span></div>`);
			(b.actions || []).forEach((a) => {
				const btn = $(`<button class="btn btn-xs btn-default">${esc(a.label || "")}</button>`);
				btn.on("click", () => this.act(a));
				row.append(btn);
			});
			if (b.dismissible) {
				const x = $(`<button class="btn btn-xs btn-link" title="${__("Dismiss")}">×</button>`);
				x.on("click", () =>
					frappe
						.call({ method: `${this.method}.dismiss`, args: { code: b.code, fingerprint: b.fingerprint } })
						.then(() => this.load())
				);
				row.append(x);
			}
			bar.append(row);
		});
		if (banners.length > 2) {
			bar.append(
				`<div style="padding:4px 16px"><a href="/app/plan-and-usage">${__("+{0} more", [banners.length - 2])}</a></div>`
			);
		}
		$(".main-section").prepend(bar);
	},

	act(a) {
		if (a.method) {
			frappe.confirm(a.confirm || __("Are you sure?"), () =>
				frappe.call({ method: a.method, args: a.args }).then(() => this.load())
			);
		} else if (a.url && a.url.startsWith("http")) {
			window.open(a.url, "_blank", "noopener");
		} else if (a.url) {
			window.location.href = a.url;
		}
	},
};

$(document).on("app_ready", () => {
	frappe.ticktix.banners.load();
	frappe.realtime.on("ticktix_plan_changed", () => frappe.ticktix.banners.load());
	frappe.realtime.on("ticktix_access_request", () => frappe.ticktix.banners.load());
	frappe.realtime.on("ticktix_access_request_answered", () => frappe.ticktix.banners.load());

	// "Plan and Usage" in the user menu, for the client's administrators (WP6 §7.1)
	const e = frappe.boot.ticktix_entitlements || {};
	if (e.is_company_admin || e.is_staff) {
		frappe.ui.toolbar.add_dropdown_button?.("User", __("Plan and Usage"), () =>
			frappe.set_route("plan-and-usage")
		);
	}
});

// D69: a record of a feature no longer on the plan opens read-only, with M5. The server
// refuses any change anyway; this only says so before the user tries.
$(document).on("form-refresh", (_event, frm) => {
	const message = frm?.doc?.__onload?.ticktix_read_only;
	if (!message) return;
	frm.set_intro(message, "yellow");
	frm.disable_save();
	frm.set_read_only();
	// set_read_only keeps cancel, and the toolbar is drawn before form-refresh: drop it and
	// redraw, so no Cancel or Amend button is offered (the server refuses them anyway, D69).
	frm.perm = (frm.perm || []).map((p) => ({ ...p, cancel: 0, amend: 0, submit: 0, delete: 0 }));
	frm.toolbar?.refresh();
});
