// Failed and Held cartons. Managers get a Repost button per row (the server checks the role too).
const OB_REPOST_ROLES = ["Pack Station Manager", "System Manager"];

frappe.query_reports["Posting Exceptions"] = {
	filters: [
		{
			fieldname: "stock_status",
			label: __("Stock Status"),
			fieldtype: "Select",
			options: ["", "Failed", "Held"],
		},
		{ fieldname: "from_date", label: __("From Date"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("To Date"), fieldtype: "Date" },
		{ fieldname: "station", label: __("Station"), fieldtype: "Autocomplete", options: [] },
		{ fieldname: "item", label: __("Item"), fieldtype: "Autocomplete", options: [] },
	],

	formatter(value, row, column, data, default_formatter) {
		if (column.fieldname === "repost") {
			if (!data || !data.repost || !frappe.user.has_role(OB_REPOST_ROLES)) return "";
			const carton = frappe.utils.escape_html(data.repost);
			return `<button class="btn btn-xs btn-default ob-repost" data-carton="${carton}">${__(
				"Repost"
			)}</button>`;
		}
		return default_formatter(value, row, column, data);
	},

	onload(report) {
		frappe.xcall("ob_packstation.reports.filter_options").then((options) => {
			report.get_filter("station").set_data(options.stations);
			report.get_filter("item").set_data(options.items);
		});
		report.page.wrapper.on("click", ".ob-repost", (event) => {
			const carton = $(event.currentTarget).attr("data-carton");
			frappe.confirm(__("Post carton {0} again now?", [carton]), () => {
				frappe
					.call({
						method: "ob_packstation.stock_posting.repost_carton",
						args: { code: carton },
						freeze: true,
						freeze_message: __("Posting {0}", [carton]),
					})
					.then((r) => {
						frappe.show_alert({
							message: __("Carton {0}: {1}", [carton, r.message || __("queued")]),
							indicator: "green",
						});
						report.refresh();
					});
			});
		});
	},
};
