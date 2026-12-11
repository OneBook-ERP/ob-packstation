// Station, line and item filters are Autocomplete fields filled by the server: Pack Station
// Users may run the report but cannot read stations, workstations or items, which a Link filter needs.
// A rate below 70% of its target is shown in red.
frappe.query_reports["Productivity by Operator"] = {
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
		{ fieldname: "line", label: __("Line"), fieldtype: "Autocomplete", options: [] },
		{ fieldname: "item", label: __("Item"), fieldtype: "Autocomplete", options: [] },
		{ fieldname: "operator", label: __("Operator"), fieldtype: "Autocomplete", options: [] },
	],

	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (
			data &&
			column.fieldname === "percent_of_target" &&
			data.percent_of_target !== null &&
			data.percent_of_target < 70
		) {
			value = `<span style="color: var(--red-600); font-weight: 600">${value}</span>`;
		}
		return value;
	},

	onload(report) {
		frappe.xcall("ob_packstation.productivity.filter_options").then((options) => {
			report.get_filter("station").set_data(options.stations);
			report.get_filter("line").set_data(options.lines);
			report.get_filter("item").set_data(options.items);
		});
		frappe.xcall("ob_packstation.productivity.operator_filter_options").then((operators) => {
			report.get_filter("operator").set_data(operators);
		});
	},
};
