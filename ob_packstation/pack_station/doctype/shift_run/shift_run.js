// Shift Run form: everything is computed by the server; the supervisor enters the input kg.
frappe.ui.form.on("Shift Run", {
	refresh(frm) {
		frm.set_intro(
			frm.doc.status === "Open"
				? __("Cartons from this line's stations are added here as they arrive.")
				: "",
			"blue"
		);
	},
});
