// Line, shift and item filters are Autocomplete fields filled by the server: Pack Station Users may
// run the report but cannot read workstations, items or the settings, which a Link filter needs.
// A row whose input to output ratio is above its standard is shown in red.
frappe.query_reports["Material Balance"] = {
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
		{ fieldname: "line", label: __("Line"), fieldtype: "Autocomplete", options: [] },
		{ fieldname: "shift", label: __("Shift"), fieldtype: "Autocomplete", options: [] },
		{ fieldname: "item", label: __("Item"), fieldtype: "Autocomplete", options: [] },
	],

	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (data && data.above_standard && ["ratio", "variance_kg", "variance_pct"].includes(column.fieldname)) {
			value = `<span style="color: var(--red-600); font-weight: 600">${value}</span>`;
		}
		return value;
	},

	onload(report) {
		frappe.xcall("ob_packstation.material_balance.filter_options").then((options) => {
			for (const [filter, key] of [
				["line", "lines"],
				["shift", "shifts"],
				["item", "items"],
			]) {
				report.get_filter(filter).set_data(options[key]);
			}
		});
	},
};
