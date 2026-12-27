// Choose what stays active (WP5 §7.3, D13, banner B7).
//
// One tab per product whose cap is passed now, or will be when a trial ends or a booked
// downgrade to Free takes effect. The administrator ticks at most `cap` records; the rest are
// frozen (read-only, never deleted). The choice can be changed at any time.

frappe.provide("frappe.ticktix");

const TICKTIX_KEEP_PRODUCTS = [
	["hr", __("Employees")],
	["asset", __("Assets")],
	["helpdesk", __("Helpdesk agents")],
	["crm", __("CRM users")],
];

frappe.pages["ticktix-keep-active"].on_page_load = function (wrapper) {
	frappe.ticktix.keep_active = new frappe.ticktix.KeepActive(wrapper);
};

frappe.ticktix.KeepActive = class KeepActive {
	constructor(wrapper) {
		this.page = frappe.ui.make_app_page({
			parent: wrapper,
			title: __("Choose What Stays Active"),
			single_column: true,
		});
		this.body = $('<div class="ticktix-keep-active">').appendTo(this.page.main);
		this.page.set_primary_action(__("Save"), () => this.save(), "check");
		this.load();
	}

	async load() {
		this.body.html(`<div class="text-muted">${__("Loading…")}</div>`);
		this.tabs = [];
		for (const [product, label] of TICKTIX_KEEP_PRODUCTS) {
			try {
				const r = await frappe.call({
					method: "frappe_ticktix.plugins.limits.freeze.get_choice",
					args: { product },
				});
				const d = r.message || {};
				if (d.cap != null && d.records.length > d.cap) this.tabs.push({ ...d, label });
			} catch (e) {
				// not allowed or not installed: no tab
			}
		}
		this.render();
	}

	render() {
		this.body.empty();
		if (!this.tabs.length) {
			this.body.html(
				`<div class="text-muted">${__("Nothing is above your plan's limits, so everything stays active.")}</div>`
			);
			return;
		}
		for (const tab of this.tabs) {
			const ticked = new Set(tab.ticked);
			const section = $(`<div class="frappe-card p-3 mb-4" data-product="${tab.product}">
				<h5>${frappe.utils.escape_html(tab.label)}</h5>
				<p class="text-muted small">${
					tab.deadline
						? __("Your plan will include {0} from {1}. Choose which stay active.", [tab.cap, moment(tab.deadline).format("D MMMM YYYY")])
						: __("Your plan includes {0}. The others are read-only; nothing has been deleted.", [tab.cap])
				}</p>
				<div class="count small mb-2"></div>
				<div class="rows"></div>
			</div>`).appendTo(this.body);
			const count = () => {
				const n = section.find("input:checked").length;
				section.find(".count").text(__("{0} of {1}", [n, tab.cap]));
				section.find("input:not(:checked)").prop("disabled", n >= tab.cap);
			};
			for (const rec of tab.records) {
				$(`<label class="d-block">
					<input type="checkbox" value="${frappe.utils.escape_html(rec.name)}" ${ticked.has(rec.name) ? "checked" : ""}>
					${frappe.utils.escape_html(rec.title)}${rec.frozen ? ` <span class="text-muted">(${__("read-only")})</span>` : ""}
				</label>`)
					.appendTo(section.find(".rows"))
					.find("input")
					.on("change", count);
			}
			count();
		}
	}

	async save() {
		for (const tab of this.tabs) {
			const keep = this.body
				.find(`[data-product="${tab.product}"] input:checked`)
				.map((_, el) => el.value)
				.get();
			await frappe.call({
				method: "frappe_ticktix.plugins.limits.freeze.save_choice",
				args: { product: tab.product, keep },
				freeze: true,
			});
		}
		frappe.show_alert({ message: __("Saved"), indicator: "green" });
		this.load();
	}
};
