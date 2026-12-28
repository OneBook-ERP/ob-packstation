// Roll Inward: scan a roll, weigh it, confirm. Scanners type the code and press Enter.
// The server checks every figure; this page only collects and shows them.
frappe.pages["roll-inward"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Roll Inward"), single_column: true });
	const manager = ["Pack Station Manager", "System Manager"].some((role) => frappe.user.has_role(role));
	const UNUSUAL_SHARE = 0.05;
	let roll = null;
	let busy = false;
	let tolerance = 0;

	const big = "height:56px;font-size:1.3rem";
	const body = $(`
		<div style="max-width:720px;margin:0 auto;padding:16px">
			<div style="display:flex;gap:8px">
				<input type="search" class="form-control scan" style="${big};flex:1" autocomplete="off"
					placeholder="${__("Scan roll barcode")}">
				<button type="button" class="btn btn-default camera" style="height:56px" title="${__("Scan with camera")}">
					${frappe.utils.icon("scan-line", "md")}
				</button>
			</div>
			<div class="result" style="margin-top:12px"></div>
			<div class="roll" style="display:none;margin-top:16px">
				<h4 class="title"></h4>
				<div class="details text-muted"></div>
				<div style="display:flex;gap:12px;flex-wrap:wrap;margin-top:12px">
					<input class="form-control gross" style="${big};flex:1;min-width:160px" inputmode="decimal" placeholder="${__("Our gross kg")}">
					<input class="form-control net" style="${big};flex:1;min-width:160px" inputmode="decimal" placeholder="${__("Our net kg")}">
					<input class="form-control lot" style="${big};flex:1;min-width:160px" placeholder="${__("Lot no (optional)")}">
				</div>
				<div class="difference" style="font-size:1.3rem;margin-top:12px"></div>
				<button class="btn btn-primary confirm" style="${big};width:100%;margin-top:12px">${__("Confirm roll")}</button>
			</div>
		</div>`).appendTo(page.main);
	const scan = body.find(".scan");

	const esc = (value) => frappe.utils.escape_html(value === null || value === undefined ? "" : String(value));
	const kg = (value) => Number(value).toFixed(3);

	function say(text, colour) {
		body.find(".result").html(text ? `<div class="alert alert-${colour}">${esc(text)}</div>` : "");
	}

	function clear() {
		roll = null;
		body.find(".roll").hide();
		body.find("input").val("");
		body.find(".difference").text("");
		scan.focus();
	}

	function show(found) {
		roll = found;
		tolerance = found.tolerance_kg;
		body.find(".title").text(`${found.batch_no}  ·  ${found.description || found.item_name}`);
		body.find(".details").text(
			`${found.supplier}  ·  ${found.item_name}  ·  ${__("Supplier net {0} kg", [kg(found.supplier_net_kg)])}  ·  ` +
				__("{0} of {1} pending", [found.pending, found.total])
		);
		body.find(".roll").show();
		if (found.status !== "Expected") {
			say(__("Roll {0} is already {1}", [found.batch_no, __(found.status)]), "warning");
		}
		body.find(".confirm").prop("disabled", found.status !== "Expected");
		body.find(".gross").focus();
	}

	function lookup(code) {
		say("");
		clear();
		frappe.call({
			method: "ob_packstation.roll_inward.scan_roll",
			args: { code },
			callback: ({ message }) => message && show(message),
		});
	}

	scan.on("keydown", (event) => {
		if (event.key === "Enter" && scan.val().trim()) lookup(scan.val());
	});

	body.find(".camera").on("click", () => {
		new frappe.ui.Scanner({
			dialog: true,
			multiple: false,
			on_scan: (data) => data && data.decodedText && lookup(data.decodedText),
		});
	});

	body.find(".net").on("input", () => {
		const net = Number(body.find(".net").val());
		if (!roll || !(net > 0)) return body.find(".difference").text("");
		const difference = net - roll.supplier_net_kg;
		body.find(".difference")
			.text(__("Difference {0} kg", [(difference >= 0 ? "+" : "") + kg(difference)]))
			.css("color", Math.abs(difference) > tolerance ? "var(--red-600)" : "var(--green-600)");
	});

	function done(result) {
		let text = __("Roll {0} received. {1} still to come.", [result.batch_no, result.pending]);
		if (result.purchase_receipt) text += " " + __("Purchase Receipt {0} booked.", [result.purchase_receipt]);
		if (result.receipt_error) text += " " + __("The receipt could not be booked: {0}", [result.receipt_error]);
		clear();
		say(text, result.receipt_error || result.flagged ? "warning" : "success");
	}

	function send(confirm_unusual) {
		if (busy || !roll) return;
		busy = true;
		body.find(".confirm").prop("disabled", true);
		frappe.call({
			method: "ob_packstation.roll_inward.confirm_roll",
			args: {
				loading_slip: roll.loading_slip,
				batch_no: roll.batch_no,
				our_gross_kg: body.find(".gross").val(),
				our_net_kg: body.find(".net").val(),
				lot_no: body.find(".lot").val(),
				confirm_unusual,
			},
			callback: ({ message }) => message && done(message),
			always: () => {
				busy = false;
				body.find(".confirm").prop("disabled", !roll || roll.status !== "Expected");
			},
		});
	}

	body.find(".confirm").on("click", () => {
		const net = Number(body.find(".net").val());
		const difference = roll ? net - roll.supplier_net_kg : 0;
		if (net > 0 && Math.abs(difference) > UNUSUAL_SHARE * roll.supplier_net_kg) {
			frappe.confirm(__("This differs from the supplier's weight by {0} kg. Save anyway?", [kg(difference)]), () => send(1));
		} else {
			send(0);
		}
	});

	function manage(title, fields, method) {
		const dialog = new frappe.ui.Dialog({
			title,
			fields: [
				{ fieldname: "loading_slip", fieldtype: "Link", options: "Loading Slip", label: __("Loading Slip"), reqd: 1, default: roll && roll.loading_slip },
				...fields,
				{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
			],
			primary_action_label: title,
			primary_action(values) {
				frappe.call({
					method,
					args: values,
					freeze: true,
					callback: ({ message }) => {
						dialog.hide();
						clear();
						let text = __("Saved.");
						if (message && message.purchase_receipt) text += " " + __("Purchase Receipt {0} booked.", [message.purchase_receipt]);
						if (message && message.receipt_error) text += " " + __("The receipt could not be booked: {0}", [message.receipt_error]);
						say(text, message && message.receipt_error ? "warning" : "success");
					},
				});
			},
		});
		dialog.show();
	}

	if (manager) {
		page.add_inner_button(__("Mark missing"), () =>
			manage(
				__("Mark missing"),
				[{ fieldname: "batch_no", fieldtype: "Data", label: __("Batch No"), reqd: 1, default: roll && roll.batch_no }],
				"ob_packstation.roll_inward.mark_missing"
			)
		);
		page.add_inner_button(__("Add roll"), () =>
			manage(
				__("Add roll"),
				[
					{ fieldname: "batch_no", fieldtype: "Data", label: __("Batch No"), reqd: 1 },
					{ fieldname: "item", fieldtype: "Link", options: "Item", label: __("Item"), reqd: 1 },
					{ fieldname: "supplier_net_kg", fieldtype: "Data", label: __("Supplier Net (kg)"), reqd: 1 },
				],
				"ob_packstation.loading_slip.add_roll"
			)
		);
	}

	wrapper.on_roll_inward_show = () => scan.focus();
};

frappe.pages["roll-inward"].on_page_show = function (wrapper) {
	wrapper.on_roll_inward_show && setTimeout(wrapper.on_roll_inward_show, 100);
};
