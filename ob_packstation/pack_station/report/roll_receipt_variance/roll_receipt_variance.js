frappe.query_reports["Roll Receipt Variance"] = {
	filters: [
		{ fieldname: "from_date", label: __("From Date"), fieldtype: "Date", default: frappe.datetime.add_days(frappe.datetime.get_today(), -29) },
		{ fieldname: "to_date", label: __("To Date"), fieldtype: "Date", default: frappe.datetime.get_today() },
		{ fieldname: "supplier", label: __("Supplier"), fieldtype: "Autocomplete", options: [] },
		{ fieldname: "open_claims_only", label: __("Open claims only"), fieldtype: "Check" },
	],

	onload(report) {
		frappe
			.xcall("ob_packstation.pack_station.report.roll_receipt_variance.roll_receipt_variance.supplier_options")
			.then((options) => report.get_filter("supplier").set_data(options));

		if (!["Pack Station Manager", "System Manager"].some((role) => frappe.user.has_role(role))) return;
		report.page.add_inner_button(__("Mark claim reported"), () =>
			frappe.prompt(
				[
					{ fieldname: "batch_no", fieldtype: "Data", label: __("Batch No"), reqd: 1 },
					{ fieldname: "reported_on", fieldtype: "Date", label: __("Reported On"), default: frappe.datetime.get_today(), reqd: 1 },
				],
				(values) =>
					frappe.call({
						method: "ob_packstation.roll_inward.mark_claim_reported",
						args: values,
						freeze: true,
						callback: () => report.refresh(),
					}),
				__("Mark claim reported")
			)
		);
	},
};
