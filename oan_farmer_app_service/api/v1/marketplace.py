"""Marketplace (NMIS Public API) backend for read-only validated agricultural market prices.

The plain NMIS routes are passed through. The gateway verifies the farmer's JWT, but does not
forward it (`forward_token=False`) because NMIS is a public, unauthenticated third-party API.

NMIS filters nothing by place, knows no coordinates and answers one price per call, so the market
lists, the nearby search and the price screens answer from the copy the market price sync keeps
(market_sync.py). `meta.synced_at` says when that copy was last refreshed.
"""

import frappe
from frappe import _

from oan_farmer_app_service.api import envelope, geo
from oan_farmer_app_service.api.price_summary import TIERS, price_change, with_midpoints
from oan_farmer_app_service.api.proxy import Route, declare, valid_version
from oan_farmer_app_service.api.router import mobile_route
from oan_farmer_app_service.api.upstream import SETTINGS_DOCTYPE
from oan_farmer_app_service.market_sync import COMMODITY, MARKET

declare(
	"marketplace",
	[
		Route(
			("GET",),
			"/health",
			"/{version}/health",
			"Marketplace service health check",
			forward_token=False,
		),
		Route(
			("GET",),
			"/market-prices/commodities",
			"/{version}/market-prices/commodities",
			"List or search commodities",
			forward_token=False,
		),
		Route(
			("GET",),
			"/market-prices/latest",
			"/{version}/market-prices/latest",
			"Latest validated market price",
			forward_token=False,
		),
		Route(
			("GET",),
			"/market-prices",
			"/{version}/market-prices",
			"Historical validated market price by date (or latest when omitted)",
			forward_token=False,
		),
	],
)

_PLACE_FILTERS = ("region", "zone", "woreda")
_MAX_PAGE_SIZE = 100
_MAX_RADIUS_KM = 1000
_MARKET_FIELDS = [
	"name",
	"marketplace_id",
	"market_name",
	"region",
	"zone",
	"woreda",
	"latitude",
	"longitude",
	"location_level",
]
_COMMODITY_FIELDS = ["name", "commodity_id", "commodity_name", "commodity_type", "subcategory", "unit"]
_PRICE_COLUMNS = ", ".join(f"p.{tier}_{bound}" for tier in TIERS for bound in ("min", "max"))


# -- request arguments --------------------------------------------------------


def _arg(name: str) -> str | None:
	return (frappe.request.args.get(name) or "").strip() or None


def _int_arg(name: str, default: int | None, low: int, high: int) -> int | None:
	raw = _arg(name)
	if raw is None:
		return default
	try:
		value = int(raw)
	except ValueError:
		frappe.throw(_("{0} must be a whole number").format(name), frappe.ValidationError)
	if not low <= value <= high:
		frappe.throw(_("{0} must be between {1} and {2}").format(name, low, high), frappe.ValidationError)
	return value


def _float_arg(name: str, low: float, high: float) -> float | None:
	raw = _arg(name)
	if raw is None:
		return None
	try:
		value = float(raw)
	except ValueError:
		frappe.throw(_("{0} must be a number").format(name), frappe.ValidationError)
	if not low <= value <= high:
		frappe.throw(_("{0} must be between {1} and {2}").format(name, low, high), frappe.ValidationError)
	return value


def _required_id(name: str) -> str:
	value = _int_arg(name, None, 1, 10**9)
	if value is None:
		frappe.throw(_("{0} is required").format(name), frappe.ValidationError)
	return str(value)


def _origin() -> tuple[float, float] | None:
	"""The point the app measures from: `lat` and `lon`, else the place `region`, `zone`, `woreda` name."""
	lat, lon = _float_arg("lat", -90, 90), _float_arg("lon", -180, 180)
	if (lat is None) != (lon is None):
		frappe.throw(_("lat and lon go together"), frappe.ValidationError)
	if lat is not None:
		return lat, lon
	names = [_arg(field) for field in _PLACE_FILTERS]
	if not any(names):
		return None
	place = geo.locate(*names)
	if not place:
		frappe.throw(_("That region, zone or woreda could not be placed on the map"), frappe.ValidationError)
	return place["lat"], place["lon"]


def _check_version(version: str):
	if not valid_version(version):
		raise frappe.DoesNotExistError(_("Resource not found"))


# -- the stored copy ----------------------------------------------------------


def _config() -> frappe._dict:
	return frappe.get_cached_doc(SETTINGS_DOCTYPE).market_config()


def _respond(data, message: str, pagination: dict | None = None) -> dict:
	synced_at = frappe.get_cached_doc(SETTINGS_DOCTYPE).market_sync_last_run
	return envelope.respond(
		envelope.Outcome(
			True,
			200,
			data=data,
			message=message,
			pagination=pagination,
			meta={"synced_at": str(synced_at) if synced_at else None},
		)
	)


def _markets(active_only: bool = True) -> dict[str, frappe._dict]:
	filters = {"active": 1} if active_only else {}
	return {row.name: row for row in frappe.get_all(MARKET, filters=filters, fields=_MARKET_FIELDS)}


def _commodities() -> dict[str, frappe._dict]:
	return {row.name: row for row in frappe.get_all(COMMODITY, fields=_COMMODITY_FIELDS)}


def _get(doctype: str, name: str, fields: list[str], label: str) -> frappe._dict:
	row = frappe.db.get_value(doctype, name, fields, as_dict=True)
	if not row:
		raise frappe.DoesNotExistError(_("{0} not found").format(label))
	return row


def _price_series(depth: int, **filters: str) -> dict[tuple[str, str], list[frappe._dict]]:
	"""The `depth` newest prices of each commodity at each market, newest first, keyed by the pair.

	`filters` are equality conditions on `commodity` or `marketplace`.
	"""
	where = " and ".join(f"p.{field} = %({field})s" for field in filters) or "1 = 1"
	rows = frappe.db.sql(
		f"""
		select * from (
			select p.commodity, p.marketplace, p.price_date, p.validated_at, p.currency, {_PRICE_COLUMNS},
				row_number() over (partition by p.commodity, p.marketplace order by p.price_date desc) as position
			from `tabOAN Market Price` p
			where {where}
		) ranked
		where position <= %(depth)s
		order by price_date desc
		""",
		{**filters, "depth": depth},
		as_dict=True,
	)
	series: dict[tuple[str, str], list[frappe._dict]] = {}
	for row in rows:
		series.setdefault((row.commodity, row.marketplace), []).append(row)
	return series


def _tiers(row: frappe._dict | None) -> dict | None:
	if not row:
		return None
	return {tier: {"min": row[f"{tier}_min"], "max": row[f"{tier}_max"]} for tier in TIERS}


def _market_out(market: frappe._dict, origin: tuple[float, float] | None = None) -> dict:
	"""A market in NMIS's own field names, with where it was placed."""
	out = {
		"id": market.marketplace_id,
		"name": market.market_name,
		"region": market.region,
		"zone": market.zone,
		"woreda": market.woreda,
		"lat": market.latitude,
		"lon": market.longitude,
		"location_level": market.location_level,
	}
	if origin:
		out["distance_km"] = _distance(origin, market)
	return out


def _distance(origin: tuple[float, float], market: frappe._dict) -> float | None:
	if market.latitude is None or market.longitude is None:
		return None
	return round(geo.distance_km(*origin, market.latitude, market.longitude), 1)


def _price_out(commodity: frappe._dict, market: frappe._dict, rows: list[frappe._dict] | None) -> dict:
	"""The newest price of a pair, as `/latest` shapes it, with midpoints and the change since the one before."""
	latest = rows[0] if rows else None
	previous = rows[1] if rows and len(rows) > 1 else None
	return {
		"commodity": commodity.commodity_name,
		"commodity_id": commodity.commodity_id,
		"commodity_type": commodity.commodity_type,
		"subcategory": commodity.subcategory,
		"unit": commodity.unit,
		"marketplace": market.market_name,
		"marketplace_id": market.marketplace_id,
		"region": market.region,
		"available": latest is not None,
		"price_date": str(latest.price_date) if latest else None,
		"validated_at": str(latest.validated_at) if latest and latest.validated_at else None,
		"currency": latest.currency if latest else None,
		"prices": with_midpoints(_tiers(latest)) if latest else None,
		"previous_price_date": str(previous.price_date) if previous else None,
		"change": price_change(_tiers(latest), _tiers(previous)) if previous else None,
	}


# -- markets ------------------------------------------------------------------


def _matches(market: frappe._dict) -> bool:
	"""Whether the market is in the place the app filtered by and matches its search."""
	for field in _PLACE_FILTERS:
		wanted = _arg(field)
		if wanted and geo.normalize(market[field]) != geo.normalize(wanted):
			return False
	search = geo.normalize(_arg("search"))
	return not search or any(
		search in geo.normalize(market[field]) for field in ("market_name", "region", "zone", "woreda")
	)


def _nmis_page(total: int, page: int, limit: int) -> dict:
	"""Pagination in NMIS's own keys, which the app already reads for this list."""
	pages = max(1, -(-total // limit))
	return {
		"page": page,
		"limit": limit,
		"total": total,
		"totalPages": pages,
		"hasNext": page < pages,
		"hasPrev": page > 1,
	}


def _list_markets(version: str) -> dict:
	_check_version(version)
	page = _int_arg("page", 1, 1, 10_000)
	limit = _int_arg("limit", 20, 1, _MAX_PAGE_SIZE)
	markets = sorted(
		(market for market in _markets().values() if _matches(market)),
		key=lambda market: market.market_name.lower(),
	)
	start = (page - 1) * limit
	return _respond(
		[_market_out(market) for market in markets[start : start + limit]],
		"Marketplaces retrieved successfully",
		pagination=_nmis_page(len(markets), page, limit),
	)


@mobile_route(
	"/marketplace/<version>/market-prices/markets",
	summary="List or search markets, optionally within a region, zone or woreda",
)
def list_markets(version: str, **_kwargs):
	return _list_markets(version)


@mobile_route(
	"/marketplace/<version>/market-prices/marketplaces",
	summary="List or search marketplaces (alias for /markets)",
)
def list_marketplaces(version: str, **_kwargs):
	return _list_markets(version)


@mobile_route(
	"/marketplace/<version>/market-prices/markets/nearby",
	summary="Markets near a point, or near a named region, zone or woreda, nearest first",
)
def nearby_markets(version: str, **_kwargs):
	"""The origin is `lat` and `lon`, else the place `region`, `zone` and `woreda` name.

	`radius_km` defaults to OAN Farmer App Settings. A market the boundaries could not place is left out.
	"""
	_check_version(version)
	origin = _origin()
	if not origin:
		frappe.throw(_("Give lat and lon, or a region, zone or woreda"), frappe.ValidationError)
	radius = _float_arg("radius_km", 1, _MAX_RADIUS_KM) or _config().market_nearby_radius_km
	limit = _int_arg("limit", 10, 1, 50)
	nearby = [
		_market_out(market, origin)
		for market in _markets().values()
		if (distance := _distance(origin, market)) is not None and distance <= radius
	]
	nearby.sort(key=lambda market: market["distance_km"])
	return _respond(nearby[:limit], "Nearby marketplaces retrieved successfully")


# -- prices -------------------------------------------------------------------


@mobile_route(
	"/marketplace/<version>/market-prices/summary",
	summary="A commodity's price at a market: each tier's range and midpoint, its change, and its history",
)
def market_price_summary(version: str, **_kwargs):
	"""For `commodity_id` at `marketplace_id`. `history` is oldest first, as many points as the settings say."""
	_check_version(version)
	commodity_id, marketplace_id = _required_id("commodity_id"), _required_id("marketplace_id")
	commodity = _get(COMMODITY, commodity_id, _COMMODITY_FIELDS, _("Commodity"))
	market = _get(MARKET, marketplace_id, _MARKET_FIELDS, _("Marketplace"))
	rows = _price_series(
		_config().market_history_points, commodity=commodity_id, marketplace=marketplace_id
	).get((commodity_id, marketplace_id))
	data = _price_out(commodity, market, rows)
	data["history"] = [
		{"price_date": str(row.price_date), "prices": with_midpoints(_tiers(row))}
		for row in reversed(rows or [])
	]
	message = "Market price retrieved successfully" if rows else "No validated price yet"
	return _respond(data, message)


@mobile_route(
	"/marketplace/<version>/market-prices/board",
	summary="Every commodity with a price at one market, with its change, grouped by subcategory",
)
def price_board(version: str, **_kwargs):
	"""The market screen: for `marketplace_id`, optionally only one `commodity_type` or `subcategory`."""
	_check_version(version)
	marketplace_id = _required_id("marketplace_id")
	market = _get(MARKET, marketplace_id, _MARKET_FIELDS, _("Marketplace"))
	commodities = _commodities()
	wanted = {field: (_arg(field) or "").lower() for field in ("commodity_type", "subcategory")}
	board = [
		_price_out(commodities[commodity_id], market, rows)
		for (commodity_id, _market), rows in _price_series(2, marketplace=marketplace_id).items()
		if commodity_id in commodities
		and all(
			not value or (commodities[commodity_id][field] or "").lower() == value
			for field, value in wanted.items()
		)
	]
	board.sort(key=lambda item: ((item["subcategory"] or "").lower(), item["commodity"].lower()))
	return _respond(board, "Market prices retrieved successfully")


@mobile_route(
	"/marketplace/<version>/market-prices/other-markets",
	summary="A commodity's latest price at every market that has one, nearest first when given a location",
)
def other_markets(version: str, **_kwargs):
	"""For `commodity_id`. The origin is `marketplace_id` (left out of the answer), else `lat` and `lon`,
	else a named place. With an origin, each entry has `distance_km` and `radius_km` may cut the list.
	"""
	_check_version(version)
	commodity_id = _required_id("commodity_id")
	commodity = _get(COMMODITY, commodity_id, _COMMODITY_FIELDS, _("Commodity"))
	markets = _markets(active_only=False)
	origin, home = None, None
	if marketplace_id := _int_arg("marketplace_id", None, 1, 10**9):
		home = _get(MARKET, str(marketplace_id), _MARKET_FIELDS, _("Marketplace"))
		if home.latitude is not None:
			origin = (home.latitude, home.longitude)
	else:
		origin = _origin()
	radius = _float_arg("radius_km", 1, _MAX_RADIUS_KM)
	limit = _int_arg("limit", 10, 1, 50)

	entries = []
	for (_commodity, marketplace), rows in _price_series(2, commodity=commodity_id).items():
		market = markets.get(marketplace)
		if not market or (home and marketplace == home.name):
			continue
		entry = _price_out(commodity, market, rows)
		if origin:
			entry["distance_km"] = _distance(origin, market)
			if radius and (entry["distance_km"] is None or entry["distance_km"] > radius):
				continue
		entries.append(entry)
	# Nearest first; a market with no place, or every market when there is no origin, by name.
	entries.sort(
		key=lambda item: (
			item.get("distance_km") is None,
			item.get("distance_km") or 0,
			item["marketplace"].lower(),
		)
	)
	return _respond(entries[:limit], "Market prices retrieved successfully")
