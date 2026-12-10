// Carton list: the indicator is the stock status (Voided cartons show Voided), the label status
// column gets its own colour, and managers get "Post existing cartons" in the menu.
frappe.listview_settings["Carton"] = {
	add_fields: ["status", "stock_status", "label_status", "late_for_shift"],
	has_indicator_for_draft: true,

	get_indicator(doc) {
		if (doc.status === "Voided") return [__("Voided"), "gray", "status,=,Voided"];
		const colours = {
			"Not Applicable": "gray",
			Pending: "blue",
			Draft: "orange",
			Posted: "green",
			Failed: "red",
			Held: "orange",
			Cancelled: "gray",
			"Awaiting Shift Close": "blue",
		};
		const status = doc.stock_status || "Not Applicable";
		return [__(status), colours[status] || "gray", `stock_status,=,${status}`];
	},

	formatters: {
		label_status(value) {
			if (!value) return "";
			const colour = { Printed: "green", Skipped: "orange", Pending: "gray" }[value] || "gray";
			return `<span class="indicator-pill ${colour}">${frappe.utils.escape_html(__(value))}</span>`;
		},
	},

	onload(listview) {
		if (!frappe.user.has_role(["Pack Station Manager", "System Manager"])) return;
		// The action lives on Pack Station Settings (with the posting switch it depends on).
		listview.page.add_menu_item(__("Post existing cartons"), () => {
			frappe.flags.ob_packstation_post_existing = true;
			frappe.set_route("Form", "Pack Station Settings");
		});
		listview.page.add_menu_item(__("Release held shift cartons"), () => release_held_shift_cartons(listview));
	},
};

// Cartons of Shift Close stations that could not be given a run (no line, no shift) are Held; once
// that is fixed this puts them in their run. The server decides which are released.
function release_held_shift_cartons(listview) {
	frappe.confirm(
		__("Assign the Held cartons of Shift Close stations to their shift runs now? Cartons whose station still has no line stay Held."),
		() =>
			frappe.call({
				method: "ob_packstation.shift_run.release_shift_held_cartons",
				type: "POST",
				freeze: true,
				callback: (r) => {
					const result = r.message || {};
					const released = cint(result.released);
					const skipped = cint(result.skipped);
					const still = cint(result.still_held);
					frappe.msgprint({
						title: __("Release held shift cartons"),
						indicator: released && !skipped && !still ? "green" : "orange",
						message: [
							__("{0} cartons assigned to their shift runs.", [released]),
							skipped ? __("{0} skipped: their station has no line (set its Workstation).", [skipped]) : "",
							still ? __("{0} still held: see each carton's error.", [still]) : "",
						]
							.filter(Boolean)
							.join("<br>"),
					});
					listview.refresh();
				},
			})
	);
}
