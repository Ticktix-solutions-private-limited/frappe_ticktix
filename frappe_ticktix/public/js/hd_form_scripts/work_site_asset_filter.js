function setupForm({ doc, call, applyFilters }) {
	return {
		onChange: {
			work_site: (value) => {
				if (!value) return;
				// applyFilters takes a list of names, and locks the field on anything else or an empty
				// list. It also clears an asset chosen before the site. Helpdesk does not shorten a list
				// that comes from a url_method, so the server still refuses an asset from another site.
				call("frappe_ticktix.plugins.work_site.ticket.assets_at_site", { work_site: value }).then((r) => {
					const names = r.message || r || [];
					applyFilters("asset", names.length ? names : [""]);
				});
			},
		},
	};
}
