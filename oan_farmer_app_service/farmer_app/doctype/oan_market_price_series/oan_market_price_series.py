from frappe.model.document import Document


def series_name(commodity: str, marketplace: str) -> str:
	return f"{commodity}-{marketplace}"


class OANMarketPriceSeries(Document):
	"""What the market price sync has asked NMIS about one commodity at one market."""

	def autoname(self):
		self.name = series_name(self.commodity, self.marketplace)
