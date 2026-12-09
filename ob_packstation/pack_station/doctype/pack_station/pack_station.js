// "Enable stock tracking" for the station's default item (form button) and for each listed item
// (the button in its row). The server decides what may change and refuses items with history.
frappe.ui.form.on("Pack Station", {
	refresh(frm) {
		if (frm.is_new() || !frm.doc.item) return;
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
