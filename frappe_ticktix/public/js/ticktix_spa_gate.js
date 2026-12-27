// Hides the HR app's tabs and links for features the client's plan does not include
// (WP2 §8.3). The list comes from the server (window.ticktix_spa.hidden). Cosmetic only:
// the server refuses every one of these routes' methods and doctypes whatever this does.
(function () {
	const config = window.ticktix_spa || {};
	const hidden = config.hidden || [];
	if (!hidden.length) return;

	const isHidden = (href) =>
		hidden.some((route) => (href || "").split(/[/?#]/).includes(route));

	function sweep() {
		document.querySelectorAll("a[href]").forEach((link) => {
			if (isHidden(link.getAttribute("href"))) {
				const item = link.closest("li, ion-tab-button, .tab, button") || link;
				item.style.display = "none";
			}
		});
		if (isHidden(window.location.pathname)) {
			window.location.replace("/hrms/home");
		}
	}

	new MutationObserver(sweep).observe(document.documentElement, {
		childList: true,
		subtree: true,
	});
	window.addEventListener("popstate", sweep);
	document.addEventListener("DOMContentLoaded", sweep);
})();
