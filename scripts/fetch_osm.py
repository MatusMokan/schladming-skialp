"""Download pistes, ski-tour routes, lifts, huts, parkings and peaks from OSM (Overpass)."""
import json
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "cache"
# south, west, north, east: 4-Berge Skischaukel, Schladminger Tauern, Dachstein/Ramsau
BBOX = (47.20, 13.48, 47.52, 13.98)
ENDPOINTS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
             "https://overpass.kumi.systems/api/interpreter", "https://maps.mail.ru/osm/tools/overpass/api/interpreter"]

QUERY = """
[out:json][timeout:240][bbox:{s},{w},{n},{e}];
(
  way["piste:type"~"^(downhill|skitour)$"];
  relation["piste:type"~"^(downhill|skitour)$"];
  relation["route"~"^(ski|piste)$"];
  way["aerialway"];
  nwr["tourism"~"^(alpine_hut|wilderness_hut)$"];
  nwr["amenity"="parking"];
  node["natural"~"^(peak|saddle)$"]["name"];
  node["place"~"^(town|village|hamlet)$"]["name"];
);
out body geom qt;
"""


def main(force=False):
    CACHE.mkdir(exist_ok=True)
    out = CACHE / "osm.json"
    if out.exists() and not force:
        print(f"cache hit: {out}")
        return
    q = QUERY.format(s=BBOX[0], w=BBOX[1], n=BBOX[2], e=BBOX[3])
    err = None
    for url in ENDPOINTS:  # the main instance is often at capacity
        try:
            r = requests.post(url, data={"data": q}, timeout=300,
                              headers={"User-Agent": "skitour-map-builder/1.0"})
            r.raise_for_status()
            data = r.json()
            if data.get("elements"):
                out.write_text(json.dumps(data))
                print(f"{len(data['elements'])} elements from {url}")
                return
            err = data.get("remark", "empty result")
        except Exception as e:  # try the next mirror
            err = e
        print(f"  {url}: {err}", file=sys.stderr)
    raise SystemExit(f"Overpass API nedostupne na vsetkych zrkadlach: {err}")


if __name__ == "__main__":
    main(force="--force" in sys.argv)
