"""Copy NMIS market prices into this site, so the market screens read them locally.

NMIS answers one commodity at one market on one date per call, filters nothing by place, serves a
date only when it is an exact collection date, and rate limits bursts. A market screen asked of it
live would cost dozens of calls, so this job walks it slowly instead and the market endpoints
(api/v1/marketplace.py) query what it stored. How often and how hard it calls is set in
OAN Farmer App Settings.

A run:

1. Refreshes the commodity and market lists, and places each market on the map (api/geo.py).
2. Asks for the latest price of the pairs (commodity at market) checked longest ago.
3. For a pair that has prices, asks about each day it has not asked about yet: the days between
   its last check and the new latest price, then the days back to the history window.

It stops when its call budget is spent or NMIS refuses a call, and the next run carries on from
the pair state kept in OAN Market Price Series.
"""

import time
from datetime import date, timedelta

import frappe
from frappe.utils import add_days, get_datetime, getdate, now_datetime, time_diff_in_seconds, today

from oan_farmer_app_service.api import envelope, geo
from oan_farmer_app_service.api.price_summary import TIERS
from oan_farmer_app_service.api.upstream import SETTINGS_DOCTYPE, UpstreamError, audit, call
from oan_farmer_app_service.farmer_app.doctype.oan_market_price.oan_market_price import price_name
from oan_farmer_app_service.farmer_app.doctype.oan_market_price_series.oan_market_price_series import (
	series_name,
)

UPSTREAM = "marketplace"
VERSION = "v1"
COMMODITY = "OAN Market Commodity"
MARKET = "OAN Market"
PRICE = "OAN Market Price"
SERIES = "OAN Market Price Series"
JOB_ID = "oan_market_price_sync"
_LIST_PAGE_SIZE = 100


class _Stop(Exception):
	"""The run's call budget is spent, or NMIS refused or failed a call."""


class _Client:
	"""GETs to NMIS, counted against the run's budget and paced."""

	def __init__(self, budget: int, delay: float):
		self.left = budget
		self.used = 0
		self.delay = delay

	def get(self, path: str, params: list[tuple[str, str]]) -> envelope.Outcome:
		if self.left <= 0:
			raise _Stop("call budget spent")
		if self.used and self.delay:
			time.sleep(self.delay)
		self.left -= 1
		self.used += 1
		try:
			response = call(UPSTREAM, "GET", f"/{VERSION}{path}", None, params=params)
		except UpstreamError as exc:
			audit(UPSTREAM, path, type(exc).__name__, error=exc)
			raise _Stop(type(exc).__name__) from exc
		audit(UPSTREAM, path, response.status, response.latency_ms)
		# Rate limited or down: asking again now only makes it worse.
		if response.status == 429 or response.status >= 500:
			raise _Stop(f"NMIS answered {response.status}")
		return envelope.parse(response)


def run_if_due():
	"""Scheduler hook, every 5 minutes: queue a run once the configured interval has passed."""
	settings = frappe.get_cached_doc(SETTINGS_DOCTYPE)
	config = settings.market_config()
	if not config.market_sync_enabled:
		return
	last_run = settings.market_sync_last_run
	if last_run and time_diff_in_seconds(now_datetime(), last_run) < config.market_sync_interval * 60:
		return
	enqueue()


def enqueue(enqueue_after_commit: bool = False):
	# One run at a time: two would spend the budget twice on the same pairs.
	frappe.enqueue(
		f"{__name__}.sync",
		queue="long",
		job_id=JOB_ID,
		deduplicate=True,
		enqueue_after_commit=enqueue_after_commit,
	)


def sync():
	"""One run. Also `bench --site <site> execute oan_farmer_app_service.market_sync.sync`."""
	config = frappe.get_single(SETTINGS_DOCTYPE).market_config()
	# Not bumping `modified`, or an admin with the form open could not save it.
	frappe.db.set_single_value(
		SETTINGS_DOCTYPE, "market_sync_last_run", now_datetime(), update_modified=False
	)
	# Committed now so the scheduler sees the run started, even while it is still going.
	frappe.db.commit()  # nosemgrep

	client = _Client(config.market_sync_calls_per_run, config.market_sync_call_delay)
	outcome = "complete"
	try:
		_sync_catalog(client)
		_sync_prices(client, getdate(add_days(today(), -config.market_history_days)))
	except _Stop as exc:
		outcome = f"stopped: {exc}"
	frappe.db.delete(PRICE, {"price_date": ("<", add_days(today(), -config.market_retention_days))})
	frappe.db.set_single_value(
		SETTINGS_DOCTYPE,
		"market_sync_status",
		f"{outcome}, {client.used} NMIS calls",
		update_modified=False,
	)
	# A background job, so nothing else commits the outcome.
	frappe.db.commit()  # nosemgrep


def _list_all(client: _Client, path: str) -> list[dict]:
	items = []
	page = 1
	while True:
		outcome = client.get(path, [("page", str(page)), ("limit", str(_LIST_PAGE_SIZE))])
		if not outcome.ok:
			raise _Stop(f"NMIS refused {path}")
		items += outcome.data or []
		if not (outcome.pagination or {}).get("hasNext"):
			return items
		page += 1


def _sync_catalog(client: _Client):
	commodities = _list_all(client, "/market-prices/commodities")
	markets = _list_all(client, "/market-prices/markets")
	# An empty list is more likely an NMIS fault than every market closing at once.
	if not commodities or not markets:
		raise _Stop("NMIS listed no commodities or no markets")

	for item in commodities:
		_upsert(
			COMMODITY,
			str(item["id"]),
			{
				"commodity_id": item["id"],
				"commodity_name": item["name"],
				"commodity_type": item.get("commodity_type"),
				"subcategory": item.get("subcategory"),
				"unit": item.get("unit"),
				"active": 1,
			},
		)
	for item in markets:
		place = geo.locate(item.get("region"), item.get("zone"), item.get("woreda")) or {}
		_upsert(
			MARKET,
			str(item["id"]),
			{
				"marketplace_id": item["id"],
				"market_name": item["name"],
				"region": item.get("region"),
				"zone": item.get("zone"),
				"woreda": item.get("woreda"),
				"latitude": place.get("lat"),
				"longitude": place.get("lon"),
				"location_level": place.get("level"),
				"active": 1,
			},
		)

	commodity_names = {str(item["id"]) for item in commodities}
	market_names = {str(item["id"]) for item in markets}
	# Kept, not deleted: their prices stay readable as history.
	for doctype, listed in ((COMMODITY, commodity_names), (MARKET, market_names)):
		frappe.db.set_value(doctype, {"name": ("not in", list(listed)), "active": 1}, "active", 0)

	known = set(frappe.get_all(SERIES, pluck="name"))
	for commodity in commodity_names:
		for marketplace in market_names:
			if series_name(commodity, marketplace) not in known:
				frappe.get_doc(
					{"doctype": SERIES, "commodity": commodity, "marketplace": marketplace}
				).insert(ignore_permissions=True)
	# The run may stop at any later call; the catalog it refreshed is kept.
	frappe.db.commit()  # nosemgrep


def _sync_prices(client: _Client, history_start: date):
	pairs = frappe.db.sql(
		"""
		select s.name, s.commodity, s.marketplace, s.checked_until, s.backfilled_through
		from `tabOAN Market Price Series` s
		join `tabOAN Market Commodity` c on c.name = s.commodity and c.active = 1
		join `tabOAN Market` m on m.name = s.marketplace and m.active = 1
		order by s.last_checked is not null, s.last_checked
		""",
		as_dict=True,
	)
	for pair in pairs:
		try:
			_sync_pair(client, pair, history_start)
		finally:
			# Whatever was asked before the budget ran out is kept.
			frappe.db.commit()  # nosemgrep


def _sync_pair(client: _Client, pair: frappe._dict, history_start: date):
	params = [("commodity_id", pair.commodity), ("marketplace_id", pair.marketplace)]
	latest = client.get("/market-prices/latest", params)
	frappe.db.set_value(SERIES, pair.name, "last_checked", now_datetime())
	data = latest.data if latest.ok else None
	if not (data and data.get("available") and data.get("price_date")):
		return

	newest = getdate(data["price_date"])
	_store_price(pair, data)
	frappe.db.set_value(SERIES, pair.name, "has_price", 1)

	# `/latest` shows only the newest collection, so the days since the last check are asked one by one.
	if pair.checked_until:
		day = max(getdate(pair.checked_until), history_start - timedelta(days=1)) + timedelta(days=1)
		while day < newest:
			_ask_day(client, pair, params, day)
			frappe.db.set_value(SERIES, pair.name, "checked_until", day)
			day += timedelta(days=1)
	frappe.db.set_value(SERIES, pair.name, "checked_until", newest)

	day = getdate(pair.backfilled_through or newest) - timedelta(days=1)
	while day >= history_start:
		_ask_day(client, pair, params, day)
		frappe.db.set_value(SERIES, pair.name, "backfilled_through", day)
		day -= timedelta(days=1)


def _ask_day(client: _Client, pair: frappe._dict, params: list, day: date):
	outcome = client.get("/market-prices", [*params, ("date", day.isoformat())])
	if outcome.ok and (outcome.data or {}).get("available"):
		_store_price(pair, outcome.data)


def _store_price(pair: frappe._dict, data: dict):
	prices = data.get("prices") or {}
	values = {
		"commodity": pair.commodity,
		"marketplace": pair.marketplace,
		"price_date": data["price_date"],
		"currency": data.get("currency"),
		"validated_at": _naive_datetime(data.get("validated_at")),
	}
	for tier in TIERS:
		price_range = prices.get(tier) or {}
		values[f"{tier}_min"] = price_range.get("min")
		values[f"{tier}_max"] = price_range.get("max")
	_upsert(PRICE, price_name(pair.commodity, pair.marketplace, data["price_date"]), values)


def _naive_datetime(value: str | None):
	"""NMIS's `2026-11-04T11:04:42.000Z`, as the naive UTC datetime a Datetime field stores."""
	return get_datetime(value.rstrip("Z").replace("T", " ")[:19]) if value else None


def _upsert(doctype: str, name: str, values: dict):
	if frappe.db.exists(doctype, name):
		frappe.db.set_value(doctype, name, values)
	else:
		frappe.get_doc({"doctype": doctype, **values}).insert(ignore_permissions=True)
