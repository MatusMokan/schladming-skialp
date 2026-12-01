"""Elevation sampling from keyless AWS Terrarium tiles (same source the 3D map uses)."""
import io
import math
from pathlib import Path

import numpy as np
import requests
from PIL import Image

CACHE = Path(__file__).resolve().parents[1] / "cache" / "terrarium"
URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"


class DEM:
    def __init__(self, zoom=13):
        self.z, self.n, self.tiles = zoom, 2 ** zoom, {}

    def _tile(self, x, y):
        if (x, y) not in self.tiles:
            f = CACHE / str(self.z) / str(x) / f"{y}.png"
            if not f.exists():
                f.parent.mkdir(parents=True, exist_ok=True)
                r = requests.get(URL.format(z=self.z, x=x, y=y), timeout=60)
                r.raise_for_status()
                f.write_bytes(r.content)
            a = np.asarray(Image.open(io.BytesIO(f.read_bytes())).convert("RGB"), dtype=np.float64)
            self.tiles[(x, y)] = a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
        return self.tiles[(x, y)]

    def _px(self, gx, gy):
        """Elevation at integer global pixel coordinates (arrays)."""
        out = np.empty(gx.shape)
        tx, ty = gx // 256, gy // 256
        for x, y in set(zip(tx.tolist(), ty.tolist())):
            m = (tx == x) & (ty == y)
            out[m] = self._tile(x, y)[gy[m] - y * 256, gx[m] - x * 256]
        return out

    def sample(self, lon, lat):
        """Bilinear elevation (m) for lon/lat arrays."""
        lon, lat = np.asarray(lon, float), np.asarray(lat, float)
        fx = (lon + 180) / 360 * self.n * 256 - 0.5
        s = np.sin(np.radians(lat))
        fy = (0.5 - np.log((1 + s) / (1 - s)) / (4 * math.pi)) * self.n * 256 - 0.5
        x0, y0 = np.floor(fx).astype(int), np.floor(fy).astype(int)
        dx, dy = fx - x0, fy - y0
        return ((self._px(x0, y0) * (1 - dx) + self._px(x0 + 1, y0) * dx) * (1 - dy)
                + (self._px(x0, y0 + 1) * (1 - dx) + self._px(x0 + 1, y0 + 1) * dx) * dy)

    def slope_aspect(self, lon, lat, d=15.0):
        """Terrain slope (deg) and downhill aspect (deg from north) by central differences over 2*d metres."""
        lon, lat = np.asarray(lon, float), np.asarray(lat, float)
        dlat = d / 110540.0
        dlon = d / (111320.0 * np.cos(np.radians(lat)))
        gx = (self.sample(lon + dlon, lat) - self.sample(lon - dlon, lat)) / (2 * d)   # east
        gy = (self.sample(lon, lat + dlat) - self.sample(lon, lat - dlat)) / (2 * d)   # north
        slope = np.degrees(np.arctan(np.hypot(gx, gy)))
        aspect = (np.degrees(np.arctan2(-gx, -gy)) + 360) % 360
        return slope, aspect
