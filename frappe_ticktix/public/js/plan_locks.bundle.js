// A padlock on the things a client's plan does not reach (D19).
//
// The server has already decided. It leaves a higher-tier item of a product the client bought
// on the menu for administrators and marks it `ticktix_locked` — on sidebar items in the boot
// payload, and on a workspace page's tiles and card links in `get_desktop_page`. This file
// only draws the padlock.
//
// Why draw anything: an item that looks ordinary is an administrator clicking it and meeting
// a refusal, and walking people into that wall is the thing D19 was written to stop. The lock
// says "this exists, your plan does not include it" before the click, and the refusal page
// then says what to do about it (M2).
//
// It reads the flag the server set rather than working the decision out again. The first
// version matched `boot.ticktix_entitlements.locked_items` against each link's href, and that
// was wrong twice over: `generate_route` spells a Single as `navbar-settings/Navbar Settings`,
// a filtered list as `shift-request/view/list` and a query report as
// `query-report/Audit System Hooks`, so taking the last path segment missed most of them; and
// BR-16 asks for exactly the opposite shape, with the front end told what to show rather than
// deciding for itself. `locked_items` stays in the boot payload for front ends that have no
// render to hook, such as the mobile app, but nothing here consults it.
//
// Deliberately decoration only. Nothing here withholds anything — the request guard, the
// write guard and the query conditions do that on the server, and they do not consult this
// file. If it fails to run, the client sees an ordinary menu and every gate still holds.

frappe.provide("frappe.ticktix");

frappe.ticktix.plan_locks = {
	title() {
		return __("Not included in your plan. Open it to see what covers it.");
	},

	// Two ways of drawing it, because the two places behave differently.
	//
	// A sidebar row gets a real element, appended to the row and not into the link.
	// `.item-anchor` is a flex box carrying Frappe's `truncate()` mixin, so `overflow: hidden`
	// clips anything at the end of a full-width row — which is why the first version of this
	// drew nothing you could see. The row itself is never rewritten, so the element stays.
	mark_row($row) {
		if (!$row || !$row.length || $row.data("ticktixLocked")) return;

		$row.data("ticktixLocked", true);
		$row.addClass("ticktix-locked");
		$row.attr("title", this.title());
		$row.append('<span class="ticktix-lock" aria-hidden="true">🔒</span>');
	},

	// A workspace tile gets only the class, and the padlock comes from `::after` in our CSS.
	// That way round on purpose: `set_title()` assigns `innerHTML` on `.widget-title`, and a
	// chart re-titles itself on resize, so an appended element would be wiped — while a
	// pseudo-element survives, because it is not part of the content being replaced.
	mark($on) {
		if (!$on || !$on.length) return;

		$on.addClass("ticktix-locked");
		$on.attr("title", this.title());
	},

	// One wrapper per class, applied once. `refresh`/`make`/`set_body` are the render, so a
	// re-render re-marks on its own and there is no observer to keep in step.
	wrap(owner, method, decorate) {
		if (!owner || !owner.prototype || !owner.prototype[method]) return;
		if (owner.prototype["ticktix_marks_" + method]) return;

		const original = owner.prototype[method];
		owner.prototype[method] = function () {
			const out = original.apply(this, arguments);
			try {
				decorate(this);
			} catch (e) {
				// A padlock that fails to draw is still only a padlock.
				console.warn("Ticktix: could not mark a locked item", e);
			}
			return out;
		};
		owner.prototype["ticktix_marks_" + method] = true;
	},

	// The sidebar. `TypeSectionBreak` extends `TypeLink` and calls `super.make()`, so the one
	// wrapper covers both.
	sidebar() {
		const self = this;
		this.wrap((frappe.ui.sidebar_item || {}).TypeLink, "make", (item) => {
			if (item.item && item.item.ticktix_locked && item.wrapper) {
				self.mark_row(item.wrapper.find(".standard-sidebar-item").first());
			}
		});
	},

	// A workspace page's tiles. `widget_group.js` spreads the server's item straight into the
	// instance, so the flag arrives on the widget itself.
	tiles() {
		const self = this;
		const factory = (frappe.widget || {}).widget_factory;
		if (!factory) return;

		["shortcut", "chart", "number_card", "quick_list"].forEach((kind) => {
			self.wrap(factory[kind], "refresh", (widget) => {
				if (widget.ticktix_locked && widget.widget) {
					self.mark(widget.widget.find(".widget-title").first());
				}
			});
		});

		// Link cards: the flag is on each link, not on the card, and `set_body` builds
		// `link_list` by mapping over `links`, so the two line up by index.
		self.wrap(factory.links, "set_body", (widget) => {
			(widget.links || []).forEach((link, index) => {
				const $link = (widget.link_list || [])[index];
				if (link && link.ticktix_locked && $link) {
					self.mark($link.find(".link-content").first());
				}
			});
		});
	},

	// A safety net for a sidebar that was drawn before the wrapper was in place — a class
	// bundled lazily, or this file loading late. Reads the same server flag off
	// `boot.module_sidebars` and matches on the label, which `sidebar_item.html` writes into
	// `item-name` verbatim. Still the server's decision; no route is parsed.
	sweep() {
		const sidebars = frappe.boot.module_sidebars || {};
		const locked = new Set();

		Object.keys(sidebars).forEach((name) => {
			(sidebars[name].items || []).forEach((item) => {
				if (item.ticktix_locked && item.label) locked.add(item.label);
			});
		});
		if (!locked.size) return;

		locked.forEach((label) => {
			document
				.querySelectorAll(".sidebar-item-container[item-name]")
				.forEach((container) => {
					if (container.getAttribute("item-name") !== label) return;
					this.mark_row($(container).find(".standard-sidebar-item").first());
				});
		});
	},

	start() {
		try {
			this.sidebar();
			this.tiles();
		} catch (e) {
			// Decoration must never be the reason a desk fails to load.
			console.warn("Ticktix: could not set up plan locks", e);
		}
	},
};

// At load, so the wrappers are in place before the first sidebar is drawn.
frappe.ticktix.plan_locks.start();

// And again once the desk is up: `start()` is idempotent, and this second pass catches a
// class that had not been bundled yet at load. The sweep then covers anything already drawn.
$(document).on("app_ready", () => {
	frappe.ticktix.plan_locks.start();
	frappe.ticktix.plan_locks.sweep();
});
