// The one-time switch serial numbers need: Stock Settings "Activate Serial / Batch No for Item".
frappe.ui.form.on("Pack Station Settings", {
	refresh(frm) {
		frm.add_custom_button(
			__("Activate serial numbers"),
			() =>
				frappe.confirm(
					__(
						"Switch on 'Activate Serial / Batch No for Item' in Stock Settings? Carton serial numbers need it. ERPNext does not let it be switched off again once items have serial numbers."
					),
					() =>
						frappe.call({
							method: "ob_packstation.stock_posting.activate_serial_batch_setting",
							type: "POST",
							args: { confirm: 1 },
							freeze: true,
							callback: (r) => {
								if (!r.message) return;
								frappe.show_alert({
									message: r.message.message,
									indicator: r.message.changed ? "green" : "blue",
								});
								frm.reload_doc();
							},
						})
				),
			__("Stock")
		);
	},
});
