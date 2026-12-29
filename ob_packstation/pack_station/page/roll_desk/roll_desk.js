// Roll Run: put a scanned roll on a machine, then close it on the core. Built for a tablet.
// The server checks every figure; this page only collects and shows them.
frappe.pages["roll-desk"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Roll Run"), single_column: true });
	const big = "height:56px;font-size:1.3rem";
	let roll = null;
	let busy = false;

	const esc = (value) => frappe.utils.escape_html(value === null || value === undefined ? "" : String(value));
	// Values are in kg; below a kilogram they read in grams.
	const weight = (value) => {
		const grams = Math.round(Number(value || 0) * 1000);
		return Math.abs(grams) < 1000 ? `${grams} g` : `${(grams / 1000).toFixed(3)} kg`;
	};

	const body = $(`
		<div style="max-width:760px;margin:0 auto;padding:16px">
			<div class="result"></div>
			<div style="display:flex;gap:8px">
				<input type="search" class="form-control scan" style="${big};flex:1" autocomplete="off"
					placeholder="${__("Scan roll barcode")}">
				<button type="button" class="btn btn-default camera" style="height:56px" title="${__("Scan with camera")}">
					${frappe.utils.icon("scan-line", "md")}
				</button>
			</div>
			<div class="start" style="display:none;margin-top:12px">
				<h4 class="title"></h4>
				<div class="fields"></div>
				<button class="btn btn-primary go" style="${big};width:100%">${__("Start on machine")}</button>
			</div>
			<h5 style="margin-top:28px">${__("On the machines")}</h5>
			<div class="running"></div>
			<h5 style="margin-top:28px">${__("Last closed")}</h5>
			<div class="closed"></div>
		</div>`).appendTo(page.main);
	const scan = body.find(".scan");

	const fields = new frappe.ui.FieldGroup({
		parent: body.find(".fields"),
		fields: [
			{ fieldname: "weight_kg", fieldtype: "Data", label: __("Full roll weight (kg)"), reqd: 1 },
			{ fieldname: "foil_item", fieldtype: "Link", options: "Item", label: __("Foil item (new roll)") },
			{ fieldname: "workstation", fieldtype: "Select", options: [], label: __("Machine"), reqd: 1,
				onchange: () => load_job_cards() },
			{ fieldname: "job_card", fieldtype: "Select", options: [], label: __("Job card"), hidden: 1 },
			{ fieldname: "item", fieldtype: "Link", options: "Item", label: __("Product to be made"), reqd: 1 },
		],
	});
	fields.make();

	function say(text, colour) {
		body.find(".result").html(text ? `<div class="alert alert-${colour}">${esc(text)}</div>` : "");
	}

	// The paper sheet, from one run.
	function sheet(run) {
		const lines = [
			[__("Our net weight"), weight(run.our_net_kg)],
			[__("Core weight"), weight(run.core_kg)],
			[__("Net minus core"), weight(run.usable_kg)],
			[__("Boxes produced"), run.boxes],
			[__("Total box weight"), weight(run.box_kg)],
			[__("Loose packets"), weight(run.loose_packets_kg)],
			[__("Loose pieces"), weight(run.loose_pieces_kg)],
			[__("Total output"), weight(run.output_kg)],
			[__("Scrap weight"), weight(run.scrap_kg)],
			[__("Scrap percentage"), `${Number(run.scrap_percent || 0).toFixed(2)} %`],
		];
		return `<table class="table table-sm" style="margin:8px 0 0">${lines
			.map(([name, value]) => `<tr><td>${esc(name)}</td><td class="text-right">${esc(value)}</td></tr>`)
			.join("")}</table>`;
	}

	function card(run, extra) {
		return `<div class="frappe-card" style="padding:14px;margin-bottom:10px">
			<div style="font-size:1.15rem"><b>${esc(run.workstation)}</b> · ${esc(run.batch_no)} · ${esc(run.item)}</div>
			${extra}</div>`;
	}

	// Job Card basis: the product comes from the machine's open job card.
	let basis = "Item";

	function apply_basis() {
		const by_card = basis === "Job Card";
		fields.set_df_property("job_card", "hidden", by_card ? 0 : 1);
		fields.set_df_property("job_card", "reqd", by_card ? 1 : 0);
		fields.set_df_property("item", "hidden", by_card ? 1 : 0);
		fields.set_df_property("item", "reqd", by_card ? 0 : 1);
	}

	let cards = [];

	function load_job_cards() {
		const workstation = fields.get_value("workstation");
		if (basis !== "Job Card" || !workstation) return;
		frappe.call({
			method: "ob_packstation.roll_run.open_job_cards",
			args: { workstation },
			callback: ({ message }) => {
				cards = message;
				fields.set_df_property("job_card", "options", [
					"",
					...cards.map((card) => ({
						value: card.name,
						label: `${card.name} · ${card.production_item} · ${card.total_completed_qty}/${card.for_quantity}`,
					})),
				]);
				if (!cards.length) say(__("No open job card on {0}: packing is blocked", [workstation]), "warning");
			},
		});
	}

	function refresh() {
		frappe.call({
			method: "ob_packstation.roll_run.board",
			callback: ({ message }) => {
				fields.set_df_property("workstation", "options", ["", ...message.machines]);
				basis = message.basis;
				apply_basis();
				const running = message.running.map((run) =>
					card(
						run,
						`<div class="text-muted">${__("Roll {0} · {1} boxes · {2}", [weight(run.our_net_kg), run.boxes, weight(run.box_kg)])}</div>
						<button class="btn btn-default finish" data-run="${esc(run.name)}" style="${big};width:100%;margin-top:8px">${__("Roll finished")}</button>`
					)
				);
				body.find(".running").html(running.join("") || `<div class="text-muted">${__("No roll on any machine")}</div>`);
				body.find(".closed").html(
					message.closed.map((run) => card(run, sheet(run))).join("") || `<div class="text-muted">-</div>`
				);
			},
		});
	}

	function clear() {
		roll = null;
		body.find(".start").hide();
		scan.val("").focus();
		fields.clear();
	}

	function lookup(code) {
		say("");
		clear();
		frappe.call({
			method: "ob_packstation.roll_run.scan_roll",
			args: { code },
			callback: ({ message }) => {
				roll = message;
				body.find(".title").text(
					message.known ? `${message.batch_no}  ·  ${message.item}` : __("{0}  ·  new roll", [message.batch_no])
				);
				fields.set_df_property("foil_item", "hidden", message.known ? 1 : 0);
				if (message.our_net_kg) fields.set_value("weight_kg", String(message.our_net_kg));
				body.find(".start").show();
			},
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

	body.find(".go").on("click", () => {
		if (busy || !roll) return;
		const values = fields.get_values();
		if (!values) return;
		if (basis === "Job Card") {
			const card = cards.find((row) => row.name === values.job_card);
			if (!card) return;
			values.item = card.production_item;
		}
		busy = true;
		frappe.call({
			method: "ob_packstation.roll_run.start_run",
			args: { batch_no: roll.batch_no, ...values },
			callback: () => {
				say(__("Roll {0} is on {1}", [roll.batch_no, values.workstation]), "success");
				clear();
				refresh();
			},
			always: () => (busy = false),
		});
	});

	body.on("click", ".finish", function () {
		const run = $(this).data("run");
		const dialog = new frappe.ui.Dialog({
			title: __("Roll finished"),
			fields: [
				{ fieldname: "core_kg", fieldtype: "Data", label: __("Core weight (kg)"), reqd: 1 },
				{ fieldname: "loose_packets_kg", fieldtype: "Data", label: __("Loose packets (kg)") },
				{ fieldname: "loose_pieces_kg", fieldtype: "Data", label: __("Loose pieces (kg)") },
				{ fieldname: "cup_waste_kg", fieldtype: "Data", label: __("Cup waste (kg)") },
			],
			primary_action_label: __("Close roll"),
			primary_action(values) {
				frappe.call({
					method: "ob_packstation.roll_run.close_run",
					args: { run, ...values },
					freeze: true,
					callback: ({ message }) => {
						dialog.hide();
						const scrap = __("Scrap {0}, {1} %", [weight(message.scrap_kg), Number(message.scrap_percent).toFixed(2)]);
						if (message.job_card_error) {
							say(`${scrap}. ${__("Job card not updated")}: ${message.job_card_error}`, "warning");
						} else {
							say(scrap, "success");
						}
						refresh();
					},
				});
			},
		});
		dialog.show();
	});

	wrapper.on_roll_run_show = () => {
		refresh();
		scan.focus();
	};
};

frappe.pages["roll-desk"].on_page_show = function (wrapper) {
	wrapper.on_roll_run_show && setTimeout(wrapper.on_roll_run_show, 100);
};
