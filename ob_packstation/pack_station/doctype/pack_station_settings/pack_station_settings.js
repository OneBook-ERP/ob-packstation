// Pack Station Settings form: a status line (posting on or off, mode, basis), "Post existing
// cartons" for managers, and the one-time switch serial numbers need: Stock Settings "Activate
// Serial / Batch No for Item", shown only to the roles the server allows (System Manager, Stock
// Manager) and only while it is off. Every value put into HTML is escaped.
(() => {
	const MANAGER_ROLES = ["Pack Station Manager", "System Manager"];
	const esc = (value) => frappe.utils.escape_html(value == null ? "" : String(value));

	function status_line(frm) {
		const doc = frm.doc;
		if (doc.enable_stock_posting) {
			frm.dashboard.set_headline_alert(
				__("Stock posting is on: {0}, {1} basis, entries {2}.", [
					esc(__(doc.default_mode || "Receive Finished Goods")),
					esc(__(doc.default_stock_basis || "Carton")),
					doc.auto_submit ? __("submitted") : __("left as drafts"),
				]),
				"green"
			);
		} else {
			frm.dashboard.set_headline_alert(
				__("Stock posting is off: received cartons are not posted to stock."),
				"gray"
			);
		}
	}

	function post_existing_cartons(frm) {
		const dialog = new frappe.ui.Dialog({
			title: __("Post existing cartons"),
			fields: [
				{
					fieldtype: "HTML",
					options: `<p class="text-muted">${esc(
						__(
							"Queues closed cartons that are not posted to stock yet (Not Applicable), oldest first, up to 500 at a time. Leave the dates empty for all of them."
						)
					)}</p>`,
				},
				{ fieldname: "from_date", fieldtype: "Date", label: __("From Date") },
				{ fieldname: "to_date", fieldtype: "Date", label: __("To Date") },
				{
					fieldname: "station",
					fieldtype: "Link",
					options: "Pack Station",
					label: __("Station"),
				},
			],
			primary_action_label: __("Queue"),
			primary_action(values) {
				frappe.confirm(__("Queue these cartons for stock posting now?"), () =>
					frappe.call({
						method: "ob_packstation.stock_posting.post_existing_cartons",
						type: "POST",
						args: values,
						freeze: true,
						callback: (r) => {
							const result = r.message || {};
							dialog.hide();
							let message = __("{0} cartons queued for stock posting.", [
								cint(result.queued),
							]);
							if (result.more) {
								message +=
									" " + __("More cartons match: run it again for the next batch.");
							}
							frappe.msgprint({
								title: __("Post existing cartons"),
								indicator: "green",
								message,
							});
						},
					})
				);
			},
		});
		dialog.show();
	}

	function activate_serial_numbers(frm) {
		const active = (frm.doc.__onload || {}).serial_batch_active;
		if (active || !frappe.user.has_role(["System Manager", "Stock Manager"])) return;
		frm.add_custom_button(
			__("Activate serial numbers"),
			() =>
				frappe.confirm(
					__(
						"Switch on 'Activate Serial / Batch No for Item' in Stock Settings for the whole site? Carton serial numbers need it. ERPNext does not let it be switched off again once items have serial numbers."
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
									message: esc(r.message.message),
									indicator: r.message.changed ? "green" : "blue",
								});
								frm.reload_doc();
							},
						})
				),
			__("Stock")
		);
	}

	frappe.ui.form.on("Pack Station Settings", {
		refresh(frm) {
			status_line(frm);
			// Decided on the server: Shift Close is in use but no shifts are set up.
			const hint = (frm.doc.__onload || {}).shift_close_hint;
			if (hint) frm.set_intro(esc(hint), "orange");
			activate_serial_numbers(frm);
			if (!frappe.user.has_role(MANAGER_ROLES)) return;
			// Only with posting on and saved: the server refuses it otherwise.
			if (frm.doc.enable_stock_posting && !frm.is_dirty()) {
				frm.add_custom_button(__("Post existing cartons"), () => post_existing_cartons(frm));
				if (frappe.flags.ob_packstation_post_existing) {
					frappe.flags.ob_packstation_post_existing = false;
					post_existing_cartons(frm);
				}
			} else if (frappe.flags.ob_packstation_post_existing) {
				frappe.flags.ob_packstation_post_existing = false;
				frappe.msgprint(
					__("Turn on stock posting and save these settings before posting existing cartons.")
				);
			}
		},
	});
})();
