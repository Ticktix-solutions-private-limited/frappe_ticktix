function setupForm({ doc, call, $dialog }) {
	const base = "frappe_ticktix.plugins.work_site.on_duty";
	function tag(rows, tagged) {
		const actions = rows.map((r) => ({
			label: r.employee_name || r.employee,
			onClick: (close) =>
				call(`${base}.tag_employee`, { ticket: doc.name, employee: r.employee }).then(() => close && close()),
		}));
		if (tagged) {
			actions.push({
				label: __("Clear tag"),
				onClick: (close) => call(`${base}.tag_employee`, { ticket: doc.name, employee: null }).then(() => close && close()),
			});
		}
		$dialog({ title: __("Tag as complaint about…"), actions });
	}
	return {
		actions: [
			{
				label: __("On duty at this site"),
				icon: "users",
				onClick: () =>
					call(`${base}.get_on_duty`, { ticket: doc.name }).then((r) => {
						const data = r.message || r || {};
						$dialog({
							title: __("On duty at this site"),
							html: data.html,
							actions: [
								{ label: __("Tag as complaint about…"), onClick: () => tag(data.rows || [], data.tagged) },
							],
						});
					}),
			},
		],
	};
}
