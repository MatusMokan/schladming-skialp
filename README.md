# Schladming Skialp – 3D mapa trás

Interaktívna 3D mapa a dashboard zjazdoviek a skialpových trás: Schladming (4-Berge Skischaukel),
Schladminger Tauern, Dachstein/Ramsau, okrajovo Obertauern.

## Spustenie

```bash
python3 -m http.server 8765 --directory web
```

a otvor http://localhost:8765. Stránka potrebuje internet (mapové dlaždice, bulletin, počasie).

## Obnova dát

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/fetch_osm.py --force   # OSM cez Overpass (môže trvať minúty)
.venv/bin/python scripts/build_routes.py        # výšky, sklon, expozícia, náročnosť -> web/data/
.venv/bin/python scripts/build_site.py          # kópia do docs/ (na hosting)
```

## Vlastné trasy (GPX)

Vo voľnom teréne je v OpenStreetMap pre túto oblasť málo trás. Stiahni si GPX túry
(napr. zo svojho účtu na Alpenvereinaktiv, Bergfex, Strava), vlož ho do `gpx/` a spusti
`build_routes.py` – trasa dostane profil, sklon, expozíciu aj odhad náročnosti.

## Ako sa počíta

- **Výšky a sklon**: AWS Terrain Tiles (pre Rakúsko z DGM 10 m), vzorkovanie po 10 m.
  „Max. sklon“ je sklon terénu v mieste trasy (priemer cez ~50 m), nie stúpanie stopy.
- **Náročnosť túr**: z OSM `piste:difficulty`; ak chýba, odhad podľa max. sklonu
  (< 30° ľahká, < 35° stredná, < 40° ťažká, inak veľmi ťažká) – v detaile označené „odhad“.
- **Čas výstupu**: 400 výšk. m/h a 4 km/h (väčšia hodnota + polovica menšej).
- **Vrstva sklonu**: počíta sa v prehliadači z tých istých výškových dlaždíc.

Údaje sú orientačné a nenahrádzajú lavínový bulletin (lawine-steiermark.at) ani posúdenie v teréne.

Zdroje: © OpenStreetMap prispievatelia (ODbL), basemap.at, AWS Terrain Tiles, LWD Steiermark, Open-Meteo.
