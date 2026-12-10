// Carton form: stock posting status, the links it produced, and Repost for managers.
// Every value shown in HTML is escaped: carton text can come from a station.
(() => {
	const MANAGER_ROLES = ["Pack Station Manager", "System Manager"];
	const REPOSTABLE = ["Failed", "Held", "Cancelled"];
	const STOCK_COLOURS = {
		"Not Applicable": "gray",
		Pending: "blue",
		Draft: "orange",
		Posted: "green",
		Failed: "red",
		Held: "orange",
		Cancelled: "gray",
		"Awaiting Shift Close": "blue",
	};
	const esc = (value) => frappe.utils.escape_html(value == null ? "" : String(value));

	// One headline (the form shows one): posting on or off with mode and basis, then the links.
	function stock_headline(frm) {
		const onload = frm.doc.__onload || {};
		const posting = onload.posting;
		const lines = [];
		const shift = onload.shift;
		let colour_override = null;
		if (shift) {
			const run_link = `<a href="${esc(frappe.utils.get_form_link("Shift Run", shift.name))}">${esc(shift.name)}</a>`;
			const where = __("{0} shift of {1}, line {2}", [esc(shift.shift), esc(shift.shift_date), esc(shift.line)]);
			if (frm.doc.stock_status === "Awaiting Shift Close") {
				lines.push(
					__("Awaiting Shift Close: this carton is counted in Shift Run {0} ({1}, {2}). It is posted to stock when the supervisor closes that run.", [
						run_link,
						where,
						esc(__(shift.status)),
					])
				);
				colour_override = "blue";
			} else {
				lines.push(__("Counted in Shift Run {0} ({1}, {2}).", [run_link, where, esc(__(shift.status))]));
			}
			if (shift.late) {
				lines.push(
					__("Late for its shift: the run of the shift it was packed in had already been closed, so it joined Shift Run {0}.", [run_link])
				);
				colour_override = "orange";
			}
		}
		if (posting) {
			lines.push(
				posting.enabled
					? __("Stock posting is on: {0}, {1} basis.", [
							esc(__(posting.mode)),
							esc(__(posting.basis)),
					  ])
					: __("Stock posting is off in Pack Station Settings.")
			);
		}
		const links = [];
		const add = (doctype, name, label) => {
			if (!name || !frappe.model.can_read(doctype)) return;
			const url = frappe.utils.get_form_link(doctype, name);
			links.push(`${esc(label)}: <a href="${esc(url)}">${esc(name)}</a>`);
		};
		add("Stock Entry", frm.doc.stock_entry, __("Stock Entry"));
		add("Work Order", frm.doc.work_order, __("Work Order"));
		add("Serial No", onload.serial_no, __("Serial No"));
		add("Stock Entry", frm.doc.cancelled_stock_entry, __("Cancelled Stock Entry"));
		if (links.length) lines.push(links.join(" &middot; "));
		if (frm.doc.stock_error && ["Failed", "Held", "Cancelled"].includes(frm.doc.stock_status)) {
			lines.push(esc(frm.doc.stock_error));
		}
		if (!lines.length) return;
		let colour = posting && posting.enabled ? STOCK_COLOURS[frm.doc.stock_status] || "blue" : "gray";
		if (colour_override) colour = colour_override;
		frm.dashboard.set_headline_alert(lines.join("<br>"), colour);
	}

	function repost_button(frm) {
		const status = frm.doc.stock_status;
		if (!REPOSTABLE.includes(status) || frm.doc.stock_entry) return;
		if (!frappe.user.has_role(MANAGER_ROLES)) return;
		frm.add_custom_button(__("Repost"), () =>
			frappe.confirm(
				__("Post carton {0} to stock again now?", [esc(frm.doc.name)]),
				() =>
					frappe.call({
						method: "ob_packstation.stock_posting.repost_carton",
						type: "POST",
						args: { code: frm.doc.name },
						freeze: true,
						callback: (r) => {
							const result = r.message || "";
							frappe.show_alert({
								message: __("Carton {0} is now {1}", [esc(frm.doc.name), esc(__(result))]),
								indicator: STOCK_COLOURS[result] || "blue",
							});
							frm.reload_doc();
						},
					})
			)
		);
	}

	frappe.ui.form.on("Carton", {
		refresh(frm) {
			if (frm.is_new()) return;
			if (frm.doc.status === "Voided") {
				frm.page.set_indicator(__("Voided"), "gray");
			} else if (frm.doc.stock_status) {
				frm.page.set_indicator(
					__(frm.doc.stock_status),
					STOCK_COLOURS[frm.doc.stock_status] || "gray"
				);
			}
			stock_headline(frm);
			repost_button(frm);
		},
	});
})();
