frappe.ui.form.on("Loading Slip", {
	refresh(frm) {
		const waiting = (frm.doc.rolls || []).some((row) => row.status === "Expected");
		const received = (frm.doc.rolls || []).some((row) => row.status === "Received");
		if (!frm.is_new() && !frm.doc.purchase_receipt && received && !waiting) {
			frm.add_custom_button(__("Make Receipt"), () =>
				frappe.call({
					method: "ob_packstation.roll_receipt.make_receipt",
					args: { loading_slip: frm.doc.name },
					freeze: true,
					callback: () => frm.reload_doc(),
				})
			);
		}
		if (!frm.is_new()) return;
		frm.add_custom_button(__("Import PDF"), () => {
			if (!frm.doc.supplier) {
				frappe.msgprint(__("Choose the supplier first"));
				return;
			}
			new frappe.ui.FileUploader({
				restrictions: { allowed_file_types: [".pdf"] },
				on_success(file) {
					frappe.call({
						method: "ob_packstation.loading_slip.create_from_pdf",
						args: {
							file_url: file.file_url,
							supplier: frm.doc.supplier,
							purchase_order: frm.doc.purchase_order,
							rate_per_kg: frm.doc.rate_per_kg,
						},
						freeze: true,
						callback: ({ message }) => frappe.set_route("Form", "Loading Slip", message),
					});
				},
			});
		});
	},
});
