// The station filter is an Autocomplete field filled by the server: Pack Station Users may run the
// report but cannot read stations, which a Link filter needs. Online time is not downtime.
frappe.query_reports["Station Downtime"] = {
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
		{ fieldname: "kind", label: __("Kind"), fieldtype: "Select", options: ["", "Offline", "Scale", "Printer"] },
	],

	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (data && data.state === "Total") {
			value = `<b>${value}</b>`;
		}
		return value;
	},

	onload(report) {
		frappe.xcall("ob_packstation.downtime.filter_options").then((options) => {
			report.get_filter("station").set_data(options.stations);
		});
	},
};
