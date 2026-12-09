// Carton list: the indicator is the stock status (Voided cartons show Voided), the label status
// column gets its own colour, and managers get "Post existing cartons" in the menu.
frappe.listview_settings["Carton"] = {
	add_fields: ["status", "stock_status", "label_status"],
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
	},
};
