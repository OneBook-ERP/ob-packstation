// "Enable stock tracking" for the station's default item (form button) and for each listed item
// (the button in its row), for Pack Station Managers and System Managers only, as on the server.
// The server decides what may change and refuses items with history.
const TRACKING_ROLES = ["Pack Station Manager", "System Manager"];

frappe.ui.form.on("Pack Station", {
	refresh(frm) {
		// Decided on the server (saved settings): Shift Close mode and no line to count the cartons under.
		const hint = (frm.doc.__onload || {}).shift_close_hint;
		if (hint && !frm.is_new()) frm.set_intro(frappe.utils.escape_html(hint), "orange");
		const floor_hint = (frm.doc.__onload || {}).floor_plan_hint;
		if (floor_hint && !frm.is_new()) frm.dashboard.add_comment(frappe.utils.escape_html(floor_hint), "orange", true);
		const allowed = frappe.user.has_role(TRACKING_ROLES);
		frm.fields_dict.items.grid.update_docfield_property("enable_stock_tracking", "hidden", allowed ? 0 : 1);
		if (!allowed || frm.is_new() || !frm.doc.item) return;
		frm.add_custom_button(
			__("Enable stock tracking"),
			() => {
				if (frm.is_dirty()) {
					frappe.msgprint(__("Save the station first: stock tracking follows its saved settings."));
					return;
				}
				enable_stock_tracking(frm, frm.doc.item);
			},
			__("Stock")
		);
	},
});

frappe.ui.form.on("Pack Station Item", {
	enable_stock_tracking(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (!row.item) return;
		if (frm.is_dirty()) {
			frappe.msgprint(__("Save the station first: stock tracking follows its saved settings."));
			return;
		}
		enable_stock_tracking(frm, row.item);
	},
});

function enable_stock_tracking(frm, item) {
	frappe.confirm(
		__(
			"Make {0} a stock item? When it posts by Carton and serial numbers are active, each carton code becomes its Serial No. ERPNext does not let this be undone once stock has been posted.",
			[frappe.utils.escape_html(item).bold()]
		),
		() =>
			frappe.call({
				method: "ob_packstation.stock_posting.enable_stock_tracking",
				type: "POST",
				args: { item },
				freeze: true,
				callback: (r) => {
					if (!r.message) return;
					frappe.msgprint({
						title: __("Stock tracking"),
						message: frappe.utils.escape_html(r.message.message),
						indicator: r.message.changed.length ? "green" : "blue",
					});
				},
			})
	);
}
