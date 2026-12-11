// Station, item and operator filters are Autocomplete fields filled by the server: Pack Station
// Users may run the report but cannot read stations, items or operators, which a Link filter needs.
frappe.query_reports["Carton Register"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_days(frappe.datetime.get_today(), -6),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("To Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{ fieldname: "station", label: __("Station"), fieldtype: "Autocomplete", options: [] },
		{ fieldname: "item", label: __("Item"), fieldtype: "Autocomplete", options: [] },
		{ fieldname: "operator", label: __("Operator"), fieldtype: "Autocomplete", options: [] },
		{
			fieldname: "stock_status",
			label: __("Stock Status"),
			fieldtype: "Select",
			options: ["", "Not Applicable", "Pending", "Draft", "Posted", "Failed", "Held", "Cancelled"],
		},
		{
			fieldname: "label_status",
			label: __("Label Status"),
			fieldtype: "Select",
			options: ["", "Pending", "Printed", "Skipped"],
		},
		{ fieldname: "box_override", label: __("Overridden boxes only"), fieldtype: "Check" },
	],

	onload(report) {
		frappe
			.xcall("ob_packstation.reports.filter_options")
			.then((options) => {
				for (const [filter, key] of [
					["station", "stations"],
					["item", "items"],
					["operator", "operators"],
				]) {
					report.get_filter(filter).set_data(options[key]);
				}
			});
	},
};
