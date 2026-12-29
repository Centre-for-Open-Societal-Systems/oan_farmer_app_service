"""How an NMIS price moved since the collection before it, for the market price screens.

NMIS prices a commodity in each tier (producer, wholesale, retail) as a `{min, max}` range. The app
shows one number per tier and its change ("7,800 ETB/qt, +2.4% since 5 Nov"), so each range is
reduced to its midpoint and the midpoints of two collection dates are compared. Collections are
roughly weekly but not on fixed days, so the comparison is with the previous collection, whatever
its date.
"""

TIERS = ("producer", "wholesale", "retail")


def midpoint(price_range: dict | None) -> float | None:
	if not price_range or price_range.get("min") is None or price_range.get("max") is None:
		return None
	return (price_range["min"] + price_range["max"]) / 2


def with_midpoints(prices: dict | None) -> dict:
	"""Each tier's `{min, max}` with its `mid` added; a tier without a price stays None."""
	prices = prices or {}
	return {
		tier: {"min": prices[tier]["min"], "max": prices[tier]["max"], "mid": midpoint(prices[tier])}
		if midpoint(prices.get(tier)) is not None
		else None
		for tier in TIERS
	}


def price_change(current: dict | None, previous: dict | None) -> dict:
	"""`{tier: {change, change_pct, direction}}`, None for a tier that lacks a price on either date."""
	result = {}
	for tier in TIERS:
		now, before = midpoint((current or {}).get(tier)), midpoint((previous or {}).get(tier))
		if now is None or before is None:
			result[tier] = None
			continue
		change = round(now - before, 2)
		result[tier] = {
			"change": change,
			"change_pct": round(change / before * 100, 1) if before else None,
			"direction": "up" if change > 0 else "down" if change < 0 else "flat",
		}
	return result
