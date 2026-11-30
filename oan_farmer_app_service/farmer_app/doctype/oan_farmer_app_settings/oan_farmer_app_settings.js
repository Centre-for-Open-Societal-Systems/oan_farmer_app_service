frappe.ui.form.on("OAN Farmer App Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Sync market prices now"), () =>
			frm.call("queue_market_sync").then(() =>
				frappe.show_alert({
					message: __("Market price sync queued"),
					indicator: "green",
				})
			)
		);
	},
});
