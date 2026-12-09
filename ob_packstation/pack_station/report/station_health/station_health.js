// A station is online when it called the server in the last 5 minutes (any config pull or sync).
frappe.query_reports["Station Health"] = {
	filters: [],

	formatter(value, row, column, data, default_formatter) {
		const formatted = default_formatter(value, row, column, data);
		if (column.fieldname === "station" && data) {
			const colour = data.online ? "green" : "red";
			const title = data.online ? __("Online") : __("Offline");
			return `<span class="indicator-pill ${colour}" title="${title}">${formatted}</span>`;
		}
		return formatted;
	},
};
