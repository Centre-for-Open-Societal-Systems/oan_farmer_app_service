from frappe.model.document import Document


def price_name(commodity: str, marketplace: str, price_date) -> str:
	return f"{commodity}-{marketplace}-{price_date}"


class OANMarketPrice(Document):
	"""One validated NMIS price of a commodity at a market on a collection date."""

	def autoname(self):
		# One row per pair and date, so storing a price twice updates it.
		self.name = price_name(self.commodity, self.marketplace, self.price_date)
