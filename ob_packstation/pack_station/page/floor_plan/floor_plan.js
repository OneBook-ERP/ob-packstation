// Floor Plan: a live grid of the enabled Pack Stations that have a Floor X / Floor Y position.
// The server decides every figure and state; this page only draws them.
const FLOOR_PLAN_METHOD = "ob_packstation.pack_station.page.floor_plan.floor_plan.get_floor_plan";
const FLOOR_PLAN_REFRESH_MS = 30000;
const FLOOR_PLAN_COLOURS = {
	Online: ["#e6f4ea", "#2e7d32"],
	Offline: ["#eceff1", "#607d8b"],
	"Scale fault": ["#fdecea", "#c62828"],
	"Printer fault": ["#fff4e5", "#e65100"],
};

frappe.pages["floor-plan"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Floor Plan"), single_column: true });
	const body = $('<div class="floor-plan"></div>').appendTo(page.main);
	const state = { timer: null, stopped: true };

	function esc(value) {
		return frappe.utils.escape_html(value === null || value === undefined ? "" : String(value));
	}

	function tile(row) {
		const colours = FLOOR_PLAN_COLOURS[row.state] || FLOOR_PLAN_COLOURS.Offline;
		const lines = [
			'<div style="font-weight:600;font-size:1.1em">' + esc(row.code) + "</div>",
			row.zone ? '<div class="text-muted">' + esc(row.zone) + "</div>" : "",
			'<div style="font-weight:600;color:' + colours[1] + '" title="' + esc(row.reason) + '">' + esc(__(row.state)) + "</div>",
			'<div class="text-muted" style="font-size:0.85em">' + esc(row.reason) + "</div>",
			"<div>" + (row.operator ? esc(row.operator) : '<span class="text-muted">' + esc(__("No operator today")) + "</span>") + "</div>",
			"<div>" + esc(__("{0} cartons, {1} pieces", [row.cartons, row.pieces])) + "</div>",
		];
		if (row.percent_of_target !== null && row.percent_of_target !== undefined) {
			lines.push("<div>" + esc(__("{0}% of target ({1} per hour)", [row.percent_of_target, row.target_pieces_per_hour])) + "</div>");
		} else if (row.target_pieces_per_hour) {
			lines.push('<div class="text-muted">' + esc(__("Target {0} per hour", [row.target_pieces_per_hour])) + "</div>");
		}
		return (
			'<div class="floor-plan-tile" data-station="' + esc(row.code) + '" style="grid-column:' + Number(row.x) +
			";grid-row:" + Number(row.y) + ";background:" + colours[0] + ";border:2px solid " + colours[1] +
			';border-radius:8px;padding:10px;cursor:pointer;min-width:0;overflow-wrap:anywhere">' + lines.join("") + "</div>"
		);
	}

	function draw(data) {
		const stations = (data && data.stations) || [];
		const unplaced = (data && data.unplaced) || [];
		let html = "";
		if (!stations.length) {
			html += '<div class="text-muted" style="padding:20px">' +
				esc(__("No station has a position on the floor yet. Open a Pack Station and set Floor X and Floor Y (counting from 1).")) + "</div>";
		} else {
			const columns = Math.max.apply(null, stations.map((row) => Number(row.x) || 1));
			html += '<div style="overflow-x:auto"><div class="floor-plan-grid" style="display:grid;gap:12px;padding:12px;grid-template-columns:repeat(' +
				columns + ',minmax(170px,1fr))">' + stations.map(tile).join("") + "</div></div>";
		}
		if (unplaced.length) {
			html += '<div style="padding:12px"><h5>' + esc(__("Unplaced stations")) + "</h5><ul>" +
				unplaced.map((row) =>
					'<li><a class="floor-plan-unplaced" data-station="' + esc(row.code) + '" href="#">' + esc(row.code) +
					"</a> (" + esc(__(row.state)) + ")</li>"
				).join("") + "</ul></div>";
		}
		if (data && data.note) {
			html += '<div class="text-warning" style="padding:0 12px 6px;font-size:0.85em">' + esc(data.note) + "</div>";
		}
		if (data && data.generated_at) {
			html += '<div class="text-muted" style="padding:0 12px 12px;font-size:0.85em">' +
				esc(__("Updated {0}", [data.generated_at])) + "</div>";
		}
		body.html(html);
		body.find("[data-station]").on("click", function (event) {
			event.preventDefault();
			frappe.set_route("Form", "Pack Station", $(this).attr("data-station"));
		});
	}

	function refresh() {
		frappe.call({
			method: FLOOR_PLAN_METHOD,
			callback: (r) => {
				if (!state.stopped) draw(r.message);
			},
			error: () => {
				if (!state.stopped) body.html('<div class="text-muted" style="padding:20px">' + esc(__("The floor plan could not be loaded.")) + "</div>");
			},
		});
	}

	function start() {
		stop();
		state.stopped = false;
		refresh();
		state.timer = setInterval(refresh, FLOOR_PLAN_REFRESH_MS);
	}

	function stop() {
		state.stopped = true;
		if (state.timer) clearInterval(state.timer);
		state.timer = null;
	}

	wrapper.floor_plan_start = start;
	wrapper.floor_plan_stop = stop;
	$(window).on("beforeunload", stop);
};

frappe.pages["floor-plan"].on_page_show = function (wrapper) {
	if (wrapper.floor_plan_start) wrapper.floor_plan_start();
};

frappe.pages["floor-plan"].on_page_hide = function (wrapper) {
	if (wrapper.floor_plan_stop) wrapper.floor_plan_stop();
};
