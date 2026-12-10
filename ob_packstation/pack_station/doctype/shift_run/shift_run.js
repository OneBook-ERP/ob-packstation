// Shift Run form. The server computes every number and decides what may be pressed (the "desk"
// values in __onload); this file draws them: live totals, the input kg, the close dialog (what will
// be created, the split of the input over the items, what blocks it), Repost and the error banner.
// Every value put into HTML is escaped.
(() => {
	const esc = (value) => frappe.utils.escape_html(value == null ? "" : String(value));
	const kg = (value) => format_number(flt(value), null, 3) + " kg";
	const POLL_STATUSES = ["Closed", "Posting"];
	const POLL_MS = 5000;
	const POLL_MAX = 60;

	const link = (doctype, name) =>
		name && frappe.model.can_read(doctype)
			? `<a href="${esc(frappe.utils.get_form_link(doctype, name))}">${esc(name)}</a>`
			: esc(name);

	function desk(frm) {
		return (frm.doc.__onload || {}).desk || {};
	}

	// -- live totals and links -----------------------------------------------------------------

	function totals_html(frm) {
		const doc = frm.doc;
		const lines = [];
		const parts = [
			__("{0} cartons", [cint(doc.cartons)]),
			__("{0} pieces", [cint(doc.pieces)]),
			__("Output {0}", [kg(doc.output_kg)]),
		];
		if (flt(doc.input_kg) > 0) {
			parts.push(__("Input {0}", [kg(doc.input_kg)]));
			parts.push(__("Scrap {0}", [kg(doc.scrap_kg)]));
			parts.push(
				__("Ratio {0} (standard {1})", [
					format_number(flt(doc.io_ratio), null, 3),
					format_number(flt(doc.standard_ratio), null, 3),
				])
			);
		}
		lines.push(`<b>${parts.map(esc).join(" &middot; ")}</b>`);
		for (const row of doc.items || []) {
			if (!cint(row.cartons) && !row.work_order) continue;
			const text = [
				__("{0} cartons", [cint(row.cartons)]),
				__("{0} pieces", [cint(row.pieces)]),
				kg(row.net_kg),
			];
			if (flt(row.input_kg_allocated) > 0) {
				text.push(__("input {0}", [kg(row.input_kg_allocated)]));
			}
			let line = `${esc(row.item)}: ${text.map(esc).join(", ")}`;
			const links = [
				[__("Work Order"), "Work Order", row.work_order],
				[__("Job Card"), "Job Card", row.job_card],
				[__("Material Transfer"), "Stock Entry", row.material_transfer],
				[__("Manufacture entry"), "Stock Entry", row.stock_entry],
			]
				.filter((entry) => entry[2])
				.map((entry) => `${esc(entry[0])} ${link(entry[1], entry[2])}`);
			if (links.length) line += ` &rarr; ${links.join(" &middot; ")}`;
			lines.push(line);
		}
		for (const row of doc.operators || []) {
			lines.push(
				`${esc(row.operator)}: ${esc(__("{0} cartons", [cint(row.cartons)]))}, ${esc(
					__("{0} pieces", [cint(row.pieces)])
				)}`
			);
		}
		return lines.join("<br>");
	}

	function show_totals(frm) {
		if (frm.is_new()) return;
		const status = desk(frm).status || frm.doc.status;
		const colour = { Open: "blue", Closed: "orange", Posting: "orange", Posted: "green", Failed: "red" }[status];
		frm.dashboard.set_headline_alert(totals_html(frm), colour || "blue");
	}

	function show_intro(frm) {
		const state = desk(frm);
		if (frm.doc.error && frm.doc.status === "Failed") {
			frm.set_intro(
				`${esc(__("Posting failed"))}: ${esc(frm.doc.error)}<br>${esc(
					__("Everything already created is kept. Fix the cause, then press Repost: it carries on where it stopped.")
				)}`,
				"red"
			);
		} else if (state.posting_enabled === false && frm.doc.status === "Open") {
			frm.set_intro(
				__("Stock posting is turned off in Pack Station Settings: the shift cannot be closed until it is on."),
				"orange"
			);
		} else if (frm.doc.status === "Open") {
			frm.set_intro(
				__(
					"Cartons from this line's stations are added here as they arrive. After the shift, enter the input kg of foil and press Close shift."
				),
				"blue"
			);
		} else if (POLL_STATUSES.includes(frm.doc.status)) {
			frm.set_intro(
				__("The documents are being created in the background. This page updates by itself."),
				"orange"
			);
		} else if (frm.doc.status === "Posted") {
			frm.set_intro(__("Posted: the Work Orders, Job Cards and stock entries below were created."), "green");
		} else {
			frm.set_intro("");
		}
	}

	// -- read-only except the input kg while Open -----------------------------------------------

	function lock_form(frm) {
		const editable = !!desk(frm).editable && frappe.user.has_role(["Pack Station Manager", "System Manager"]);
		frm.set_df_property("input_kg", "read_only", editable ? 0 : 1);
		for (const table of ["items", "operators"]) {
			const grid = frm.fields_dict[table] && frm.fields_dict[table].grid;
			if (!grid) continue;
			grid.cannot_add_rows = true;
			grid.cannot_delete_rows = true;
			frm.set_df_property(table, "read_only", 1);
		}
	}

	// -- close ------------------------------------------------------------------------------------

	function preview(frm, input_kg, allocation) {
		return frappe.call({
			method: "ob_packstation.shift_run.get_close_preview",
			type: "POST",
			args: { name: frm.doc.name, input_kg, allocation: allocation ? JSON.stringify(allocation) : null },
		});
	}

	function create_list_html(result) {
		const rows = (result.items || []).map((item) => {
			const parts = [
				__("1 Work Order for {0} ({1} cartons)", [esc(item.item), cint(item.cartons)]),
				__("1 Job Card with {0} operators ({1} time logs)", [cint(item.operators), cint(item.time_logs)]),
				__("1 Material Transfer of {0} of foil", [kg(item.allocated)]),
				__("1 Manufacture entry for {0}, with {1} of scrap", [kg(item.net_kg), kg(item.scrap_kg)]),
			];
			return `<li><b>${esc(item.item)}</b><ul>${parts.map((text) => `<li>${text}</li>`).join("")}</ul></li>`;
		});
		return rows.length ? `<ul>${rows.join("")}</ul>` : "";
	}

	function summary_html(result) {
		const html = [];
		if (flt(result.input_kg) > 0 && flt(result.output_kg) > 0) {
			html.push(
				`<p>${esc(
					__("Input {0}, output {1}, scrap {2}, ratio {3} (standard {4}).", [
						kg(result.input_kg),
						kg(result.output_kg),
						kg(result.scrap_kg),
						format_number(flt(result.io_ratio), null, 3),
						format_number(flt(result.standard_ratio), null, 3),
					])
				)}</p>`
			);
		}
		if ((result.problems || []).length) {
			html.push(
				`<div class="alert alert-danger"><b>${esc(__("This shift cannot be closed yet"))}:</b><ul>${result.problems
					.map((problem) => `<li>${esc(problem)}</li>`)
					.join("")}</ul></div>`
			);
		} else {
			html.push(`<p>${esc(__("Closing this shift will create, in the background:"))}</p>`, create_list_html(result));
			html.push(
				`<p class="text-muted">${esc(
					__("Each document can be cancelled in ERPNext afterwards; Repost then rebuilds what is missing.")
				)}</p>`
			);
		}
		return html.join("");
	}

	function read_allocation(dialog, items) {
		const allocation = {};
		items.forEach((item, index) => {
			allocation[item.item] = flt(dialog.get_value(`alloc_${index}`));
		});
		return allocation;
	}

	function apply_preview(dialog, result) {
		dialog.fields_dict.summary.$wrapper.html(summary_html(result));
		dialog.get_primary_btn().prop("disabled", !result.can_close);
		dialog._ob_can_close = !!result.can_close;
	}

	function schedule_preview(dialog) {
		clearTimeout(dialog._ob_timer);
		dialog._ob_timer = setTimeout(() => refresh_preview(dialog), 400);
	}

	function refresh_preview(dialog) {
		const frm = dialog._ob_frm;
		const allocation = dialog._ob_many ? read_allocation(dialog, dialog._ob_items) : null;
		preview(frm, flt(frm.doc.input_kg), allocation).then((r) => {
			if (r && r.message) apply_preview(dialog, r.message);
		});
	}

	function open_close_dialog(frm, first) {
		const items = first.items || [];
		const many = items.length > 1;
		const fields = [];
		let dialog = null;
		if (many) {
			fields.push({
				fieldtype: "HTML",
				options: `<p class="text-muted">${esc(
					__("Input kg per item. It starts as each item's output plus its share of the scrap; change it if the foil was used unevenly. The total must equal the input kg.")
				)}</p>`,
			});
			items.forEach((item, index) => {
				fields.push({
					fieldname: `alloc_${index}`,
					fieldtype: "Float",
					precision: 3,
					label: frappe.utils.escape_html(item.item),
					default: flt((first.allocation || {})[item.item] || (first.default_allocation || {})[item.item]),
					description: __("Output {0}; standard ratio {1}", [
						kg(item.net_kg),
						format_number(flt(item.standard_ratio), null, 3),
					]),
					onchange() {
						if (dialog) schedule_preview(dialog);
					},
				});
			});
		}
		fields.push({ fieldname: "summary", fieldtype: "HTML" });
		dialog = new frappe.ui.Dialog({
			title: __("Close shift {0}", [frm.doc.name]),
			fields,
			primary_action_label: __("Close shift"),
			primary_action() {
				if (!dialog._ob_can_close) return;
				const allocation = many ? read_allocation(dialog, items) : null;
				dialog.get_primary_btn().prop("disabled", true);
				frappe.call({
					method: "ob_packstation.shift_run.close_shift_run",
					type: "POST",
					args: {
						name: frm.doc.name,
						input_kg: flt(frm.doc.input_kg),
						allocation: allocation ? JSON.stringify(allocation) : null,
					},
					freeze: true,
					freeze_message: __("Closing the shift..."),
					callback: (r) => {
						dialog.hide();
						if (!r.message) return;
						frappe.show_alert({
							message: __("Shift Run {0} is {1}: the documents are being created.", [
								esc(frm.doc.name),
								esc(__(r.message.status)),
							]),
							indicator: "orange",
						});
						frm.reload_doc();
					},
					error: () => {
						// The server says why (nothing was created); look again at what blocks it.
						refresh_preview(dialog);
					},
				});
			},
		});
		dialog._ob_frm = frm;
		dialog._ob_items = items;
		dialog._ob_many = many;
		dialog.show();
		apply_preview(dialog, first);
	}

	function close_shift(frm) {
		const proceed = () => {
			const input_kg = flt(frm.doc.input_kg);
			if (!(input_kg > 0)) {
				frm.scroll_to_field("input_kg");
				frappe.show_alert({ message: __("Enter the input kg of foil first."), indicator: "orange" });
				return;
			}
			preview(frm, input_kg, null).then((r) => {
				if (r && r.message) open_close_dialog(frm, r.message);
			});
		};
		if (frm.is_dirty()) {
			frm.save().then(proceed);
		} else {
			proceed();
		}
	}

	// -- repost -----------------------------------------------------------------------------------

	function repost(frm) {
		frappe.confirm(
			__("Post Shift Run {0} again? It carries on after the last document created; nothing is made twice.", [
				esc(frm.doc.name),
			]),
			() =>
				frappe.call({
					method: "ob_packstation.shift_run.repost_shift_run",
					type: "POST",
					args: { name: frm.doc.name },
					freeze: true,
					callback: (r) => {
						frappe.show_alert({
							message: __("Shift Run {0} is {1}", [esc(frm.doc.name), esc(__(r.message || ""))]),
							indicator: "orange",
						});
						frm.reload_doc();
					},
				})
		);
	}

	// -- follow the background job ---------------------------------------------------------------

	function stop_polling(frm) {
		if (frm._ob_poll) clearInterval(frm._ob_poll);
		frm._ob_poll = null;
	}

	function poll(frm) {
		if (frm._ob_poll || !POLL_STATUSES.includes(frm.doc.status)) return;
		let count = 0;
		frm._ob_poll = setInterval(() => {
			const here = typeof cur_frm !== "undefined" && cur_frm === frm;
			if (!here || count++ >= POLL_MAX || !POLL_STATUSES.includes(frm.doc.status)) {
				stop_polling(frm);
				return;
			}
			if (!frm.is_dirty()) frm.reload_doc();
		}, POLL_MS);
	}

	frappe.ui.form.on("Shift Run", {
		refresh(frm) {
			if (frm.is_new()) return;
			const state = desk(frm);
			frm.page.set_indicator(__(frm.doc.status), (state.indicator || [])[1] || "gray");
			lock_form(frm);
			show_totals(frm);
			show_intro(frm);
			if (!POLL_STATUSES.includes(frm.doc.status)) stop_polling(frm);
			if (state.can_close) {
				frm.add_custom_button(__("Close shift"), () => close_shift(frm));
				frm.change_custom_button_type(__("Close shift"), null, "primary");
			}
			if (state.can_repost) {
				frm.add_custom_button(__("Repost"), () => repost(frm));
			}
			poll(frm);
		},
		on_hide(frm) {
			stop_polling(frm);
		},
	});
})();
