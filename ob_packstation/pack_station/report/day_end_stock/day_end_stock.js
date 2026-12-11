// The company filter is an Autocomplete field filled by the server: Pack Station Users may run the
// report but cannot read Company, which a Link filter needs. The date defaults to today.
frappe.query_reports["Day-End Stock"] = {
	filters: [
		{
			fieldname: "date",
			label: __("Date"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{ fieldname: "company", label: __("Company"), fieldtype: "Autocomplete", options: [], reqd: 1 },
	],

	onload(report) {
		frappe.xcall("ob_packstation.day_end_stock.filter_options").then((options) => {
			report.get_filter("company").set_data(options.companies);
			if (!report.get_filter_value("company") && options.company) {
				report.set_filter_value("company", options.company);
			}
		});
	},
};
