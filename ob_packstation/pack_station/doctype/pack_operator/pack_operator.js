// PINs and badge codes go straight to the server, which stores only salted hashes.
frappe.ui.form.on("Pack Operator", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Set PIN"), () => {
			frappe.prompt(
				[{ fieldname: "pin", fieldtype: "Password", label: __("New PIN (4 to 6 digits)"), reqd: 1 }],
				(values) => call(frm, "set_pin", { pin: values.pin }, __("PIN changed")),
				__("Set PIN"),
				__("Save")
			);
		});
		frm.add_custom_button(__("Set Badge"), () => {
			frappe.prompt(
				[{ fieldname: "badge_code", fieldtype: "Password", label: __("Badge code (scan it; empty removes the badge)") }],
				(values) => call(frm, "set_badge", { badge_code: values.badge_code || "" }, __("Badge changed")),
				__("Set Badge"),
				__("Save")
			);
		});
	},
});

function call(frm, method, args, done) {
	frappe.call({
		method: `ob_packstation.api.${method}`,
		args: { operator: frm.doc.name, ...args },
		callback: () => {
			frappe.show_alert({ message: done, indicator: "green" });
			frm.reload_doc();
		},
	});
}
