import sys

CITIES = {}


def at_config(lat, lon, size=2000.0, title=None):
    """緯度経度を中心にした一辺 size [m] の正方形の街の設定 (地図で場所を選んで作る街。ブラウザ版の「街を作る」が使う)"""
    import math
    kn = 6378137.0 * math.pi / 180
    kx = math.cos(math.radians(lat)) * kn
    dn, dx = size / 2 / kn, size / 2 / kx
    return {
        "title": title or f"{lat:.4f}, {lon:.4f}",
        "bbox": (lat - dn, lon - dx, lat + dn, lon + dx),
        "dem_bbox": (lat - 0.11, lon - 0.15, lat + 0.11, lon + 0.15),
        "landmarks": "blank_landmarks",
        "spawn": (lat, lon),
    }


def selected():
    """コマンドラインの --city NAME (無ければ niihama) → (名前, 設定)。
    --at LAT,LON [--size M] [--name NAME] なら、その場所を中心にした街 (既定の名前は custom)"""
    if "--at" in sys.argv:
        lat, lon = (float(v) for v in sys.argv[sys.argv.index("--at") + 1].split(","))
        size = float(sys.argv[sys.argv.index("--size") + 1]) if "--size" in sys.argv else 2000.0
        name = sys.argv[sys.argv.index("--name") + 1] if "--name" in sys.argv else "custom"
        return name, at_config(lat, lon, size)
    name = "niihama"
    if "--city" in sys.argv:
        i = sys.argv.index("--city")
        if i + 1 >= len(sys.argv):
            raise SystemExit("--city の後に街の名前が必要です: " + ", ".join(CITIES))
        name = sys.argv[i + 1]
    if name not in CITIES:
        raise SystemExit(f"知らない街です: {name} (使えるのは {', '.join(CITIES)})")
    return name, CITIES[name]
