// Skipped labels: the station supervisor who skipped each one and the reason they gave.
frappe.query_reports["Label Exceptions"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From Date"),
			fieldtype: "Date",
			default: frappe.datetime.add_days(frappe.datetime.get_today(), -29),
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
		{ fieldname: "skipped_by", label: __("Skipped By"), fieldtype: "Autocomplete", options: [] },
	],

	onload(report) {
		frappe.xcall("ob_packstation.reports.filter_options").then((options) => {
			report.get_filter("station").set_data(options.stations);
			report.get_filter("skipped_by").set_data(options.operators);
		});
	},
};
