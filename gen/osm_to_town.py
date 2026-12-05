"""data/<街>/ の地図データを、散策プログラム用の scenes/<街>.town に変換する。街の一覧は tools/cities.py。

  python tools/osm_fetch.py   [--city takamatsu]
  python tools/osm_to_town.py [--city takamatsu] [--map out/map.png]

座標: 範囲の中心が原点の局所メートル座標。ファイルには x (東) と z (= -北) を書く。y が上。
多角形の頂点は上から見て反時計回り。書式は src/explore/town.h の読み込み側を参照。

  建物の輪郭   国土地理院 基盤地図情報 (BldL)。OSM の建物は名前・種類・階数の補強と、基盤地図に無い建物の追加に使う
  道路・鉄道・川・公園・地名   OpenStreetMap
  海           OSM の海岸線から多角形を組み立てる
  山           国土地理院 標高タイル
"""
import importlib
import json
import math
import os
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geom2d as g  # noqa: E402
from osm_fetch import BBOX, DEM_BBOX, DEM_ZOOM, TERRAIN_ZOOM, OUT as DATA, ROOT, CITY, CFG, tile_xy  # noqa: E402

lm = importlib.import_module(CFG["landmarks"])  # 施設名の上書き表と追加部品 (街ごと)

R_EARTH = 6378137.0
S, W, N, E = BBOX
LAT0, LON0 = (S + N) / 2, (W + E) / 2
KX = math.cos(math.radians(LAT0)) * R_EARTH * math.pi / 180
KN = R_EARTH * math.pi / 180
HX, HN = (E - W) / 2 * KX, (N - S) / 2 * KN  # 歩ける範囲の半分の大きさ


def xy(lat, lon):
    return ((lon - LON0) * KX, (lat - LAT0) * KN)


def rnd(key, salt=""):
    """ID から決まる [0,1) の乱数 (実行のたびに同じ)。"""
    return (zlib.crc32(f"{key}/{salt}".encode()) & 0xFFFFFF) / 0x1000000


def pick(seq, key, salt):
    return seq[int(rnd(key, salt) * len(seq)) % len(seq)]


def inside(p, margin=0.0):
    return abs(p[0]) <= HX + margin and abs(p[1]) <= HN + margin


def hexcol(c):
    return "%02x%02x%02x" % tuple(max(0, min(255, int(round(v * 255)))) for v in c)


def fnum(v):
    s = "%.2f" % v
    return s.rstrip("0").rstrip(".") if "." in s else s


def fpts(p):
    return " ".join(f"{fnum(q[0])} {fnum(-q[1])}" for q in p)


def clip_polyline(p, m):
    """折れ線を範囲 (±(HX+m), ±(HN+m)) の中の部分に切り分ける。"""
    x0, x1, y0, y1 = -HX - m, HX + m, -HN - m, HN + m
    out, cur = [], []
    for i in range(len(p) - 1):
        a, b = p[i], p[i + 1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        t0, t1 = 0.0, 1.0
        ok = True
        for pp, qq in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
            if abs(pp) < 1e-12:
                if qq < 0:
                    ok = False
                    break
            else:
                t = qq / pp
                if pp < 0:
                    t0 = max(t0, t)
                else:
                    t1 = min(t1, t)
        if not ok or t0 > t1:
            if len(cur) > 1:
                out.append(cur)
            cur = []
            continue
        pa = (a[0] + dx * t0, a[1] + dy * t0)
        pb = (a[0] + dx * t1, a[1] + dy * t1)
        if not cur or t0 > 0:
            if len(cur) > 1:
                out.append(cur)
            cur = [pa]
        cur.append(pb)
        if t1 < 1:
            out.append(cur)
            cur = []
    if len(cur) > 1:
        out.append(cur)
    return out


# ---------------------------------------------------------------- 読み込み
def load_osm():
    js = json.load(open(os.path.join(DATA, "osm.json"), encoding="utf-8"))
    nodes, ways, rels, tagged_nodes = {}, {}, [], []
    for e in js["elements"]:
        if e["type"] == "node":
            nodes[e["id"]] = xy(e["lat"], e["lon"])
            if e.get("tags"):
                tagged_nodes.append(e)
        elif e["type"] == "way":
            ways[e["id"]] = e
        else:
            rels.append(e)
    return nodes, ways, rels, tagged_nodes


def way_pts(w, nodes):
    return [nodes[i] for i in w["nodes"] if i in nodes]


def stitch(pieces, tol=0.3):
    """タイル境界で切れた外周線の断片を端点でつないで輪にする。"""
    def d(a, b):
        return math.hypot(a[0] - b[0], a[1] - b[1])

    rings, rest = [], []
    for p in pieces:
        if len(p) >= 4 and d(p[0], p[-1]) < 0.05:
            rings.append(p[:-1])
        elif len(p) >= 2:
            rest.append(list(p))
    while rest:
        cur = rest.pop()
        grew = True
        while grew and not (len(cur) >= 4 and d(cur[0], cur[-1]) < tol):
            grew = False
            for i, q in enumerate(rest):
                if d(cur[-1], q[0]) < tol:
                    cur = cur + q[1:]
                elif d(cur[-1], q[-1]) < tol:
                    cur = cur + q[::-1][1:]
                elif d(cur[0], q[-1]) < tol:
                    cur = q + cur[1:]
                elif d(cur[0], q[0]) < tol:
                    cur = q[::-1] + cur[1:]
                else:
                    continue
                del rest[i]
                grew = True
                break
        if len(cur) >= 3:
            rings.append(cur)
    return rings


FGD_TYPES = {"普通建物": 0, "堅ろう建物": 1, "普通無壁舎": 2, "堅ろう無壁舎": 2}


def load_fgd_buildings():
    feats = json.load(open(os.path.join(DATA, "fgd.json"), encoding="utf-8"))
    by = {}
    for f in feats:
        if f["class"] != "BldL":
            continue
        by.setdefault(f["fid"], [FGD_TYPES.get(f["type"], 0), []])[1].append([xy(c[1], c[0]) for c in f["pts"]])
    out = []
    for fid, (ft, pieces) in by.items():
        rings = [r for r in (g.clean_ring(r) for r in stitch(pieces)) if r]
        rings.sort(key=lambda r: -g.area(r))
        kept = []
        for r in rings:
            c = g.centroid(r)
            if any(g.point_in_poly(c, k) for k in kept):
                continue  # 中庭 (穴) は無視
            kept.append(r)
        for i, r in enumerate(kept):
            out.append({"id": fid + (f"#{i}" if i else ""), "poly": r, "ft": ft, "tags": {}})
    return out


# ---------------------------------------------------------------- 建物
WALL_HOUSE = [(0.93, 0.91, 0.86), (0.88, 0.85, 0.78), (0.80, 0.78, 0.72), (0.95, 0.94, 0.92), (0.78, 0.72, 0.62),
              (0.70, 0.66, 0.60), (0.86, 0.80, 0.70), (0.60, 0.54, 0.48), (0.90, 0.88, 0.80), (0.83, 0.86, 0.84),
              (0.55, 0.50, 0.46), (0.92, 0.87, 0.78)]
ROOF_HOUSE = [(0.25, 0.26, 0.28), (0.30, 0.31, 0.33), (0.45, 0.46, 0.48), (0.35, 0.22, 0.16), (0.18, 0.22, 0.30),
              (0.50, 0.24, 0.18), (0.26, 0.33, 0.30), (0.22, 0.22, 0.24), (0.38, 0.30, 0.26)]
WALL_RC = [(0.85, 0.85, 0.83), (0.92, 0.90, 0.85), (0.75, 0.76, 0.78), (0.80, 0.74, 0.66), (0.88, 0.82, 0.76),
           (0.70, 0.62, 0.55), (0.93, 0.93, 0.93), (0.66, 0.70, 0.74)]
WALL_IND = [(0.70, 0.74, 0.76), (0.80, 0.80, 0.75), (0.62, 0.68, 0.66), (0.76, 0.72, 0.64), (0.58, 0.64, 0.70)]
ROOF_IND = [(0.50, 0.56, 0.60), (0.60, 0.42, 0.36), (0.42, 0.50, 0.46), (0.58, 0.58, 0.56), (0.36, 0.44, 0.56)]
CANOPY = [(0.72, 0.74, 0.76), (0.55, 0.62, 0.70), (0.80, 0.80, 0.76), (0.60, 0.60, 0.62), (0.50, 0.56, 0.52)]

# 種類 (シェーダの窓の描き方): 0 住宅, 1 ビル, 2 屋根だけ, 3 工場・倉庫, 4 店舗, 5 窓なし (社寺など)
RC_TAGS = {"apartments", "dormitory", "hotel", "office", "hospital", "school", "college", "university", "civic",
           "public", "government", "commercial", "kindergarten", "train_station"}
IND_TAGS = {"industrial", "warehouse", "garages", "garage", "farm_auxiliary", "greenhouse", "service", "shed", "hangar"}
SHOP_TAGS = {"retail", "supermarket", "kiosk"}


def classify(b):
    t = b["tags"]
    A = g.area(b["poly"])
    bt = t.get("building", "")
    key = b["id"]
    r = rnd(key, "h")
    name = t.get("name", "")
    over = lm.building_override(name)
    lv = None
    try:
        lv = float(t.get("building:levels", ""))
    except ValueError:
        pass
    hgt = None
    try:
        hgt = float(str(t.get("height", "")).replace("m", ""))
    except ValueError:
        pass

    if b["ft"] == 2 or bt in ("roof", "carport"):
        kind = 2
    elif t.get("amenity") == "place_of_worship" or bt in ("temple", "shrine", "church"):
        kind = 5
    elif bt in SHOP_TAGS or t.get("shop") or t.get("amenity") in ("restaurant", "fast_food", "cafe", "bank", "pharmacy", "fuel"):
        kind = 4
    elif bt in IND_TAGS or t.get("man_made") == "works" or t.get("_industrial"):
        kind = 3
    elif b["ft"] == 1 or bt in RC_TAGS or (lv and lv >= 3):
        kind = 1
    elif A > 450:
        kind = 3  # 大きな普通建物は倉庫・工場・店舗
    else:
        kind = 0

    if kind == 2:
        h = 2.5 + 0.5 * r if A < 150 else 4.2 + 1.6 * r
    elif kind == 0:
        if A < 25:
            h = 2.5 + 0.5 * r
        elif A < 48:
            h = 3.1 + 0.6 * r
        else:
            h = 5.6 + 0.8 * r if rnd(key, "st") < 0.8 else 3.2 + 0.6 * r
    elif kind == 1:
        if lv is None:
            if bt in ("school", "college", "university", "kindergarten"):
                lv = 3 + int(r * 2)
            elif A < 120:
                lv = 3 + int(r * 2)
            elif A < 600:
                lv = 3 + int(r * 4)
            else:
                lv = 3 + int(r * 3)
        h = lv * 3.3 + 1.0
    elif kind == 3:
        h = (4.5 + 2.5 * r) if A < 450 else (6.5 + 4.5 * r)
    elif kind == 4:
        h = 4.5 + 1.5 * r if A < 1500 else 8 + 4 * r
    else:
        h = 5.0 + 2.0 * r
    if lv is not None and kind != 1:
        h = lv * 3.2 + 0.8
    if hgt:
        h = hgt
    if over and over.get("height"):
        h = over["height"]

    if kind == 0:
        wall, roof = pick(WALL_HOUSE, key, "w"), pick(ROOF_HOUSE, key, "r")
    elif kind == 1:
        wall, roof = pick(WALL_RC, key, "w"), (0.52, 0.52, 0.51)
    elif kind == 2:
        wall = roof = pick(CANOPY, key, "w")
    elif kind == 3:
        wall, roof = pick(WALL_IND, key, "w"), pick(ROOF_IND, key, "r")
    elif kind == 4:
        wall, roof = pick(WALL_RC, key, "w"), (0.55, 0.55, 0.56)
    else:
        wall, roof = (0.80, 0.74, 0.62), (0.22, 0.26, 0.26)
    if over:
        wall = over.get("wall", wall)
        roof = over.get("roof", roof)
        kind = over.get("kind", kind)

    # 屋根: 長方形に近い木造は切妻、社寺は大きめの切妻、他は陸屋根
    gable = None
    if kind in (0, 5) and A >= 25 and not (over and over.get("flat")):
        c, u, hl, hw = g.min_rect(b["poly"])
        fill = A / max(1e-6, 4 * hl * hw)
        if fill > 0.72 and hw > 1.2 and hl / hw < 4.5:
            ridge = min(2.6, 0.42 * hw + 0.5) if kind == 0 else 0.7 * hw + 0.8
            gable = (c, u, hl, hw, ridge)
            if kind == 0:
                h = max(2.3, h - ridge * 0.55)
    return kind, h, wall, roof, gable


def roof_tris(poly):
    tris = g.triangulate(poly)
    A = g.area(poly)
    T = sum(abs(g.cross(poly[a], poly[b], poly[c])) / 2 for a, b, c in tris)
    if not tris or abs(T - A) > 0.02 * A + 0.05:
        h = g.convex_hull_idx(poly)
        tris = [(h[0], h[i], h[i + 1]) for i in range(1, len(h) - 1)]
    return tris


def collision_pieces(poly, tris):
    hull = g.convex_hull_idx(poly)
    ha = g.area([poly[i] for i in hull])
    if ha <= 0:
        return []
    if g.area(poly) / ha > 0.9:
        return [hull]
    out = []
    for pc in g.convex_pieces(poly, tris):
        pts = [poly[i] for i in pc]
        if g.area(pts) < 1.5:
            continue
        h = g.convex_hull_idx(pts)
        if len(h) >= 3:
            out.append([pc[i] for i in h])
    return out


def build_buildings(nodes, ways, rels, log):
    blds = load_fgd_buildings()
    n_fgd = len(blds)
    blds = [b for b in blds if inside(g.centroid(b["poly"])) and g.area(b["poly"]) >= 6]
    cell = 60.0
    grid = {}
    for i, b in enumerate(blds):
        c = g.centroid(b["poly"])
        b["c"] = c
        grid.setdefault((int(c[0] // cell), int(c[1] // cell)), []).append(i)

    osm = []
    for w in ways.values():
        t = w.get("tags", {})
        if "building" in t:
            osm.append((f"w{w['id']}", way_pts(w, nodes), t))
    for r in rels:
        t = r.get("tags", {})
        if "building" in t:
            for m in r.get("members", []):
                if m["type"] == "way" and m.get("role") != "inner" and m["ref"] in ways:
                    osm.append((f"r{r['id']}_{m['ref']}", way_pts(ways[m["ref"]], nodes), t))
    added = matched = 0
    for oid, pts, t in osm:
        poly = g.clean_ring(pts)
        if not poly or not inside(g.centroid(poly)):
            continue
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        hits = []
        for cx in range(int(min(xs) // cell) - 1, int(max(xs) // cell) + 2):
            for cy in range(int(min(ys) // cell) - 1, int(max(ys) // cell) + 2):
                for i in grid.get((cx, cy), []):
                    b = blds[i]
                    if g.point_in_poly(b["c"], poly) or g.point_in_poly(g.centroid(poly), b["poly"]):
                        hits.append(i)
        if hits:
            matched += 1
            big = max(hits, key=lambda i: g.area(blds[i]["poly"]))
            for i in hits:
                tt = dict(t)
                if i != big:
                    tt.pop("name", None)
                if blds[i]["ft"] == 2:
                    tt.pop("building", None)  # 屋根だけの部分は屋根のまま
                blds[i]["tags"].update(tt)
        elif g.area(poly) >= 6:
            added += 1
            ft = 1 if t.get("building") in RC_TAGS else (2 if t.get("building") == "roof" else 0)
            blds.append({"id": oid, "poly": poly, "ft": ft, "tags": dict(t), "c": g.centroid(poly)})
    log(f"建物: 基盤地図 {n_fgd} 件のうち範囲内 {len(blds) - added} 棟、OSM と対応 {matched} 棟、OSM のみ {added} 棟")
    return blds


# ---------------------------------------------------------------- 道路・鉄道・水
ROAD_CLASS = {"motorway": 0, "trunk": 0, "primary": 0, "motorway_link": 0, "trunk_link": 0, "primary_link": 0,
              "secondary": 1, "secondary_link": 1, "tertiary": 2, "tertiary_link": 2,
              "unclassified": 3, "residential": 3, "living_street": 3, "road": 3,
              "service": 4, "track": 4,
              "footway": 5, "path": 5, "pedestrian": 5, "steps": 5, "cycleway": 5}
ROAD_WIDTH = {0: 13.0, 1: 10.5, 2: 8.0, 3: 5.0, 4: 3.4, 5: 2.0}


def road_width(t, cls):
    try:
        return max(1.2, min(30.0, float(str(t.get("width", "")).replace("m", ""))))
    except ValueError:
        pass
    try:
        return max(ROAD_WIDTH[cls], float(t.get("lanes", "")) * 3.25 + 1.5)
    except ValueError:
        pass
    hw = t["highway"]
    if hw == "pedestrian":
        return 6.0
    if hw == "unclassified":
        return 6.0
    if hw == "residential":
        return 4.6
    return ROAD_WIDTH[cls]


def tok(name):
    return name.replace(" ", "_").replace("　", "_") if name else "-"


def chain_parts(parts):
    """[種別, 幅, flags, 折れ線, 名前] のうち、端点が一致して種別と幅が同じものをつないで返す。"""
    parts = [list(p) for p in parts]
    out = []
    while parts:
        cur = parts.pop()
        grew = True
        while grew:
            grew = False
            for i, q in enumerate(parts):
                if q[0] != cur[0] or abs(q[1] - cur[1]) > 2.5:
                    continue
                a, b = cur[3], q[3]
                if a[-1] == b[0]:
                    cur[3] = a + b[1:]
                elif a[-1] == b[-1]:
                    cur[3] = a + b[::-1][1:]
                elif a[0] == b[-1]:
                    cur[3] = b + a[1:]
                elif a[0] == b[0]:
                    cur[3] = b[::-1] + a[1:]
                else:
                    continue
                cur[4] = cur[4] or q[4]
                del parts[i]
                grew = True
                break
        out.append(cur)
    return out


# ---------------------------------------------------------------- 面
def area_type(t):
    if t.get("building"):
        return None
    if t.get("leisure") == "swimming_pool":
        return 11
    if t.get("natural") == "water" or t.get("landuse") in ("basin", "reservoir") or t.get("waterway") == "riverbank":
        return 0
    if t.get("leisure") in ("park", "garden", "playground") or t.get("landuse") in ("grass", "recreation_ground", "village_green", "religious") or t.get("natural") in ("grassland", "heath", "scrub"):
        return 1
    if t.get("landuse") in ("farmland", "orchard", "meadow", "allotments", "farmyard"):
        return 2
    if t.get("natural") == "wood" or t.get("landuse") == "forest":
        return 3
    if t.get("amenity") == "parking":
        return 4
    if t.get("leisure") in ("pitch", "track"):
        return 5
    if t.get("landuse") in ("industrial", "railway", "port"):
        return 6
    if t.get("amenity") in ("school", "college", "kindergarten", "university") or t.get("landuse") == "education":
        return 8
    if t.get("railway") == "platform" or t.get("public_transport") == "platform":
        return 9
    if t.get("landuse") == "cemetery" or t.get("amenity") == "grave_yard":
        return 10
    return None


def sea_polygons(ways, nodes, log):
    """OSM の海岸線 (進行方向の右が海) を範囲の枠で閉じて、海の多角形を作る。"""
    segs = [way_pts(w, nodes) for w in ways.values() if w.get("tags", {}).get("natural") == "coastline"]
    segs = [s for s in segs if len(s) >= 2]
    # 端点が同じものをつなぐ
    chains = []
    while segs:
        cur = segs.pop()
        grew = True
        while grew:
            grew = False
            for i, q in enumerate(segs):
                if q[0] == cur[-1]:
                    cur = cur + q[1:]
                elif q[-1] == cur[0]:
                    cur = q + cur[1:]
                else:
                    continue
                del segs[i]
                grew = True
                break
        chains.append(cur)
    m = 40.0
    # OSM の海岸線が範囲の中で途切れていることがある (河口など)。終点の近く (100 m 以内) に別の線の始点があればつなぐ
    bridged = 0
    grew = True
    while grew:
        grew = False
        for i, a in enumerate(chains):
            if a[0] == a[-1] or not inside(a[-1], m):
                continue
            best, bd = None, 100.0
            for j, b in enumerate(chains):
                d = math.hypot(b[0][0] - a[-1][0], b[0][1] - a[-1][1])
                if j != i and b[0] != b[-1] and d < bd:
                    best, bd = j, d
            if best is not None:
                chains[i] = a + chains[best]
                del chains[best]
                bridged += 1
                grew = True
                break
    if bridged:
        log(f"海: 海岸線の切れ目を {bridged} か所つないだ")
    X, Y = HX + m, HN + m
    polys = []
    pieces = []
    for c in chains:
        if c[0] == c[-1] and all(inside(p, m) for p in c):
            polys.append(("island", c[:-1]))
            continue
        pieces += clip_polyline(c, m)

    def perim(p):
        """枠の上の点を、左上から時計回りの周長パラメータにする。"""
        x, y = p
        e = 1e-6
        if abs(y - Y) < e:
            return x + X
        if abs(x - X) < e:
            return 2 * X + (Y - y)
        if abs(y + Y) < e:
            return 2 * X + 2 * Y + (X - x)
        if abs(x + X) < e:
            return 4 * X + 2 * Y + (y + Y)
        return None

    corners = [(0.0, (-X, Y)), (2 * X, (X, Y)), (2 * X + 2 * Y, (X, -Y)), (4 * X + 2 * Y, (-X, -Y))]
    total = 4 * X + 4 * Y
    pieces = [p for p in pieces if perim(p[0]) is not None and perim(p[-1]) is not None]
    used = [False] * len(pieces)
    sea = []
    for s in range(len(pieces)):
        if used[s]:
            continue
        ring = []
        i = s
        while not used[i]:
            used[i] = True
            ring += pieces[i]
            t_out = perim(pieces[i][-1])
            # 時計回りに進んで最初に出会う「入口」を探す (海は進行方向の右 = 時計回りの輪)
            best, bd = None, None
            for j in range(len(pieces)):
                d = (perim(pieces[j][0]) - t_out) % total
                if bd is None or d < bd:
                    best, bd = j, d
            # 途中で通る枠の角を、進んだ順に足す
            mids = sorted(((ct - t_out) % total, cp) for ct, cp in corners)
            ring += [cp for d, cp in mids if 0 < d < bd]
            i = best
        sea.append(ring)
    out = []
    for ring in sea:
        r = g.clean_ring(ring[::-1], tol=0.3)  # 時計回り → 反時計回り
        if r:
            out.append(r)
    log(f"海: 海岸線 {len(chains)} 本 → 多角形 {len(out)} 個 ({sum(g.area(r) for r in out) / 1e6:.2f} km2)")
    return out


# ---------------------------------------------------------------- 山 (標高)
def load_dem(log):
    try:
        from PIL import Image
    except ImportError:
        log("山: PIL が無いので省略")
        return None
    s, w, n, e = DEM_BBOX
    step = 150.0
    x0, n0 = xy(s, w)
    x1, n1 = xy(n, e)
    nx, nn = int((x1 - x0) / step) + 1, int((n1 - n0) / step) + 1
    tiles = {}

    def sample(lat, lon):
        tx, ty = tile_xy(lat, lon, DEM_ZOOM)
        key = (int(tx), int(ty))
        if key not in tiles:
            path = os.path.join(DATA, "dem", f"{DEM_ZOOM}_{key[0]}_{key[1]}.png")
            tiles[key] = Image.open(path).convert("RGB").load() if os.path.exists(path) else None
        px = tiles[key]
        if px is None:
            return None
        r, gg, b = px[min(255, int((tx - key[0]) * 256)), min(255, int((ty - key[1]) * 256))]
        v = r * 65536 + gg * 256 + b
        if v == 8388608:
            return None
        return (v if v < 8388608 else v - 16777216) * 0.01

    rows = []
    for j in range(nn):
        row = []
        for i in range(nx):
            lat, lon = LAT0 + (n0 + j * step) / KN, LON0 + (x0 + i * step) / KX
            h = sample(lat, lon)
            row.append(-1 if h is None else max(0, int(round(h))))
        rows.append(row)
    log(f"山: 標高格子 {nx}x{nn} ({step:.0f} m 間隔)、最高 {max(max(r) for r in rows)} m")
    return {"x0": x0, "n0": n0, "step": step, "nx": nx, "nn": nn, "rows": rows}


def load_terrain(sea, log):
    """歩ける範囲の地面の高さ (20 m 格子、cm 単位)。海とその縁は 0 にして、海岸線の形を面データに任せる。"""
    from PIL import Image, ImageDraw
    step, m = 20.0, 60.0
    x0, n0 = -HX - m, -HN - m
    nx, nn = int((2 * HX + 2 * m) / step) + 2, int((2 * HN + 2 * m) / step) + 2
    tiles = {}

    def sample(lat, lon):
        tx, ty = tile_xy(lat, lon, TERRAIN_ZOOM)
        key = (int(tx), int(ty))
        if key not in tiles:
            path = os.path.join(DATA, "dem14", f"{TERRAIN_ZOOM}_{key[0]}_{key[1]}.png")
            tiles[key] = Image.open(path).convert("RGB").load() if os.path.exists(path) else None
        px = tiles[key]
        if px is None:
            return None
        # 双線形補間 (タイルの端は最近傍)
        fx, fy = (tx - key[0]) * 256 - 0.5, (ty - key[1]) * 256 - 0.5
        ix, iy = max(0, min(254, int(fx))), max(0, min(254, int(fy)))
        ax, ay = max(0.0, min(1.0, fx - ix)), max(0.0, min(1.0, fy - iy))
        acc = wsum = 0.0
        for dx, dy, wgt in ((0, 0, (1 - ax) * (1 - ay)), (1, 0, ax * (1 - ay)), (0, 1, (1 - ax) * ay), (1, 1, ax * ay)):
            r, gg, b = px[ix + dx, iy + dy]
            v = r * 65536 + gg * 256 + b
            if v == 8388608:
                continue
            acc += (v if v < 8388608 else v - 16777216) * 0.01 * wgt
            wsum += wgt
        return acc / wsum if wsum > 0.2 else None

    H = [[0.0] * nx for _ in range(nn)]
    for j in range(nn):
        for i in range(nx):
            h = sample(LAT0 + (n0 + j * step) / KN, LON0 + (x0 + i * step) / KX)
            H[j][i] = max(0.0, h) if h is not None else 0.0
    # 軽くならす (等高線由来の段差を消す)
    for _ in range(2):
        S2 = [row[:] for row in H]
        for j in range(1, nn - 1):
            for i in range(1, nx - 1):
                S2[j][i] = (H[j][i] * 4 + H[j - 1][i] + H[j + 1][i] + H[j][i - 1] + H[j][i + 1]) / 8
        H = S2
    # 海 (と 1 マス外側) は 0
    mask = Image.new("L", (nx, nn), 0)
    d = ImageDraw.Draw(mask)
    for poly in sea:
        d.polygon([((q[0] - x0) / step, (q[1] - n0) / step) for q in poly], fill=255)
    mp = mask.load()
    for j in range(nn):
        for i in range(nx):
            if any(mp[min(nx - 1, max(0, i + a)), min(nn - 1, max(0, j + b))] for a in (-1, 0, 1) for b in (-1, 0, 1)):
                H[j][i] = 0.0
    log(f"地面の高さ: 格子 {nx}x{nn} ({step:.0f} m 間隔)、0〜{max(max(r) for r in H):.0f} m")
    return {"x0": x0, "n0": n0, "step": step, "nx": nx, "nn": nn, "rows": H}


def signals(tagged_nodes, nodes, ways, log):
    """信号機: OSM の信号ノードごとに、そこへ入ってくる道 1 本につき 1 基 (交差点の向こう側・左の角に立てる)。"""
    through = {}
    for w in ways.values():
        t = w.get("tags", {})
        if ROAD_CLASS.get(t.get("highway"), 9) > 3:
            continue
        ns = w["nodes"]
        for k, nid in enumerate(ns):
            for kk in (k - 1, k + 1):
                if 0 <= kk < len(ns) and ns[kk] in nodes and nid in nodes:
                    through.setdefault(nid, []).append((nodes[ns[kk]], road_width(t, ROAD_CLASS[t["highway"]]), t.get("oneway") == "yes" and kk > k))
    out, placed = [], []
    for e in tagged_nodes:
        if e["tags"].get("highway") != "traffic_signals" or e["id"] not in through:
            continue
        p = nodes[e["id"]]
        if not inside(p, -8):
            continue
        arms = []
        for q, wd, leaving_only in through[e["id"]]:
            dx, dy = q[0] - p[0], q[1] - p[1]
            l = math.hypot(dx, dy)
            if l > 0.5:
                arms.append((dx / l, dy / l, wd, leaving_only))
        if not arms:
            continue
        ax0 = math.atan2(arms[0][1], arms[0][0])
        reach = max(a[2] for a in arms) / 2 + 2.0
        for dx, dy, wd, leaving_only in arms:
            if leaving_only:
                continue  # 一方通行の出口側からは車が来ない
            tx, ty = -dx, -dy  # 交差点へ向かう進行方向
            lx, ly = -ty, tx   # 進行方向の左
            q = (p[0] + tx * reach + lx * (wd / 2 + 0.9), p[1] + ty * reach + ly * (wd / 2 + 0.9))
            if any(math.hypot(q[0] - r[0], q[1] - r[1]) < 4 for r in placed):
                continue
            placed.append(q)
            da = abs((math.atan2(dy, dx) - ax0 + math.pi / 2) % math.pi - math.pi / 2)
            phase = 0 if da < math.pi / 4 else 0.5
            out.append(f"sg {fnum(q[0])} {fnum(-q[1])} {fnum(math.degrees(math.atan2(ty, tx)))} {fnum(min(6.0, wd * 0.45 + 0.9))} {phase}" + (" " + tok(e["tags"]["name"]) if e["tags"].get("name") else ""))
    log(f"信号機: {len(out)} 基")
    return out


# ---------------------------------------------------------------- 本体
def main():
    map_path = None
    if "--map" in sys.argv:
        map_path = sys.argv[sys.argv.index("--map") + 1]
    report = []

    def log(s):
        report.append(s)
        print(s)

    nodes, ways, rels, tagged_nodes = load_osm()
    L = []
    L.append("town 1")
    L.append("# source: (c) OpenStreetMap contributors (ODbL) / GSI Japan fundamental geospatial data and elevation tiles")
    L.append(f"origin {LAT0:.6f} {LON0:.6f}")
    L.append(f"bounds {fnum(-HX)} {fnum(-HN)} {fnum(HX)} {fnum(HN)}")
    if CFG.get("spawn"):  # 開始位置 (無ければ読み込み側が駅前にする)
        sp = xy(*CFG["spawn"])
        L.append(f"spawn {fnum(sp[0])} {fnum(-sp[1])}")

    # 工場用地の中の建物は工場扱いにする
    ind_polys = [g.clean_ring(way_pts(w, nodes)) for w in ways.values() if w.get("tags", {}).get("landuse") == "industrial"]
    ind_polys = [p for p in ind_polys if p]

    # ---- 建物
    blds = build_buildings(nodes, ways, rels, log)
    stats = {}
    ncol = 0
    out_blds = []
    for b in blds:
        if not b["tags"].get("building") and b["ft"] != 2 and any(g.point_in_poly(b["c"], p) for p in ind_polys):
            b["tags"]["_industrial"] = 1
        kind, h, wall, roof, gable = classify(b)
        poly = b["poly"]
        tris = roof_tris(poly)
        if not tris:
            continue
        cvx = [] if kind == 2 else collision_pieces(poly, tris)
        ncol += len(cvx)
        stats[kind] = stats.get(kind, 0) + 1
        s = [f"b {kind} {fnum(h)} {hexcol(wall)} {hexcol(roof)} {len(poly)} {fpts(poly)}",
             f"{len(tris)} " + " ".join(f"{a} {b_} {c}" for a, b_, c in tris),
             f"{len(cvx)}" + "".join(f" {len(c)} " + " ".join(map(str, c)) for c in cvx)]
        if gable:
            c, u, hl, hw, ridge = gable
            s.append(f"g {fnum(c[0])} {fnum(-c[1])} {u[0]:.4f} {-u[1]:.4f} {fnum(hl)} {fnum(hw)} {fnum(ridge)}")
        L.append(" ".join(s))
        out_blds.append((b, kind, h))
    names = ["住宅", "ビル", "屋根のみ", "工場・倉庫", "店舗", "社寺"]
    log("建物の内訳: " + "、".join(f"{names[k]} {v}" for k, v in sorted(stats.items())) + f" / 衝突用の凸角柱 {ncol} 個")

    # ---- 道路
    roads = []
    road_line = []      # roads[i] を書いた L の行番号 (歩道橋の階段に差し替えるため)
    bridge_parts = []
    total_len = 0.0
    for w in ways.values():
        t = w.get("tags", {})
        hw = t.get("highway")
        if hw not in ROAD_CLASS or t.get("area") == "yes" or t.get("tunnel") in ("yes", "building_passage"):
            continue
        cls = ROAD_CLASS[hw]
        wd = road_width(t, cls)
        flags = (1 if t.get("bridge") not in (None, "no") else 0) | (2 if t.get("covered") == "yes" else 0) | (4 if hw == "steps" else 0) | (8 if t.get("oneway") == "yes" else 0)
        for seg in clip_polyline(way_pts(w, nodes), 30):
            if g.polyline_length(seg) < 0.5:
                continue
            total_len += g.polyline_length(seg)
            if flags & 1:
                bridge_parts.append([cls, wd, flags, seg, t.get("name", "")])
                continue
            roads.append((cls, wd, flags, seg, t.get("name", "")))
            road_line.append(len(L))
            L.append(f"r {cls} {fnum(wd)} {flags} {tok(t.get('name', ''))} {len(seg)} {fpts(seg)}")
    # 橋: OSM では途中で分かれていることがあるので、端がつながる区間を 1 本にまとめる (両端の地面の高さを結んで架けるため)
    # 歩道橋: 歩行者用の橋のうち、川ではなく道路や線路をまたぐもの。両端の地面を結ぶと地面に寝てしまうので、
    # 5.5 m 持ち上げ、端につながる階段・通路をそこへ上る坂にする。坂が無い端は橋の端 12 m を坂にする
    def seg_cross(a, b, c, d):
        def o(p, q, r):
            return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0

    def crosses(seg, lines):
        for ln in lines:
            for i in range(len(seg) - 1):
                for j in range(len(ln) - 1):
                    if seg_cross(seg[i], seg[i + 1], ln[j], ln[j + 1]):
                        return True
        return False

    def cut(seg, d):
        """折れ線を先頭から d [m] の所で 2 つに分ける。"""
        acc = 0.0
        for i in range(len(seg) - 1):
            l = math.dist(seg[i], seg[i + 1])
            if acc + l >= d:
                t = (d - acc) / l if l > 0 else 0
                m = (seg[i][0] + (seg[i + 1][0] - seg[i][0]) * t, seg[i][1] + (seg[i + 1][1] - seg[i][1]) * t)
                return seg[:i + 1] + [m], [m] + seg[i + 1:]
            acc += l
        return seg, [seg[-1]]

    car_lines = [r[3] for r in roads if r[0] <= 4]
    rail_lines = [way_pts(w, nodes) for w in ways.values() if w.get("tags", {}).get("railway") in ("rail", "light_rail")]
    water_lines = [way_pts(w, nodes) for w in ways.values() if w.get("tags", {}).get("waterway") in ("river", "stream", "canal")]
    FB_H = 5.5
    nfb = 0
    used_ramp = set()
    for cls, wd, flags, seg, name in chain_parts(bridge_parts):
        footbridge = cls == 5 and (crosses(seg, car_lines) or crosses(seg, rail_lines)) and not crosses(seg, water_lines)
        if not footbridge:
            roads.append((cls, wd, flags, seg, name))
            L.append(f"r {cls} {fnum(wd)} {flags} {tok(name)} {len(seg)} {fpts(seg)}")
            continue
        nfb += 1
        span = seg
        for end in (0, 1):
            pt = span[0] if end == 0 else span[-1]
            ramp = None
            for i, r in enumerate(roads):
                if i >= len(road_line) or i in used_ramp or r[0] != 5 or not (9 <= g.polyline_length(r[3]) <= 60):  # 短すぎると急すぎて上れない
                    continue
                if r[3][0] == pt or r[3][-1] == pt:
                    ramp = i
                    break
            if ramp is not None:   # つながる階段・通路を坂にする (地面の側 → 橋の側)
                used_ramp.add(ramp)
                rs = roads[ramp][3] if roads[ramp][3][-1] == pt else roads[ramp][3][::-1]
                L[road_line[ramp]] = f"fb {fnum(max(wd, 2.0))} 0 {FB_H} {len(rs)} {fpts(rs)}"
            else:   # 橋の端 12 m (短い橋なら全長の 35%) を坂にする
                if end == 0:
                    a, span = cut(span, min(12.0, g.polyline_length(span) * 0.35))
                    L.append(f"fb {fnum(max(wd, 2.0))} 0 {FB_H} {len(a)} {fpts(a)}")
                else:
                    span, b = cut(span, g.polyline_length(span) - min(12.0, g.polyline_length(span) * 0.54))
                    L.append(f"fb {fnum(max(wd, 2.0))} {FB_H} 0 {len(b)} {fpts(b)}")
        L.append(f"fb {fnum(max(wd, 2.0))} {FB_H} {FB_H} {len(span)} {fpts(span)}")
    log(f"歩道橋: {nfb} 本 (坂にした階段・通路 {len(used_ramp)} 本)")
    log(f"橋: {len(chain_parts(bridge_parts))} 本 (道路)")
    log(f"道路: {len(roads)} 本、延長 {total_len / 1000:.1f} km")

    # ---- 鉄道・川
    nrail = 0
    rail_bridges = []
    for w in ways.values():
        t = w.get("tags", {})
        if t.get("railway") in ("rail", "light_rail") and t.get("tunnel") != "yes":
            for seg in clip_polyline(way_pts(w, nodes), 30):
                if t.get("bridge") not in (None, "no"):
                    rail_bridges.append([0, 0, 0, seg, ""])
                    continue
                L.append(f"t {len(seg)} {fpts(seg)}")
                nrail += 1
        ww = t.get("waterway")
        if ww in ("river", "stream", "canal", "drain", "ditch") and t.get("tunnel") not in ("yes", "culvert"):
            try:
                wd = float(str(t.get("width", "")).replace("m", ""))
            except ValueError:
                wd = {"river": 9.0, "canal": 5.0, "stream": 2.6, "drain": 1.6, "ditch": 1.2}[ww]
            wd = lm.RIVER_WIDTH.get(t.get("name", ""), wd)
            for seg in clip_polyline(way_pts(w, nodes), 30):
                L.append(f"w {fnum(wd)} {tok(t.get('name', ''))} {len(seg)} {fpts(seg)}")
    for _, _, _, seg, _ in chain_parts(rail_bridges):
        L.append(f"tbr {len(seg)} {fpts(seg)}")
    log(f"線路: {nrail} 本、鉄橋 {len(chain_parts(rail_bridges))} 本")

    # ---- 面 (水・公園・田畑・駐車場など)
    areas = []

    def add_area(typ, pts, name=""):
        m = 30
        p = g.clip_polygon_rect(pts, -HX - m, -HN - m, HX + m, HN + m)
        p = g.clean_ring(p, tol=0.05) if p else None
        if not p:
            return
        tris = g.triangulate(p)
        if not tris:
            return
        areas.append((typ, p, name))
        L.append(f"a {typ} {tok(name)} {len(p)} {fpts(p)} {len(tris)} " + " ".join(f"{a} {b} {c}" for a, b, c in tris))

    for w in ways.values():
        t = w.get("tags", {})
        typ = area_type(t)
        if typ is None or len(w["nodes"]) < 4 or w["nodes"][0] != w["nodes"][-1]:
            continue
        add_area(typ, way_pts(w, nodes), t.get("name", ""))
    for r in rels:
        t = r.get("tags", {})
        typ = area_type(t)
        if typ is None:
            continue
        open_ways = []   # 閉じていない外周 (大きな川などは複数の線をつないで 1 周になる)
        for m in r.get("members", []):
            if m["type"] == "way" and m.get("role") != "inner" and m["ref"] in ways:
                wn = ways[m["ref"]]["nodes"]
                if len(wn) >= 4 and wn[0] == wn[-1]:
                    add_area(typ, way_pts(ways[m["ref"]], nodes), t.get("name", ""))
                elif len(wn) >= 2 and wn[0] != wn[-1]:
                    open_ways.append(list(wn))
        while open_ways:
            cur = open_ways.pop()
            grew = True
            while grew and cur[0] != cur[-1]:
                grew = False
                for i, q in enumerate(open_ways):
                    if q[0] == cur[-1]:
                        cur = cur + q[1:]
                    elif q[-1] == cur[-1]:
                        cur = cur + q[-2::-1]
                    else:
                        continue
                    del open_ways[i]
                    grew = True
                    break
            if cur[0] == cur[-1] and len(cur) >= 4 and all(n in nodes for n in cur):
                add_area(typ, way_pts({"nodes": cur}, nodes), t.get("name", ""))
    sea = sea_polygons(ways, nodes, log)
    for p in sea:
        tris = g.triangulate(p)
        areas.append((7, p, ""))
        L.append(f"a 7 - {len(p)} {fpts(p)} {len(tris)} " + " ".join(f"{a} {b} {c}" for a, b, c in tris))
    an = ["水面", "公園・草地", "田畑", "林", "駐車場", "運動場", "工場用地", "海", "学校", "ホーム", "墓地", "プール"]
    cnt = {}
    for typ, _, _ in areas:
        cnt[typ] = cnt.get(typ, 0) + 1
    log("面: " + "、".join(f"{an[k]} {v}" for k, v in sorted(cnt.items())))

    # ---- 地名
    places = []

    def place_cat(t):
        if t.get("railway") == "station" or t.get("building") == "train_station":
            return "station"
        a = t.get("amenity", "")
        if a == "townhall":
            return "office"
        if a == "place_of_worship" or t.get("landuse") == "religious":  # 境内全体が landuse=religious の面になっている社寺もある
            nm = t.get("name", "")
            return "shrine" if t.get("religion") == "shinto" or "神社" in nm or "八幡" in nm else "temple"
        if a in ("school", "college", "university", "kindergarten"):
            return "school"
        if t.get("leisure") in ("park", "garden"):
            return "park"
        if t.get("tourism") or t.get("building") == "hotel":
            return "visit"
        if t.get("shop") or t.get("building") == "retail" or a in ("restaurant", "fast_food", "cafe", "bank", "pharmacy", "fuel"):
            return "shop"
        if a or t.get("building") or t.get("leisure") or t.get("landuse") == "industrial":
            return "place"
        return None

    def add_place(t, c):
        name = t.get("name")
        if not name or not inside(c):
            return
        cat = place_cat(t)
        if cat is None:
            return
        for pl in places:
            if pl[3] == name and math.hypot(pl[1] - c[0], pl[2] - c[1]) < 150:
                return
        places.append((cat, c[0], c[1], name))

    for w in ways.values():
        t = w.get("tags", {})
        if "name" in t and "highway" not in t and "waterway" not in t and t.get("railway") != "rail":
            pts = way_pts(w, nodes)
            if len(pts) >= 3:
                add_place(t, g.centroid(pts) if pts[0] == pts[-1] else pts[len(pts) // 2])
    for e in tagged_nodes:
        add_place(e["tags"], nodes[e["id"]])
    for r in rels:  # 大きな公園などはリレーション (外周が複数の way)。一番大きい外周の重心に置く
        t = r.get("tags", {})
        if "name" not in t or t.get("type") != "multipolygon":
            continue
        outers = [way_pts(ways[m["ref"]], nodes) for m in r.get("members", []) if m["type"] == "way" and m.get("role") != "inner" and m["ref"] in ways]
        outers = [p for p in outers if len(p) >= 3]
        if outers:
            add_place(t, g.centroid(max(outers, key=lambda p: abs(g.area(p)))))
    # 駅は「新居浜駅」のように表示する。名前のある通りは中ほどの点を地名にする
    places = [(c, x, n, (nm + "駅") if c == "station" and not nm.endswith("駅") else nm) for c, x, n, nm in places]
    for want in lm.STREETS:
        segs = [r[3] for r in roads if r[4] == want]
        if segs:
            seg = max(segs, key=g.polyline_length)
            q = seg[len(seg) // 2]
            if inside(q):
                places.append(("street", q[0], q[1], want))
    stars = lm.star_places(places)
    star = 0
    for cat, x, n, name in places:
        imp = 1 if name in stars else 0
        star += imp
        L.append(f"p {cat} {imp} {fnum(x)} {fnum(-n)} {tok(name)}")
    log(f"地名: {len(places)} 件 (うちテレポート先 {star} 件)")
    found = {pl[3] for pl in places}
    for want in lm.LANDMARKS:
        hit = [n for n in found if want in n]
        log(f"  ランドマーク「{want}」: " + (", ".join(sorted(hit)[:3]) if hit else "範囲内に見つからない"))

    # ---- 地面の高さ、信号機
    hf = load_terrain(sea, log)
    L.append(f"hf {hf['nx']} {hf['nn']} {fnum(hf['x0'])} {fnum(-hf['n0'])} {fnum(hf['step'])}")
    for row in hf["rows"]:
        L.append("h " + " ".join(str(int(round(v * 100))) for v in row))
    L += signals(tagged_nodes, nodes, ways, log)

    # ---- 山
    dem = load_dem(log)
    if dem:
        L.append(f"dem {dem['nx']} {dem['nn']} {fnum(dem['x0'])} {fnum(-dem['n0'])} {fnum(dem['step'])}")
        for row in dem["rows"]:
            L.append("d " + " ".join(map(str, row)))

    # ---- 追加部品 (ランドマークの作り込み・小物・太鼓台)
    ctx = {"places": places, "roads": roads, "areas": areas, "blds": out_blds, "rnd": rnd, "inside": inside, "log": log, "HX": HX, "HN": HN}
    L += lm.extras(ctx)

    out = os.path.join(ROOT, "scenes", CITY + ".town")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(L) + "\n")
    log(f"→ {out} ({os.path.getsize(out) / 1e6:.1f} MB, {len(L)} 行)")
    if map_path:
        draw_map(map_path, out_blds, roads, areas, places)


def draw_map(path, blds, roads, areas, places):
    from PIL import Image, ImageDraw
    sc = 0.4  # px / m
    Wp, Hp = int(2 * (HX + 40) * sc), int(2 * (HN + 40) * sc)

    def P(p):
        return ((p[0] + HX + 40) * sc, (HN + 40 - p[1]) * sc)

    im = Image.new("RGB", (Wp, Hp), (226, 222, 210))
    d = ImageDraw.Draw(im)
    acol = {0: (120, 170, 220), 1: (150, 200, 140), 2: (200, 215, 150), 3: (90, 150, 90), 4: (170, 170, 175), 5: (215, 190, 140),
            6: (200, 195, 200), 7: (90, 140, 200), 8: (225, 210, 180), 9: (180, 180, 180), 10: (190, 190, 170), 11: (100, 200, 230)}
    for typ in (6, 8, 2, 1, 3, 10, 5, 4, 9, 7, 0, 11):
        for t, p, _ in areas:
            if t == typ:
                d.polygon([P(q) for q in p], fill=acol[t])
    for cls, wd, flags, seg, _ in sorted(roads, key=lambda r: -r[0]):
        d.line([P(q) for q in seg], fill=(255, 255, 255) if cls > 1 else (250, 220, 130), width=max(1, int(wd * sc)))
    bcol = {0: (150, 110, 90), 1: (70, 70, 110), 2: (170, 170, 170), 3: (110, 130, 140), 4: (200, 90, 90), 5: (150, 60, 160)}
    for b, kind, h in blds:
        d.polygon([P(q) for q in b["poly"]], fill=bcol[kind])
    d.rectangle([P((-HX, HN)), P((HX, -HN))], outline=(255, 0, 0))
    im.save(path)
    print("map:", path)


if __name__ == "__main__":
    main()
