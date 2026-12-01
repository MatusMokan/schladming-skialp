"""OSM (+ optional GPX) -> routes with elevation, slope, aspect, difficulty -> web/data/*.geojson."""
import datetime
import json
import math
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

import numpy as np

from dem import DEM

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "web" / "data"
STEP_M = 10.0          # sampling along the route
KEEP = 3               # every KEEP-th sample is written out (30 m)
MIN_LEN = {"piste": 150.0, "tour": 500.0}
MIN_BRANCH = 1000.0    # side branches of a tour shorter than this are dropped
# Well-known ski-touring summits shown as goals without a route when OSM has no track for them.
TIPS = ["Steirische Kalkspitze", "Lungauer Kalkspitze", "Schiedeck", "Gasselhöhe", "Rippetegg", "Guschen", "Höchstein",
        "Hochwildstelle", "Hochgolling", "Krahbergzinken", "Pleschnitzzinken", "Kochofen", "Bauleiteck", "Znachspitze",
        "Hoher Dachstein", "Kleiner Gjaidstein", "Sinabell", "Eselstein", "Stoderzinken", "Kampspitze", "Seekarspitze"]
ASPECTS = ["S", "SV", "V", "JV", "J", "JZ", "Z", "SZ"]   # sever, severovychod, ...
PISTE_DIFF = {"novice": "easy", "easy": "easy", "intermediate": "intermediate", "advanced": "advanced",
              "difficult": "advanced", "expert": "advanced", "freeride": "freeride", "extreme": "freeride"}
TOUR_DIFF = {"novice": "t1", "easy": "t1", "intermediate": "t2", "advanced": "t3", "expert": "t4", "extreme": "t4"}
LIFT = {"gondola": "Kabinková lanovka", "cable_car": "Kabínová lanovka", "chair_lift": "Sedačková lanovka",
        "mixed_lift": "Kombinovaná lanovka", "drag_lift": "Vlek", "t-bar": "Vlek (kotva)", "j-bar": "Vlek",
        "platter": "Vlek (tanier)", "rope_tow": "Lanový vlek", "magic_carpet": "Pás"}


def key(pt):
    return (round(pt[0], 6), round(pt[1], 6))


def seg_len(a, b):
    return math.hypot((b[0] - a[0]) * 111320.0 * math.cos(math.radians(a[1])), (b[1] - a[1]) * 110540.0)


def line_len(c):
    return sum(seg_len(c[i], c[i + 1]) for i in range(len(c) - 1))


def chains(lines):
    """Join polylines that share end/inner vertices into the longest simple paths.

    Each connected piece yields its longest path (tree diameter); what is left is processed again,
    so branches and variants come out as separate chains instead of being lost."""
    adj = defaultdict(dict)
    for ln in lines:
        for a, b in zip(ln, ln[1:]):
            ka, kb = key(a), key(b)
            if ka != kb:
                w = seg_len(a, b)
                adj[ka][kb] = w
                adj[kb][ka] = w
    out = []
    while adj:
        start = next(iter(adj))

        def far(src):
            dist, prev, stack = {src: 0.0}, {src: None}, [src]
            while stack:                       # DFS spanning tree: fine for near-linear piste geometry
                u = stack.pop()
                for v, w in adj[u].items():
                    if v not in dist:
                        dist[v], prev[v] = dist[u] + w, u
                        stack.append(v)
            end = max(dist, key=dist.get)
            return end, prev, dist

        a, _, _ = far(start)
        b, prev, dist = far(a)
        path = [b]
        while prev[path[-1]] is not None:
            path.append(prev[path[-1]])
        if len(path) < 2:                      # isolated vertex
            adj.pop(start, None)
            continue
        for u, v in zip(path, path[1:]):
            adj[u].pop(v, None)
            adj[v].pop(u, None)
        for u in list(dist):
            if u in adj and not adj[u]:
                del adj[u]
        out.append([list(p) for p in path])
    return out


def densify(c):
    c = np.asarray(c, float)
    lat0 = c[:, 1].mean()
    d = np.hypot(np.diff(c[:, 0]) * 111320.0 * np.cos(np.radians(lat0)), np.diff(c[:, 1]) * 110540.0)
    cum = np.concatenate([[0], np.cumsum(d)])
    n = max(2, int(np.ceil(cum[-1] / STEP_M)) + 1)
    t = np.linspace(0, cum[-1], n)
    return np.interp(t, cum, c[:, 0]), np.interp(t, cum, c[:, 1]), t


def smooth(e, k=5):
    if len(e) <= k:
        return e.copy()
    return np.convolve(np.pad(e, k // 2, mode="edge"), np.ones(k) / k, mode="valid")


def enns_lat(lon):
    """Approximate latitude of the Enns valley floor: splits Tauern (south) from Dachstein (north)."""
    return 47.40 if lon < 13.69 else 47.395 + (lon - 13.69) * 0.19


def area_of(lon, lat):
    if lat > enns_lat(lon):
        return "Stoderzinken / Gröbming" if lon > 13.76 else "Dachstein / Ramsau"
    if lat < 47.285 and lon < 13.62:
        return "Obertauern / Radstädter Tauern"
    if lon < 13.555:
        return "Forstau / Fageralm"
    if lon < 13.635:
        return "Reiteralm / Preunegg"
    if lon < 13.70:
        return "Hochwurzen / Obertal"
    if lon < 13.765:
        return "Planai / Untertal"
    if lon < 13.86:
        return "Hauser Kaibling / Seewigtal"
    return "Galsterberg / Sölktäler"


class PisteIndex:
    """Grid hash of piste sample points: is a point within ~r metres of a groomed piste?"""

    def __init__(self, cell=0.0005):
        self.cell, self.cells = cell, set()

    def add(self, lon, lat):
        for x, y in zip(lon, lat):
            self.cells.add((int(x / self.cell), int(y / (self.cell * 0.68))))

    def share(self, lon, lat):
        hit = 0
        for x, y in zip(lon, lat):
            i, j = int(x / self.cell), int(y / (self.cell * 0.68))
            hit += any((i + a, j + b) in self.cells for a in (-1, 0, 1) for b in (-1, 0, 1))
        return hit / len(lon)


def build_feature(dem, rid, name, kind, coords, tags, osm, piste_idx=None, src_diff=None):
    lon, lat, dist = densify(coords)
    ele = smooth(dem.sample(lon, lat))
    uphill = kind != "piste"
    if (ele[-1] < ele[0]) == uphill:           # tours run uphill, pistes downhill
        lon, lat, ele = lon[::-1], lat[::-1], ele[::-1]
    d = np.diff(ele)
    up, down = float(d[d > 0].sum()), float(-d[d < 0].sum())
    slope, aspect = dem.slope_aspect(lon, lat)
    slope_s = smooth(slope)
    w = np.clip(slope - 15, 0, None) + 1e-6    # aspect matters where it is steep
    mean_asp = math.degrees(math.atan2((np.sin(np.radians(aspect)) * w).sum(), (np.cos(np.radians(aspect)) * w).sum())) % 360
    length = float(dist[-1])
    smax = float(slope_s.max())

    if kind == "tour" and piste_idx is not None:
        groomed = tags.get("piste:grooming", "") not in ("", "backcountry")
        if groomed or piste_idx.share(lon, lat) > 0.6:
            kind = "tour_piste"
    raw = tags.get("piste:difficulty") or src_diff
    if kind == "piste":
        diff = "freeride" if tags.get("piste:grooming") == "backcountry" else PISTE_DIFF.get(raw, "unknown")
        diff_src = "osm"
    elif kind == "tour_piste":
        diff, diff_src = "tp", "osm"
    elif raw in TOUR_DIFF:
        diff, diff_src = TOUR_DIFF[raw], "osm"
    else:                                      # no usable tag: estimate from the steepest terrain crossed
        diff = "t1" if smax < 30 else "t2" if smax < 35 else "t3" if smax < 40 else "t4"
        diff_src = "odhad"

    gain = up if uphill else down
    hours = None
    if uphill:
        a, b = up / 400.0, length / 4000.0
        hours = round(max(a, b) + min(a, b) / 2, 2)
    idx = np.unique(np.concatenate([np.arange(0, len(lon), KEEP), [len(lon) - 1]]))
    mid = len(lon) // 2
    props = {
        "id": rid, "name": name, "kind": kind, "diff": diff, "diff_src": diff_src,
        "len_km": round(length / 1000, 2), "gain": round(gain), "loss": round(down if uphill else up),
        "ele_min": round(float(ele.min())), "ele_max": round(float(ele.max())),
        "slope_max": round(smax), "slope_avg": round(float(slope.mean())),
        "aspect": ASPECTS[int((mean_asp + 22.5) // 45) % 8], "time_h": hours,
        "area": area_of(lon[mid], lat[mid]), "osm": osm,
        "note": " ".join(f"{lbl}{tags[k]}{end}" for k, lbl, end in (("description", "", "."), ("note", "", "."), ("ascent", "Prevýšenie podľa OSM: ", " m."),
                                                                           ("operator", "Správca: ", ".")) if k in tags) or None,
        "prof": [[round(float(dist[i])), round(float(ele[i])), round(float(slope_s[i]))] for i in idx],
    }
    geom = {"type": "LineString", "coordinates": [[round(float(lon[i]), 6), round(float(lat[i]), 6)] for i in idx]}
    return {"type": "Feature", "properties": props, "geometry": geom}, (lon, lat)


def read_gpx(path):
    root = ET.parse(path).getroot()
    ns = {"g": root.tag.split("}")[0].strip("{")} if "}" in root.tag else {}
    q = (lambda t: f"g:{t}") if ns else (lambda t: t)
    pts = [[float(p.get("lon")), float(p.get("lat"))] for p in root.iterfind(f".//{q('trkpt')}", ns)] \
        or [[float(p.get("lon")), float(p.get("lat"))] for p in root.iterfind(f".//{q('rtept')}", ns)]
    nm = root.find(f".//{q('trk')}/{q('name')}", ns)
    return (nm.text.strip() if nm is not None and nm.text else path.stem.replace("_", " ")), pts


def main():
    els = json.loads((ROOT / "cache" / "osm.json").read_text())["elements"]
    dem = DEM()
    ways = {e["id"]: e for e in els if e["type"] == "way"}
    rels = [e for e in els if e["type"] == "relation"]
    geom = lambda w: [[p["lon"], p["lat"]] for p in w["geometry"]]
    feats, rid = [], 0

    # ---- downhill pistes: ways grouped by (name, difficulty); relation name is a fallback for unnamed ways
    rel_name = {}
    for r in rels:
        if r["tags"].get("piste:type") == "downhill" and r["tags"].get("name"):
            for m in r["members"]:
                if m["type"] == "way":
                    rel_name[m["ref"]] = r["tags"]
    groups = defaultdict(list)
    for w in ways.values():
        t = w["tags"]
        if t.get("piste:type") != "downhill" or t.get("area") == "yes" or "geometry" not in w:
            continue
        rt = rel_name.get(w["id"], {})
        name = t.get("name") or t.get("piste:name") or rt.get("name") or (f"Zjazdovka {t['ref']}" if t.get("ref") else "")
        if t.get("ref") and name and not name.startswith("Zjazdovka") and t["ref"] not in name:
            name = f"{t['ref']} {name}"
        diff = t.get("piste:difficulty") or rt.get("piste:difficulty")
        groups[(name, diff, t.get("piste:grooming") == "backcountry")].append(w)
    piste_idx = PisteIndex()
    for (name, diff, bc), ws in sorted(groups.items(), key=lambda kv: str(kv[0])):
        tags = dict(ws[0]["tags"])
        if diff:
            tags["piste:difficulty"] = diff
        for c in chains([geom(w) for w in ws]):
            if line_len(c) < MIN_LEN["piste"]:
                continue
            rid += 1
            f, (lon, lat) = build_feature(dem, rid, name or "Zjazdovka bez názvu", "piste", c, tags,
                                          f"https://www.openstreetmap.org/way/{ws[0]['id']}")
            feats.append(f)
            if not bc and diff != "freeride":
                piste_idx.add(lon, lat)

    # ---- ski tours: relations first (main line, then variants), then ways outside any tour relation
    in_rel = set()
    tours = []   # (name, tags, lines, osm url)
    for r in rels:
        if r["tags"].get("piste:type") != "skitour":
            continue
        main_l, var_l = [], []
        for m in r["members"]:
            if m["type"] != "way" or "geometry" not in m:
                continue
            in_rel.add(m["ref"])
            (var_l if m["role"] in ("variant", "alternative") else main_l).append([[p["lon"], p["lat"]] for p in m["geometry"]])
        name = r["tags"].get("name") or ""
        url = f"https://www.openstreetmap.org/relation/{r['id']}"
        tours.append((name, r["tags"], main_l, url))
        if var_l:
            tours.append((f"{name} – variant" if name else "", r["tags"], var_l, url))
    loose = defaultdict(list)
    for w in ways.values():
        t = w["tags"]
        if t.get("piste:type") == "skitour" and w["id"] not in in_rel and "geometry" in w:
            loose[(t.get("name") or t.get("piste:name") or "", t.get("piste:difficulty"))].append(w)
    for (name, diff), ws in loose.items():
        tours.append((name, ws[0]["tags"], [geom(w) for w in ws], f"https://www.openstreetmap.org/way/{ws[0]['id']}"))
    for g in sorted((ROOT / "gpx").glob("*.gpx")):
        name, pts = read_gpx(g)
        if len(pts) > 1:
            tours.append((name, {"note": f"vlastná trasa z {g.name}"}, [pts], f"https://www.openstreetmap.org/#map=14/{pts[0][1]}/{pts[0][0]}"))

    peaks = [(e["lon"], e["lat"], e["tags"]["name"], e["tags"].get("ele")) for e in els
             if e["type"] == "node" and e.get("tags", {}).get("natural") in ("peak", "saddle") and e["tags"].get("name")]
    places = [(e["lon"], e["lat"], e["tags"]["name"]) for e in els if e["type"] == "node" and "place" in e.get("tags", {})]

    def nearest(pts, lon, lat, lim):
        best = min(pts, key=lambda p: seg_len((lon, lat), p), default=None)
        return best if best and seg_len((lon, lat), best) < lim else None

    starts = []
    for name, tags, lines, url in tours:
        cs = chains(lines)
        for n, c in enumerate(sorted(cs, key=line_len, reverse=True)):
            if line_len(c) < (MIN_BRANCH if n else MIN_LEN["tour"]):
                continue
            rid += 1
            f, _ = build_feature(dem, rid, name or "?", "tour", c, tags, url, piste_idx)
            p, co = f["properties"], f["geometry"]["coordinates"]
            top, low = nearest(peaks, *co[-1], 400), nearest(places, *co[0], 2500)
            if not name:                       # unnamed in OSM: describe by where it goes
                p["name"] = "Skialpová trasa" + (f" – {top[2]}" if top else "") + (f" (od {low[2]})" if low else "")
            elif n > 0:
                p["name"] = f"{name} – úsek {n + 1}" + (f" ({top[2]})" if top else "")
            feats.append(f)
            starts.append(co[0])

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "routes.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False, separators=(",", ":")))

    # ---- lifts
    lifts = []
    for w in ways.values():
        t = w["tags"]
        if t.get("aerialway") in LIFT and "geometry" in w:
            lifts.append({"type": "Feature", "properties": {"t": "lift", "name": t.get("name") or LIFT[t["aerialway"]], "info": LIFT[t["aerialway"]]},
                          "geometry": {"type": "LineString", "coordinates": [[round(x, 6), round(y, 6)] for x, y in geom(w)]}})
    (OUT / "lifts.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": lifts}, ensure_ascii=False, separators=(",", ":")))

    # ---- huts and the parkings that actually serve a tour start
    def centre(e):
        if e["type"] == "node":
            return e["lon"], e["lat"]
        if "bounds" in e:
            b = e["bounds"]
            return (b["minlon"] + b["maxlon"]) / 2, (b["minlat"] + b["maxlat"]) / 2
        return None

    pois = []
    for e in els:
        t, c = e.get("tags", {}), centre(e)
        if not c:
            continue
        if t.get("tourism") in ("alpine_hut", "wilderness_hut") and t.get("name"):
            info = ", ".join(x for x in [f"{t['ele']} m n. m." if t.get("ele") else "", "bez obsluhy" if t["tourism"] == "wilderness_hut" else "",
                                           f"zima: {t['winter_room']}" if t.get("winter_room") else ""] if x)
            pois.append({"type": "Feature", "properties": {"t": "hut", "name": t["name"], "info": info}, "geometry": {"type": "Point", "coordinates": [round(c[0], 6), round(c[1], 6)]}})
        elif t.get("amenity") == "parking" and t.get("access") not in ("private", "no", "customers") and any(seg_len(c, s) < 400 for s in starts):
            info = ", ".join(x for x in ["platené" if t.get("fee") == "yes" else "zadarmo" if t.get("fee") == "no" else "", f"{t['capacity']} miest" if t.get("capacity") else ""] if x)
            pois.append({"type": "Feature", "properties": {"t": "parking", "name": t.get("name") or "Parkovisko", "info": info}, "geometry": {"type": "Point", "coordinates": [round(c[0], 6), round(c[1], 6)]}})
    tops = [f["geometry"]["coordinates"][-1] for f in feats if f["properties"]["kind"] != "piste"]
    for lon, lat, name, ele in peaks:
        if name in TIPS and not any(seg_len((lon, lat), t) < 500 for t in tops):
            pois.append({"type": "Feature", "properties": {"t": "tip", "name": name, "info": f"{ele} m n. m." if ele else ""},
                         "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]}})
    (OUT / "pois.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": pois}, ensure_ascii=False, separators=(",", ":")))

    kinds = defaultdict(int)
    for f in feats:
        kinds[f["properties"]["kind"]] += 1
    meta = {"built": datetime.date.fromtimestamp((ROOT / "cache" / "osm.json").stat().st_mtime).strftime("%d.%m.%Y"),
            "bbox_label": "Schladming, Schladminger Tauern, Dachstein", "counts": dict(kinds)}
    (OUT / "meta.json").write_text(json.dumps(meta, ensure_ascii=False))
    print(dict(kinds), "| lifts", len(lifts), "| pois", len(pois), "| km", round(sum(f["properties"]["len_km"] for f in feats)))
    for f in sorted((f for f in feats if f["properties"]["kind"] != "piste"), key=lambda f: -f["properties"]["gain"]):
        p = f["properties"]
        print(f"  {p['kind']:10} {p['diff']:3} {p['diff_src']:5} +{p['gain']:5} m {p['len_km']:5} km  max {p['slope_max']:2}°  {p['aspect']:2}  {p['area']:32} {p['name']}")


if __name__ == "__main__":
    main()
