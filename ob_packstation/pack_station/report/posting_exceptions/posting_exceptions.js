// Failed and Held cartons. Managers get Repost and Cancel posting buttons per row (the server
// checks the role too). The report page is reused between visits and onload runs on each one, so
// the click handlers are namespaced and rebound, never stacked. Everything is inside one function
// so loading the script again declares nothing twice.
(() => {
	const MANAGER_ROLES = ["Pack Station Manager", "System Manager"];
	const INDICATOR = { Posted: "green", Draft: "blue", Pending: "blue", Held: "orange", Failed: "red" };
	const escape = (value) => frappe.utils.escape_html(value || "");

	function buttons(carton) {
		const code = escape(carton);
		return (
			`<button class="btn btn-xs btn-default ob-repost" data-carton="${code}">${__("Repost")}</button> ` +
			`<button class="btn btn-xs btn-default ob-cancel-posting" data-carton="${code}">${__(
				"Cancel posting"
			)}</button>`
		);
	}

	function show_result(carton, status) {
		const indicator = INDICATOR[status] || "orange";
		if (status === "Failed" || status === "Held") {
			// The new reason is on the carton; show it, escaped, with a warning colour.
			frappe.db.get_value("Carton", carton, "stock_error").then((r) => {
				const error = escape(r.message && r.message.stock_error);
				frappe.show_alert(
					{
						message: __("Carton {0} is {1} again: {2}", [escape(carton), __(status), error]),
						indicator,
					},
					10
				);
			});
			return;
		}
		frappe.show_alert({
			message: __("Carton {0}: {1}", [escape(carton), __(status || "Pending")]),
			indicator,
		});
	}

	function repost(report, carton) {
		frappe.confirm(__("Post carton {0} again now?", [escape(carton)]), () => {
			frappe
				.call({
					method: "ob_packstation.stock_posting.repost_carton",
					args: { code: carton },
					freeze: true,
				})
				.then((r) => show_result(carton, r.message))
				.finally(() => report.refresh());
		});
	}

	function cancel_posting(report, carton) {
		frappe.prompt(
			{ fieldname: "reason", label: __("Reason"), fieldtype: "Small Text", reqd: 1 },
			({ reason }) => {
				frappe
					.call({
						method: "ob_packstation.stock_posting.cancel_posting",
						args: { carton, reason },
						freeze: true,
					})
					.then(() =>
						frappe.show_alert({
							message: __("Posting of carton {0} cancelled", [escape(carton)]),
							indicator: "orange",
						})
					)
					.finally(() => report.refresh());
			},
			__("Cancel posting of carton {0}", [escape(carton)]),
			__("Cancel posting")
		);
	}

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
				// data.carton is the raw code (a Link cell); the escaped text cells are not reused here.
				if (!data || !data.carton || !frappe.user.has_role(MANAGER_ROLES)) return "";
				return buttons(data.carton);
			}
			return default_formatter(value, row, column, data);
		},

		onload(report) {
			frappe.xcall("ob_packstation.reports.filter_options").then((options) => {
				report.get_filter("station").set_data(options.stations);
				report.get_filter("item").set_data(options.items);
			});
			report.page.wrapper
				.off("click.ob_repost")
				.on("click.ob_repost", ".ob-repost", (event) =>
					repost(report, $(event.currentTarget).attr("data-carton"))
				)
				.off("click.ob_cancel_posting")
				.on("click.ob_cancel_posting", ".ob-cancel-posting", (event) =>
					cancel_posting(report, $(event.currentTarget).attr("data-carton"))
				);
		},
	};
})();
