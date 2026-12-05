"""街の地図データを取得して data/<街>/ に保存する。街の範囲は tools/cities.py。

  python tools/osm_fetch.py                    # 新居浜 (取得済みならキャッシュを使う)
  python tools/osm_fetch.py --city takamatsu   # 高松
  python tools/osm_fetch.py --city handai      # 箕面市小野原〜阪大吹田キャンパス
  python tools/osm_fetch.py --force            # 取り直す

取得するもの:
  osm.json        OpenStreetMap (Overpass API)。(c) OpenStreetMap contributors, ODbL
  dem/z_x_y.png   国土地理院 標高タイル (dem_png)。遠景の山に使う

外部に送るのは緯度経度の範囲とタイル番号だけ。
"""
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cities  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CITY, CFG = cities.selected()
OUT = os.path.join(ROOT, "data", CITY)

# 歩ける範囲 (南, 西, 北, 東)
BBOX = CFG["bbox"]
# 遠景の山に使う標高の範囲 (南, 西, 北, 東) とズーム
DEM_BBOX = CFG["dem_bbox"]
DEM_ZOOM = 12
TERRAIN_ZOOM = 14

OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
UA = "town-scene-builder/1.0"


def http(url, data=None, timeout=180):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def osm_query(bbox=None):
    """Overpass API に送る問い合わせ (ブラウザ版の web/gen_worker.js もこれを呼んで同じ問い合わせを使う)"""
    s, w, n, e = bbox or BBOX
    bb = f"{s},{w},{n},{e}"
    return f"""[out:json][timeout:170];
(
  way["building"]({bb});
  relation["building"]({bb});
  way["highway"]({bb});
  way["railway"]({bb});
  way["waterway"]({bb});
  way["natural"]({bb});
  relation["natural"="water"]({bb});
  way["landuse"]({bb});
  relation["landuse"]({bb});
  relation["leisure"]({bb});
  relation["amenity"]({bb});
  way["leisure"]({bb});
  way["amenity"]({bb});
  way["man_made"]({bb});
  way["barrier"]({bb});
  node["name"]({bb});
  node["man_made"]({bb});
  node["highway"="traffic_signals"]({bb});
  node["natural"="tree"]({bb});
);
out body;
>;
out skel qt;
"""


def fetch_osm(force):
    path = os.path.join(OUT, "osm.json")
    if os.path.exists(path) and not force:
        print("osm.json: cached")
        return
    query = osm_query()
    body = urllib.parse.urlencode({"data": query}).encode()
    last = None
    for attempt in range(3):  # 混んでいると 502 / 504 が返るので、間を空けて全ミラーをやり直す
        for url in OVERPASS:
            try:
                print("fetching", url)
                raw = http(url, body)
                js = json.loads(raw)
                if not js.get("elements"):
                    raise RuntimeError("empty result")
                if "remark" in js:  # 時間切れなどで途中までしか返っていない
                    raise RuntimeError(js["remark"][:120])
                with open(path, "wb") as f:
                    f.write(raw)
                print(f"osm.json: {len(raw) / 1e6:.1f} MB, {len(js['elements'])} elements")
                return
            except Exception as ex:  # 次のミラーを試す
                print("  failed:", ex)
                last = ex
        time.sleep(20 * (attempt + 1))
    raise SystemExit(f"Overpass から取得できませんでした: {last}")


def tile_xy(lat, lon, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def fetch_dem(force, bbox=None, zoom=None, sub="dem"):
    DEM_BBOX_, DEM_ZOOM_ = bbox or DEM_BBOX, zoom or DEM_ZOOM
    d = os.path.join(OUT, sub)
    os.makedirs(d, exist_ok=True)
    s, w, n, e = DEM_BBOX_
    x0, y0 = tile_xy(n, w, DEM_ZOOM_)
    x1, y1 = tile_xy(s, e, DEM_ZOOM_)
    got = 0
    for x in range(int(x0), int(x1) + 1):
        for y in range(int(y0), int(y1) + 1):
            path = os.path.join(d, f"{DEM_ZOOM_}_{x}_{y}.png")
            if os.path.exists(path) and not force:
                got += 1
                continue
            url = f"https://cyberjapandata.gsi.go.jp/xyz/dem_png/{DEM_ZOOM_}/{x}/{y}.png"
            try:
                raw = http(url, timeout=60)
                with open(path, "wb") as f:
                    f.write(raw)
                got += 1
            except Exception as ex:  # 海だけのタイルは存在しない (404)
                print(f"  dem {x},{y}: {ex}")
            time.sleep(0.15)
    print(f"{sub}: {got} tiles in {d}")


def fetch_fgd(force):
    """基盤地図情報 (建物の外周線 BldL など)。ズーム 18 の GeoJSON タイルを範囲ぶん集めて 1 ファイルにまとめる。"""
    path = os.path.join(OUT, "fgd.json")
    if os.path.exists(path) and not force:
        print("fgd.json: cached")
        return
    from concurrent.futures import ThreadPoolExecutor
    z = 18
    s, w, n, e = BBOX
    x0, y0 = tile_xy(n, w, z)
    x1, y1 = tile_xy(s, e, z)
    tiles = [(x, y) for x in range(int(x0), int(x1) + 1) for y in range(int(y0), int(y1) + 1)]
    print(f"fgd: {len(tiles)} tiles ...")

    def one(t):
        url = f"https://cyberjapandata.gsi.go.jp/xyz/experimental_fgd/{z}/{t[0]}/{t[1]}.geojson"
        for attempt in range(3):
            try:
                return json.loads(http(url, timeout=60)).get("features", [])
            except urllib.error.HTTPError as ex:
                if ex.code == 404:  # 何も無いタイル (海など)
                    return []
            except Exception:
                pass
            time.sleep(1 + attempt)
        print("  failed", t)
        return None

    feats, failed = [], 0
    keep = {"BldL", "WL", "Cstline", "RailCL"}
    with ThreadPoolExecutor(4) as ex:
        for fs in ex.map(one, tiles):
            if fs is None:
                failed += 1
                continue
            for f in fs:
                p = f.get("properties", {})
                if p.get("class") not in keep or f["geometry"]["type"] != "LineString":
                    continue
                feats.append({"fid": p.get("fid", ""), "class": p["class"], "type": p.get("type", ""),
                              "pts": [[round(c[0], 7), round(c[1], 7)] for c in f["geometry"]["coordinates"]]})
    if failed:
        raise SystemExit(f"fgd: {failed} タイルの取得に失敗しました。もう一度実行してください")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(feats, f, ensure_ascii=False, separators=(",", ":"))
    print(f"fgd.json: {len(feats)} features")


if __name__ == "__main__":
    import urllib.error
    force = "--force" in sys.argv
    os.makedirs(OUT, exist_ok=True)
    print(f"{CITY}: {CFG['title']} → {OUT}")
    fetch_osm(force)
    fetch_dem(force)
    # 歩ける範囲の地面の高さ (10 m メッシュ相当、ズーム 14)
    fetch_dem(force, (BBOX[0] - 0.003, BBOX[1] - 0.003, BBOX[2] + 0.003, BBOX[3] + 0.003), TERRAIN_ZOOM, "dem14")
    fetch_fgd(force)
