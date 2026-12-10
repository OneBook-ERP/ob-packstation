// Shift Run list: the indicator is the status (Open blue, Closed and Posting orange, Posted green,
// Failed red); the columns come from the doctype (line, shift, date, input, output, scrap, ratio).
frappe.listview_settings["Shift Run"] = {
	add_fields: ["status", "io_ratio", "standard_ratio"],
	get_indicator(doc) {
		const colours = { Open: "blue", Closed: "orange", Posting: "orange", Posted: "green", Failed: "red" };
		return [__(doc.status), colours[doc.status] || "gray", `status,=,${doc.status}`];
	},
};
