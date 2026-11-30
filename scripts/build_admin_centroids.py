"""Rebuild api/data/et_admin_centroids.json from openg2p-data's ETH-OAN boundaries.

python scripts/build_admin_centroids.py <dir with region|zone|woreda.geojson>
"""

import json
import sys
from pathlib import Path

OUT = Path(__file__).parent.parent / "oan_farmer_app_service" / "api" / "data" / "et_admin_centroids.json"


def _ring_centroid(ring):
	area = cx = cy = 0.0
	for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
		cross = x0 * y1 - x1 * y0
		area += cross
		cx += (x0 + x1) * cross
		cy += (y0 + y1) * cross
	area /= 2
	if not area:
		return ring[0][0], ring[0][1], 0.0
	return cx / (6 * area), cy / (6 * area), abs(area)


def centroid(geometry):
	"""Area-weighted centroid of a Polygon or MultiPolygon's outer rings, as (lon, lat)."""
	polygons = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
	total = sx = sy = 0.0
	for polygon in polygons:
		x, y, area = _ring_centroid(polygon[0])
		sx, sy, total = sx + x * area, sy + y * area, total + area
	return round(sx / total, 4), round(sy / total, 4)


def main(source: Path):
	out = {}
	for level in ("region", "zone", "woreda"):
		features = json.loads((source / f"{level}.geojson").read_text())["features"]
		out[level] = []
		for feature in features:
			lon, lat = centroid(feature["geometry"])
			props = feature["properties"]
			out[level].append(
				{
					"pcode": props["pcode"],
					"area_name": props["area_name"],
					"parent_pcode": props["parent_pcode"],
					"lon": lon,
					"lat": lat,
				}
			)
	OUT.write_text(json.dumps(out, separators=(",", ":")))


if __name__ == "__main__":
	main(Path(sys.argv[1]))
