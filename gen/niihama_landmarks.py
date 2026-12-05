"""新居浜のランドマークの上書き表と、追加部品 (作り込み・小物・太鼓台) の生成。

osm_to_town.py から呼ばれる。名前は OSM の name に対する部分一致。
高さは実物の階数からのおおよその値 (OSM に登録が無いため)。

他の街 (takamatsu_landmarks.py など) も同じ名前の表と関数を持ち、木・小物の置き方はここの extras() を使う。
"""
import math

# テレポート先にする場所 (部分一致)
LANDMARKS = [
    "新居浜駅", "新居浜市役所", "あかがねミュージアム", "イオンモール", "一宮神社", "リーガロイヤルホテル",
    "市民文化センター", "別子銅山記念図書館", "新居浜工業高等専門学校", "滝の宮公園", "新居浜中央公園",
    "住友化学 愛媛工場", "新居浜港務局", "登り道", "昭和通り", "市営球場",
]

# 建物の上書き: 高さ [m]、壁・屋根の色 (sRGB)、種類 (0 住宅, 1 ビル, 3 工場, 4 店舗, 5 窓なし)、flat = 陸屋根
OVERRIDES = {
    "新居浜市役所": {"height": 30, "wall": (0.86, 0.84, 0.80), "kind": 1},
    "リーガロイヤルホテル": {"height": 52, "wall": (0.78, 0.70, 0.62), "kind": 1},
    "あかがねミュージアム": {"height": 17, "wall": (0.72, 0.42, 0.24), "roof": (0.62, 0.36, 0.20), "kind": 5, "flat": True},
    "イオンモール": {"height": 21, "wall": (0.90, 0.88, 0.86), "roof": (0.60, 0.60, 0.60), "kind": 4},
    "新居浜": {"height": 9, "wall": (0.90, 0.90, 0.88), "roof": (0.40, 0.42, 0.45), "kind": 4},  # 駅舎 (完全一致で使う)
    "市民文化センター": {"height": 22, "wall": (0.80, 0.76, 0.70), "kind": 1},
    "別子銅山記念図書館": {"height": 12, "wall": (0.70, 0.52, 0.40), "kind": 1},
    "ホテルルートイン": {"height": 28, "wall": (0.90, 0.88, 0.84), "kind": 1},
    "東横イン": {"height": 33, "wall": (0.93, 0.93, 0.95), "kind": 1},
    "ホテルアルファワン": {"height": 30, "wall": (0.82, 0.78, 0.72), "kind": 1},
    "新居浜警察署": {"height": 20, "wall": (0.84, 0.84, 0.82), "kind": 1},
    "一宮神社": {"height": 6, "wall": (0.62, 0.42, 0.28), "roof": (0.20, 0.30, 0.28), "kind": 5},
    "フジ": {"height": 14, "wall": (0.92, 0.90, 0.86), "kind": 4},
    "市民体育館": {"height": 15, "wall": (0.82, 0.82, 0.80), "kind": 3},
}
EXACT = {"新居浜"}

RIVER_WIDTH = {"国領川": 40.0, "東川": 9.0, "尻無川": 7.0, "王子川": 5.0}

# 地名として出す通り (OSM の道路名)
STREETS = ["昭和通り", "登り道サンロード", "敷島通り", "海岸通り", "高専通り", "図書館通り", "球場通り"]

# 太鼓台を置く場所 (地名, 色)
TAIKO_SPOTS = [("新居浜駅前人の広場", 0), ("一宮神社", 1), ("新居浜中央公園", 2), ("新居浜市役所", 3), ("イオンモール", 4)]


def building_override(name, overrides=None, exact=None):
    overrides = OVERRIDES if overrides is None else overrides
    exact = EXACT if exact is None else exact
    if not name:
        return None
    for key, v in overrides.items():
        if (name == key) if key in exact else (key in name):
            return v
    return None


def is_landmark(name):
    return any(k in name for k in LANDMARKS)


def star_places(places, landmarks=None):
    """テレポート先: LANDMARKS の各項目につき、名前が一番短い一致を 1 件だけ選ぶ。→ 選ばれた地名の集合"""
    out = set()
    for key in (LANDMARKS if landmarks is None else landmarks):
        hit = [p[3] for p in places if key in p[3]]
        if hit:
            out.add(min(hit, key=len))
    return out


def _h(c):
    return "%02x%02x%02x" % tuple(int(round(v * 255)) for v in c)


def _f(v):
    return ("%.2f" % v).rstrip("0").rstrip(".")


def _poly_area(p):
    return 0.5 * sum(p[i][0] * p[(i + 1) % len(p)][1] - p[(i + 1) % len(p)][0] * p[i][1] for i in range(len(p)))


def _in_poly(q, p):
    inside = False
    j = len(p) - 1
    for i in range(len(p)):
        if (p[i][1] > q[1]) != (p[j][1] > q[1]):
            if q[0] < p[i][0] + (q[1] - p[i][1]) / (p[j][1] - p[i][1]) * (p[j][0] - p[i][0]):
                inside = not inside
        j = i
    return inside


def _scatter(poly, n, rnd, key):
    """多角形の中に n 個までの点を (ID から決まる乱数で) ばらまく。"""
    xs, ys = [q[0] for q in poly], [q[1] for q in poly]
    out = []
    for k in range(n * 6):
        if len(out) >= n:
            break
        q = (min(xs) + rnd(key, f"x{k}") * (max(xs) - min(xs)), min(ys) + rnd(key, f"y{k}") * (max(ys) - min(ys)))
        if _in_poly(q, poly):
            out.append(q)
    return out


class _BldIndex:
    """点が建物に近いかどうかを調べる格子 (建物の外接円で粗く判定)。"""

    def __init__(self, blds):
        self.cell = 40.0
        self.grid = {}
        for b, kind, h in blds:
            if kind == 2:
                continue
            c = b["c"]
            r = max(math.hypot(q[0] - c[0], q[1] - c[1]) for q in b["poly"])
            self.grid.setdefault((int(c[0] // self.cell), int(c[1] // self.cell)), []).append((b["poly"], c, r))

    def blocked(self, q, margin):
        cx, cy = int(q[0] // self.cell), int(q[1] // self.cell)
        for x in range(cx - 2, cx + 3):
            for y in range(cy - 2, cy + 3):
                for poly, c, r in self.grid.get((x, y), []):
                    d = math.hypot(q[0] - c[0], q[1] - c[1])
                    if d > r + margin:
                        continue
                    if _in_poly(q, poly):
                        return True
                    # 辺までの距離
                    for i in range(len(poly)):
                        a, b = poly[i], poly[(i + 1) % len(poly)]
                        dx, dy = b[0] - a[0], b[1] - a[1]
                        t = max(0.0, min(1.0, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / max(1e-9, dx * dx + dy * dy)))
                        if math.hypot(q[0] - a[0] - dx * t, q[1] - a[1] - dy * t) < margin:
                            return True
        return False


def extras(ctx, big_trees=("一宮神社",), chimneys=("住友", "愛媛工場"), torii="一宮神社", taiko=None):
    """追加部品の行を返す (書式は src/explore/town.h)。位置は地図データから決めるが、形と色は簡略化した見立て。

    街ごとに変える部分: big_trees = 周りに大木を置く場所の名前、chimneys = (煙突を立てる工場用地の名前, 3 本立てる用地の名前) か None、
    torii = 参道の入口に鳥居を建てる神社の名前か None、taiko = 太鼓台を置く (地名, 色) の表 (省略時は新居浜の表)。
    """
    taiko = TAIKO_SPOTS if taiko is None else taiko
    rnd, log, inside = ctx["rnd"], ctx["log"], ctx["inside"]
    places, roads, areas = ctx["places"], ctx["roads"], ctx["areas"]
    idx = _BldIndex(ctx["blds"])
    L = []

    def find(name):
        hit = [p for p in places if name in p[3]]
        return min(hit, key=lambda p: len(p[3])) if hit else None

    # ---- 木: 公園はまばらに、林は密に。big_trees の場所 (新居浜では一宮神社) には大きなクスノキ
    ntree = 0
    for typ, poly, name in areas:
        if typ not in (1, 3):
            continue
        A = abs(_poly_area(poly))
        n = int(min(160, A / 110)) if typ == 3 else int(min(30, A / 320))
        key = f"tree{poly[0][0]:.1f},{poly[0][1]:.1f}"
        for i, q in enumerate(_scatter(poly, n, rnd, key)):
            if not inside(q) or idx.blocked(q, 1.5):
                continue
            h = (7 + 6 * rnd(key, f"h{i}")) if typ == 3 else (5 + 4 * rnd(key, f"h{i}"))
            L.append(f"tr {_f(q[0])} {_f(-q[1])} {_f(h)}")
            ntree += 1
    for bi, bname in enumerate(big_trees):
        big = find(bname)
        key = "kusu" if bi == 0 else f"kusu{bi}"
        if big:
            for i in range(14):
                a, r = rnd(key, f"a{i}") * 2 * math.pi, 18 + 45 * rnd(key, f"r{i}")
                q = (big[1] + math.cos(a) * r, big[2] + math.sin(a) * r)
                if inside(q) and not idx.blocked(q, 2.5):
                    L.append(f"tr {_f(q[0])} {_f(-q[1])} {_f(16 + 8 * rnd(key, f'h{i}'))}")
                    ntree += 1
    log(f"木: {ntree} 本")

    # ---- 工場の煙突 (紅白)。位置は工場用地の中の空いた場所で、実際の煙突の位置ではない
    nch = 0
    red, white = _h((0.80, 0.20, 0.16)), _h((0.92, 0.92, 0.90))
    for typ, poly, name in areas:
        if typ != 6 or not chimneys or chimneys[0] not in name:
            continue
        want = 3 if chimneys[1] in name else 2
        for i, q in enumerate(_scatter(poly, 40, rnd, "chim" + name)):
            if want == 0:
                break
            if not inside(q, -30) or idx.blocked(q, 6):
                continue
            H = 70 + 60 * rnd("chim" + name, f"h{i}")
            r0, r1, seg = 3.0, 1.6, 6
            for k in range(seg):
                ra, rb = r0 + (r1 - r0) * k / seg, r0 + (r1 - r0) * (k + 1) / seg
                L.append(f"s cyl {_f(q[0])} {_f(H / seg * (k + 0.5))} {_f(-q[1])} 0 {_f(ra)} {_f(H / seg / 2)} {_f(rb)} {red if k % 2 else white} 0 {1 if k == 0 else 0}")
            want -= 1
            nch += 1
    log(f"煙突: {nch} 本")

    # ---- 神社の鳥居 (参道の入口。石の色)
    shrine = find(torii) if torii else None
    sando = [r for r in roads if torii and torii in r[4] and "参道" in r[4]]
    if sando and shrine:
        pts = max(sando, key=lambda r: len(r[3]))[3]
        far = max((pts[0], pts[-1]), key=lambda q: math.hypot(q[0] - shrine[1], q[1] - shrine[2]))
        near = pts[1] if far == pts[0] else pts[-2]
        dx, dy = near[0] - far[0], near[1] - far[1]
        yaw = math.degrees(math.atan2(dy, dx))  # 参道の向き (x-北 平面)。ファイルの yaw は Y 軸まわりなので符号そのまま
        stone = _h((0.62, 0.61, 0.58))
        ux, uy = dx / math.hypot(dx, dy), dy / math.hypot(dx, dy)
        px, py = -uy, ux
        c = (far[0] + ux * 3, far[1] + uy * 3)
        for sgn in (-1, 1):
            L.append(f"s cyl {_f(c[0] + px * 2.6 * sgn)} 2.9 {_f(-(c[1] + py * 2.6 * sgn))} 0 0.28 2.9 0.24 {stone} 0 1")
        L.append(f"s box {_f(c[0])} 5.95 {_f(-c[1])} {_f(yaw)} 0.2 0.2 3.9 {stone} 0 0")
        L.append(f"s box {_f(c[0])} 5.0 {_f(-c[1])} {_f(yaw)} 0.14 0.16 3.0 {stone} 0 0")
        log(f"鳥居: {torii}の参道の入口に 1 基")

    # ---- 太鼓台: 広い場所の近くに置く (空いた場所は読み込み側で探す)
    nk = 0
    for name, col in taiko:
        p = find(name)
        if p:
            L.append(f"k {_f(p[1])} {_f(-p[2])} {_f(360 * rnd('taiko', name))} {col} {name}")
            nk += 1
    log(f"太鼓台: {nk} 台")

    # ---- 小物 (動かせる)
    counts = {}

    def prop(kind, q, yaw):
        L.append(f"o {kind} {_f(q[0])} {_f(-q[1])} {_f(yaw)}")
        counts[kind] = counts.get(kind, 0) + 1

    ncar = 0
    for typ, poly, name in areas:  # 駐車場の車
        if typ != 4 or ncar >= 520:
            continue
        A = abs(_poly_area(poly))
        key = f"park{poly[0][0]:.1f},{poly[0][1]:.1f}"
        # 一番長い辺の向きに揃える
        e = max(range(len(poly)), key=lambda i: math.hypot(poly[(i + 1) % len(poly)][0] - poly[i][0], poly[(i + 1) % len(poly)][1] - poly[i][1]))
        a, b = poly[e], poly[(e + 1) % len(poly)]
        base = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) + 90
        got = []
        for i, q in enumerate(_scatter(poly, int(min(14, A / 90)), rnd, key)):
            if not inside(q, -5) or idx.blocked(q, 2.8) or any(math.hypot(q[0] - g_[0], q[1] - g_[1]) < 5.2 for g_ in got):
                continue
            got.append(q)
            r = rnd(key, f"t{i}")
            prop("kei" if r < 0.4 else ("truck" if r > 0.93 else "car"), q, base + (180 if rnd(key, f"f{i}") < 0.5 else 0))
            ncar += 1
    for cat, x, n, name in places:  # 店の前の自販機、公園のベンチ、学校と駅の自転車
        q0 = (x, n)
        key = "pl" + name
        if cat == "shop" and rnd(key, "v") < 0.6:
            for k in range(8):
                a = rnd(key, f"a{k}") * 2 * math.pi
                q = (x + math.cos(a) * (6 + 3 * k), n + math.sin(a) * (6 + 3 * k))
                if inside(q, -5) and not idx.blocked(q, 1.2):
                    prop("vending", q, 360 * rnd(key, "y"))
                    break
        if cat == "park":
            for k in range(3):
                a = rnd(key, f"b{k}") * 2 * math.pi
                q = (x + math.cos(a) * (4 + 5 * k), n + math.sin(a) * (4 + 5 * k))
                if inside(q, -5) and not idx.blocked(q, 1.5):
                    prop("bench", q, math.degrees(a))
        if cat in ("school", "station") or "駐輪場" in name:
            for k in range(6):
                q = (x + (rnd(key, f"cx{k}") - 0.5) * 30, n + (rnd(key, f"cy{k}") - 0.5) * 30)
                if inside(q, -5) and not idx.blocked(q, 1.0):
                    prop("bike", q, 360 * rnd(key, f"cr{k}"))
    for typ, poly, name in areas:  # 工場用地のドラム缶と木箱
        if typ != 6:
            continue
        key = f"ind{poly[0][0]:.1f}"
        for i, q in enumerate(_scatter(poly, int(min(60, abs(_poly_area(poly)) / 9000)), rnd, key)):
            if not inside(q, -10) or idx.blocked(q, 2.0):
                continue
            for k in range(3):  # 3 個ずつ固めて置く
                prop("barrel" if rnd(key, f"k{i}") < 0.5 else "crate", (q[0] + (k % 2) * 1.1, q[1] + (k // 2) * 1.1), 360 * rnd(key, f"r{i}{k}"))
    ncone = 0
    for cls, wd, flags, seg, name in roads:  # 細い道の端にコーン
        if cls not in (3, 4) or ncone >= 160 or rnd(f"cone{seg[0][0]:.1f}{seg[0][1]:.1f}", "p") > 0.06:
            continue
        a, b = seg[0], seg[1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        l = math.hypot(dx, dy)
        if l < 4:
            continue
        for k in range(3):
            q = (a[0] + dx / l * (2 + k * 1.2) - dy / l * (wd / 2 - 0.3), a[1] + dy / l * (2 + k * 1.2) + dx / l * (wd / 2 - 0.3))
            if inside(q, -5) and not idx.blocked(q, 0.6):
                prop("cone", q, 0)
                ncone += 1
    log("小物: " + "、".join(f"{k} {v}" for k, v in sorted(counts.items())))
    return L
