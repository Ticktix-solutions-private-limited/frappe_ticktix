// Banners in the Helpdesk, CRM and HR apps (WP6 §6.5). Plain JS: these apps do not load the
// desk. Added to their pages by frappe_ticktix.plugins.lifecycle.spa_inject.
(function () {
	const URL = "/api/method/frappe_ticktix.plugins.lifecycle.banners.get_banners";
	const COLOURS = { info: "#e8f1fd", warning: "#fff5e0", danger: "#fde8e8" };

	function csrf() {
		if (window.csrf_token && window.csrf_token !== "{{ csrf_token }}") return window.csrf_token;
		if (window.frappe && window.frappe.boot && window.frappe.boot.csrf_token) return window.frappe.boot.csrf_token;
		const m = document.cookie.match(/(?:^|; )X-Frappe-CSRF-Token=([^;]*)/);
		return m ? decodeURIComponent(m[1]) : "";
	}

	function draw(banners) {
		let bar = document.getElementById("ticktix-spa-banners");
		if (!bar) {
			bar = document.createElement("div");
			bar.id = "ticktix-spa-banners";
			bar.style.cssText = "position:sticky;top:0;z-index:50;font-size:13px";
			document.body.prepend(bar);
		}
		bar.textContent = "";
		banners.slice(0, 2).forEach((b) => {
			const row = document.createElement("div");
			row.style.cssText = `padding:8px 16px;background:${COLOURS[b.level] || COLOURS.info}`;
			row.textContent = b.text; // text only: never HTML from the server
			bar.appendChild(row);
		});
	}

	function load() {
		fetch(URL, { method: "POST", headers: { "X-Frappe-CSRF-Token": csrf(), Accept: "application/json" } })
			.then((r) => (r.ok ? r.json() : { message: [] }))
			.then((r) => draw(r.message || []))
			.catch(() => {});
	}

	if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", load);
	else load();
	setInterval(load, 5 * 60 * 1000);
})();
