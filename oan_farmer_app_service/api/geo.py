"""Place Ethiopian markets and farmers on a map from administrative names.

NMIS markets carry region, zone and woreda names but no coordinates. `data/et_admin_centroids.json`
holds the centroid of every region, zone and woreda polygon in openg2p-data's ETH-OAN boundaries
(regenerate it with `scripts/build_admin_centroids.py`). A market is placed at the centroid of its
woreda, else of its zone, else of its region: the finest level that matches by name.
"""

import json
import math
import re
from functools import cache
from pathlib import Path

_DATA = Path(__file__).parent / "data" / "et_admin_centroids.json"
_EARTH_RADIUS_KM = 6371.0088
# Words that differ between NMIS spellings and the boundary names but name nothing.
_NOISE = re.compile(r"\b(zone|special|woreda|town|city|sub|regional|state)\b|\(.*?\)")


# Spellings the boundary names and NMIS disagree on, applied to the normalized name.
_SPELLINGS = {"wollega": "wellega", "gurage": "guraghe", "illubabor": "iluababora", "wollo": "wello"}
# A zone named for the whole region would swallow any longer name that contains it.
_TOO_BROAD = {"oromia"}


def normalize(name: str | None) -> str:
	key = re.sub(r"[^a-z0-9]+", "", _NOISE.sub("", (name or "").lower()))
	for spelling, canonical in _SPELLINGS.items():
		key = key.replace(spelling, canonical)
	return key


@cache
def _index() -> dict:
	areas = json.loads(_DATA.read_text())
	return {
		"region": {normalize(item["area_name"]): item for item in areas["region"]},
		"zone": {normalize(item["area_name"]): item for item in areas["zone"]},
		# A woreda name repeats across zones, so it is only looked up under its zone.
		"woreda": {(item["parent_pcode"], normalize(item["area_name"])): item for item in areas["woreda"]},
		"woreda_by_name": _unique_by_name(areas["woreda"]),
	}


def _unique_by_name(items: list[dict]) -> dict:
	"""Items whose normalized name no other item shares."""
	seen: dict[str, list[dict]] = {}
	for item in items:
		seen.setdefault(normalize(item["area_name"]), []).append(item)
	return {key: found[0] for key, found in seen.items() if len(found) == 1}


def _lookup(level: str, name: str | None) -> dict | None:
	key = normalize(name)
	if not key:
		return None
	table = _index()[level]
	if key in table:
		return table[key]
	# "Gamo Gofa" for "Gamo", "East Gurage" for "East Guraghe": accept a name inside the other.
	for candidate, item in table.items():
		if (
			_TOO_BROAD.isdisjoint((key, candidate))
			and len(key) >= 4
			and len(candidate) >= 4
			and (key in candidate or candidate in key)
		):
			return item
	return None


def locate(region: str | None = None, zone: str | None = None, woreda: str | None = None) -> dict | None:
	"""`{lat, lon, level}` at the finest administrative level named, or None when none matches."""
	index = _index()
	zone_item = _lookup("zone", zone)
	if zone_item and (woreda_key := normalize(woreda)):
		found = index["woreda"].get((zone_item["pcode"], woreda_key))
		if found:
			return {"lat": found["lat"], "lon": found["lon"], "level": "woreda"}
	if zone_item:
		return {"lat": zone_item["lat"], "lon": zone_item["lon"], "level": "zone"}
	# The zone is missing from the boundaries (a newer one, such as Sidama) or misspelled:
	# a woreda name that is unique country-wide still places the market.
	if found := index["woreda_by_name"].get(normalize(woreda)):
		return {"lat": found["lat"], "lon": found["lon"], "level": "woreda"}
	if region_item := _lookup("region", region):
		return {"lat": region_item["lat"], "lon": region_item["lon"], "level": "region"}
	return None


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
	"""Great-circle distance by the haversine formula."""
	phi1, phi2 = math.radians(lat1), math.radians(lat2)
	a = (
		math.sin((phi2 - phi1) / 2) ** 2
		+ math.cos(phi1) * math.cos(phi2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
	)
	return 2 * _EARTH_RADIUS_KM * math.asin(math.sqrt(a))
