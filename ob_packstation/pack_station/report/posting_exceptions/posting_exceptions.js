// Failed and Held cartons. Managers get Repost and Cancel posting buttons per row, and a
// "Repost all" page button for the filtered Held or Failed cartons (the server checks the role
// too). The report page is reused between visits and onload runs on each one, so
// the click handlers are namespaced and rebound, never stacked. Everything is inside one function
// so loading the script again declares nothing twice.
(() => {
	const MANAGER_ROLES = ["Pack Station Manager", "System Manager"];
	const INDICATOR = { Posted: "green", Draft: "orange", Pending: "blue", Held: "orange", Failed: "red" };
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

	function repost_all(report) {
		const filters = report.get_filter_values() || {};
		const status = filters.stock_status;
		if (status !== "Held" && status !== "Failed") {
			frappe.msgprint(__("Choose Stock Status Held or Failed first: Repost all takes one status at a time."));
			return;
		}
		const shown = (report.data || []).filter((row) => row.stock_status === status).length;
		const scope = [
			filters.station ? __("station {0}", [escape(filters.station)]) : null,
			filters.item ? __("item {0}", [escape(filters.item)]) : null,
			filters.from_date || filters.to_date
				? __("closed {0} to {1}", [escape(filters.from_date || "..."), escape(filters.to_date || "...")])
				: null,
		].filter(Boolean);
		frappe.confirm(
			__("Repost all {0} cartons matching these filters ({1} shown{2}), at most {3} per run?", [
				escape(__(status)),
				shown,
				scope.length ? "; " + scope.join(", ") : "",
				200,
			]),
			() =>
				frappe
					.call({
						method: "ob_packstation.stock_posting.repost_all",
						type: "POST",
						args: {
							stock_status: status,
							station: filters.station || null,
							item: filters.item || null,
							from_date: filters.from_date || null,
							to_date: filters.to_date || null,
						},
						freeze: true,
					})
					.then((r) => {
						const result = r.message || {};
						let message = __("{0} cartons queued for posting again.", [cint(result.count)]);
						if (result.more) message += " " + __("More cartons match: run it again for the next batch.");
						frappe.msgprint({ title: __("Repost all"), message, indicator: "blue" });
					})
					.finally(() => report.refresh())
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
			if (frappe.user.has_role(MANAGER_ROLES)) {
				// load_report clears the inner toolbar before each onload, so this adds it once.
				report.page.add_inner_button(__("Repost all"), () => repost_all(report));
			}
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
