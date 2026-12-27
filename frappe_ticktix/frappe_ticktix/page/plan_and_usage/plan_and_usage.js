// Plan and Usage: what this client has, how much of it they have used, and what each
// figure means (BR-9).
//
// The point of this page is that an invoice is never a surprise. Every number here is the
// number the invoice is built from, and every meter shows its written definition — the same
// wording that appears on the invoice and in the contract (BR-3, BRL-12).
//
// Deliberately no prices. A site receives only what it enforces, never prices (§16), so
// "what will this cost" is answered by the invoice and the pricing page, not here.
//
// Shown to the client's administrators. Ordinary users see nothing about billing; they only
// ever meet the "not on your plan" message (BR-9.4).

frappe.provide("frappe.ticktix");

frappe.pages["plan-and-usage"].on_page_load = function (wrapper) {
	frappe.ticktix.plan_and_usage = new frappe.ticktix.PlanAndUsage(wrapper);
};

frappe.ticktix.PlanAndUsage = class PlanAndUsage {
	constructor(wrapper) {
		this.wrapper = wrapper;
		this.page = frappe.ui.make_app_page({
			parent: wrapper,
			title: __("Plan and Usage"),
			single_column: true,
		});

		this.body = $('<div class="ticktix-plan-usage">').appendTo(this.page.main);

		this.page.set_primary_action(__("Refresh"), () => this.load(), "refresh");
		this.load();
	}

	load() {
		this.body.html(`<div class="text-muted">${__("Loading your plan…")}</div>`);

		frappe
			.call("frappe_ticktix.frappe_ticktix.page.plan_and_usage.plan_and_usage.get_page_data")
			.then((r) => {
				this.data = r.message || {};
				this.render();
			})
			.catch(() => {
				this.body.html(
					`<div class="text-muted">${__(
						"Your plan could not be loaded just now. Please try again shortly."
					)}</div>`
				);
			});
	}

	render() {
		const d = this.data;
		this.body.empty();

		if (!d.provisioned) {
			// Banner B8: the site has never been given a plan.
			this.section(
				__("This site is being set up"),
				`<p class="text-muted">${__(
					"It will be ready shortly. If you have a question, please email {0}.",
					[d.contacts?.support_email || ""]
				)}</p>`
			);
			return;
		}

		this.render_banners();
		this.render_state();
		this.render_products();
		this.render_limits();
		this.render_features();
		this.render_paused();
		this.render_access_requests();
		this.render_support_access();
		this.render_history();
	}

	// ------------------------------------------------------------------ WP6 sections

	render_paused() {
		const rows = this.data.paused || [];
		if (!rows.length) return;
		const esc = frappe.utils.escape_html;
		this.section(
			__("Paused while the account is read-only"),
			this.definition_list(rows.map((r) => [esc(__(r.ref_doctype)), esc(r.ref_name)]))
		);
	}

	render_access_requests() {
		const req = this.data.access_requests;
		if (!req) return;
		const esc = frappe.utils.escape_html;
		const method = "frappe_ticktix.plugins.lifecycle.approval.answer";
		const body = this.section(__("Access requests"), "");
		(req.waiting || []).forEach((r) => {
			const row = $(`<div class="mb-2">${esc(r.staff_name)}: ${esc(r.reason || "")} </div>`);
			[[__("Approve"), 1], [__("Refuse"), 0]].forEach(([label, approve]) => {
				$(`<button class="btn btn-xs btn-default ml-2">${label}</button>`)
					.on("click", () =>
						frappe.call({ method, args: { request: r.name, approve } }).then(() => this.load())
					)
					.appendTo(row);
			});
			body.append(row);
		});
		const answered = (req.answered || []).map((r) => [
			esc(this.format_datetime(r.requested_at)),
			`${esc(r.staff_name)} · ${esc(__(r.status))}`,
		]);
		if (answered.length) body.append(this.definition_list(answered));
	}

	render_support_access() {
		const rows = this.data.support_access || [];
		const esc = frappe.utils.escape_html;
		this.section(
			__("Ticktix support access"),
			rows.length
				? this.definition_list(
						rows.map((r) => [
							esc(this.format_datetime(r.at)),
							`${esc(r.staff_name)} · ${esc(r.level || "")} · ${esc(r.action)}${
								r.ref_name ? ` · ${esc(r.ref_doctype)} ${esc(r.ref_name)}` : ""
							}`,
						])
				  )
				: `<div class="text-muted">—</div>`
		);
	}

	// ------------------------------------------------------------------ banners

	render_banners() {
		if (!(this.data.banners || []).length) return;

		const html = this.data.banners
			.map((b) => {
				const action = b.action_label
					? ` <a href="${frappe.utils.escape_html(b.action_route || "#")}">${
							frappe.utils.escape_html(b.action_label)
					  }</a>`
					: "";
				return `<div class="alert alert-warning" role="status">${frappe.utils.escape_html(
					b.message
				)}${action}</div>`;
			})
			.join("");

		$(html).appendTo(this.body);
	}

	// ------------------------------------------------------------------ state

	render_state() {
		const s = this.data.subscription || {};

		// The words a client reads, not the internal state name.
		const wording = {
			active: __("Active"),
			grace: __("Payment due"),
			read_only: __("Read-only"),
			suspended: __("Paused"),
			closed: __("Closed"),
		};

		const rows = [[__("Status"), wording[s.state] || s.state]];

		if (s.billing) {
			rows.push([
				__("Billing"),
				s.billing === "annual" ? __("Annual") : __("Monthly"),
			]);
		}
		if (s.due_date) rows.push([__("Invoice due"), this.format_date(s.due_date)]);
		if (s.grace_end) {
			rows.push([__("Full access until"), this.format_date(s.grace_end)]);
		}
		if (this.data.payroll_finish_until) {
			rows.push([
				__("Payroll may be completed until"),
				this.format_date(this.data.payroll_finish_until),
			]);
		}
		// One trial per product (D32).
		for (const trial of this.data.trials || []) {
			if (trial.status !== "active") continue;
			rows.push([
				__("Trial of {0} ends", [trial.plan_label || trial.plan]),
				this.format_date(trial.ends_on),
			]);
		}
		if (this.data.hosting === "dedicated") {
			rows.push([__("Hosting"), __("Dedicated")]);
		}

		// A stale plan is something we owe the client an explanation for (BR-15.3).
		if (this.data.plan_is_stale) {
			rows.push([
				__("Plan last confirmed"),
				`${this.format_datetime(this.data.plan_fetched_at)} — ${__(
					"we are looking into this. Your account is working normally."
				)}`,
			]);
		}

		this.section(__("Your account"), this.definition_list(rows));
	}

	// ------------------------------------------------------------------ products

	render_products() {
		if (!(this.data.products || []).length) return;

		const cards = this.data.products
			.map((p) => {
				const bar = this.usage_bar(p.at_percent);
				const allowance = this.allowance_wording(p);

				return `
				<div class="ticktix-meter">
					<div class="ticktix-meter-head">
						<strong>${frappe.utils.escape_html(p.product_label)}</strong>
						<span class="indicator-pill blue">${frappe.utils.escape_html(
							p.plan || ""
						)}</span>
					</div>
					<div class="ticktix-meter-figure">
						<span class="ticktix-meter-used">${this.format_number(p.used)}</span>
						<span class="text-muted">${frappe.utils.escape_html(
							p.meter_label || ""
						)}</span>
					</div>
					${bar}
					<div class="text-muted ticktix-allowance">${allowance}</div>
					<details class="ticktix-definition">
						<summary>${__("How this is counted")}</summary>
						<p>${frappe.utils.escape_html(p.meter_definition || "")}</p>
					</details>
				</div>`;
			})
			.join("");

		this.section(
			__("What you are using"),
			`<div class="ticktix-meters">${cards}</div>`,
			__(
				"These are the figures your invoice is built from. If anything here looks wrong, please tell us and we will look into it."
			)
		);
	}

	allowance_wording(p) {
		if (p.hard_cap) {
			// A hard cap is the only one that refuses anything (BR-4.1).
			return p.is_free
				? __("Your plan includes up to {0}. To add more, move to a paid plan.", [
						this.format_number(p.hard_cap),
				  ])
				: __("Your plan includes up to {0}. To add more, please contact us.", [
						this.format_number(p.hard_cap),
				  ]);
		}
		if (p.band_max) {
			return __("Your band covers {0} to {1}. Nothing stops working if you grow.", [
				this.format_number(p.band_min || 0),
				this.format_number(p.band_max),
			]);
		}
		if (p.included || p.free_units) {
			const included = p.included || p.free_units;
			const over = Math.max((p.used || 0) - included, 0);
			if (over === 1) {
				return __("{0} are included in your plan. The 1 above that is charged from your next invoice.", [
					this.format_number(included),
				]);
			}
			if (over > 0) {
				return __(
					"{0} are included in your plan. The {1} above that are charged from your next invoice.",
					[this.format_number(included), this.format_number(over)]
				);
			}
			return __("{0} are included in your plan.", [this.format_number(included)]);
		}
		return __("No limit on your plan.");
	}

	// ------------------------------------------------------------------ limits

	render_limits() {
		const limits = (this.data.limits || []).filter((l) => l.behaviour !== "unlimited");
		if (!limits.length) return;

		const rows = limits.map((l) => {
			const used =
				l.unit === "GB" ? `${this.format_number(l.used)} GB` : this.format_number(l.used);
			const of =
				l.unit === "GB" ? `${this.format_number(l.value)} GB` : this.format_number(l.value);

			return [
				frappe.utils.escape_html(l.label),
				`${used} ${__("of")} ${of}` +
					(l.at_percent >= 80
						? ` <span class="indicator-pill orange">${Math.round(
								l.at_percent
						  )}%</span>`
						: ""),
			];
		});

		this.section(__("Allowances"), this.definition_list(rows));
	}

	// ------------------------------------------------------------------ features

	render_features() {
		if (!(this.data.features || []).length) return;

		// Grouped by product, because "what do I have" is a per-product question.
		const by_product = {};
		this.data.features.forEach((f) => {
			const group = f.product_label || f.product;
			(by_product[group] = by_product[group] || []).push(f.label);
		});

		const html = Object.keys(by_product)
			.sort()
			.map((product) => {
				const items = by_product[product]
					.sort()
					.map((label) => `<li>${frappe.utils.escape_html(label)}</li>`)
					.join("");
				return `<div class="ticktix-feature-group">
					<h6>${frappe.utils.escape_html(product)}</h6>
					<ul>${items}</ul>
				</div>`;
			})
			.join("");

		this.section(
			__("What is included"),
			`<div class="ticktix-features">${html}</div>`,
			__("Anything not listed here is not part of your current plan.")
		);
	}

	// ------------------------------------------------------------------ history

	render_history() {
		const container = this.section(
			__("The last twelve months"),
			`<div class="text-muted">${__("Loading…")}</div>`,
			__("The monthly figures your past invoices were built from.")
		);

		frappe
			.call("frappe_ticktix.frappe_ticktix.page.plan_and_usage.plan_and_usage.get_usage_history")
			.then((r) => {
				const d = r.message || {};
				const esc = frappe.utils.escape_html;
				if (d.unavailable) {
					container.html(`<div class="text-muted">${esc(d.message || "")}</div>`);
					return;
				}
				const lines = d.months || [];
				if (!lines.length) {
					container.html(`<div class="text-muted">—</div>`);
					return;
				}
				// Exactly what our ERP invoiced; the site never recalculates (BR-9.2)
				const rows = lines
					.map(
						(x) => `<tr>
							<td>${esc(this.format_month(x.month))}</td>
							<td>${esc(x.product)}${x.company ? ` (${esc(x.company)})` : ""}</td>
							<td>${this.format_number(x.value)}</td>
							<td>${this.format_number(x.included)}</td>
							<td>${this.format_number(x.billable_units)}</td>
						</tr>`
					)
					.join("");
				container.html(
					`<table class="table table-sm"><thead><tr><th>${__("Month")}</th><th>${__("Product")}</th>
					<th>${__("Count")}</th><th>${__("Included")}</th><th>${__("Billed")}</th></tr></thead>
					<tbody>${rows}</tbody></table>`
				);
			})
			.catch(() => container.html(""));
	}

	// ------------------------------------------------------------------ helpers

	section(title, html, hint) {
		const wrapper = $(`
			<div class="ticktix-section">
				<h5>${frappe.utils.escape_html(title)}</h5>
				${hint ? `<p class="text-muted ticktix-hint">${frappe.utils.escape_html(hint)}</p>` : ""}
				<div class="ticktix-section-body"></div>
			</div>
		`).appendTo(this.body);

		const body = wrapper.find(".ticktix-section-body");
		body.html(html);
		return body;
	}

	definition_list(rows) {
		return `<table class="table table-sm"><tbody>${rows
			.map(
				([label, value]) =>
					`<tr><td class="text-muted" style="width: 40%">${label}</td><td>${value}</td></tr>`
			)
			.join("")}</tbody></table>`;
	}

	usage_bar(percent) {
		if (percent === null || percent === undefined) return "";

		const width = Math.min(percent, 100);
		// Orange from 80%, which is where we warn, and red at the limit itself (B1).
		const colour = percent >= 100 ? "red" : percent >= 80 ? "orange" : "blue";

		return `<div class="ticktix-bar"><div class="ticktix-bar-fill ${colour}" style="width: ${width}%"></div></div>`;
	}

	// Dates in words, whatever the site's own date setting: "7 December 2026" (Appendix B.1).
	// The settings format showed 2026-12-19 here (browser check, 14 Dec 2026).
	format_date(value) {
		if (!value) return "";
		return moment(String(value).slice(0, 10), "YYYY-MM-DD").format("D MMMM YYYY");
	}

	// A billing month, "November 2026". Left as sent if it is not a date.
	format_month(value) {
		const m = moment(String(value || "").slice(0, 7), "YYYY-MM", true);
		return m.isValid() ? m.format("MMMM YYYY") : value || "";
	}

	// A moment in time: the date in words, then the time in the user's own time zone.
	format_datetime(value) {
		if (!value) return "";
		const local = frappe.datetime.convert_to_user_tz
			? frappe.datetime.convert_to_user_tz(value)
			: value;
		return moment(local).format("D MMMM YYYY, HH:mm");
	}

	format_number(value) {
		if (value === null || value === undefined) return "—";
		// format_number, not frappe.format: frappe.format wraps a Float in a right-aligned
		// <div>, which put each figure on a line of its own inside a sentence ("…in your
		// plan. The / 1 / above that…", browser check, 14 Dec 2026).
		return format_number(value, null, Number.isInteger(value) ? 0 : 2);
	}
};
