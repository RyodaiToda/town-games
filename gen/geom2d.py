"""街データ変換用の 2 次元幾何 (多角形は (x, n) 座標: x 東, n 北, 反時計回りを正とする)。"""
import math


def area2(p):
    s = 0.0
    for i in range(len(p)):
        a, b = p[i], p[(i + 1) % len(p)]
        s += a[0] * b[1] - b[0] * a[1]
    return s


def area(p):
    return 0.5 * area2(p)


def centroid(p):
    a = area2(p)
    if abs(a) < 1e-9:
        return (sum(q[0] for q in p) / len(p), sum(q[1] for q in p) / len(p))
    cx = cy = 0.0
    for i in range(len(p)):
        u, v = p[i], p[(i + 1) % len(p)]
        c = u[0] * v[1] - v[0] * u[1]
        cx += (u[0] + v[0]) * c
        cy += (u[1] + v[1]) * c
    return (cx / (3 * a), cy / (3 * a))


def cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def clean_ring(pts, tol=0.08):
    """重複点・ほぼ一直線上の点を除き、反時計回りにする。面積が無ければ None。"""
    p = []
    for q in pts:
        if not p or math.hypot(q[0] - p[-1][0], q[1] - p[-1][1]) > 0.05:
            p.append((q[0], q[1]))
    if len(p) > 1 and math.hypot(p[0][0] - p[-1][0], p[0][1] - p[-1][1]) <= 0.05:
        p.pop()
    changed = True
    while changed and len(p) > 3:
        changed = False
        for i in range(len(p)):
            a, b, c = p[i - 1], p[i], p[(i + 1) % len(p)]
            L = math.hypot(c[0] - a[0], c[1] - a[1])
            d = abs(cross(a, b, c)) / L if L > 1e-9 else 0.0
            # 折り返し (a と c がほぼ同じ) も除く
            if d < tol or L < 0.05:
                del p[i]
                changed = True
                break
    if len(p) < 3:
        return None
    a = area(p)
    if abs(a) < 0.5:
        return None
    if a < 0:
        p.reverse()
    return p


def is_convex(p, eps=1e-6):
    n = len(p)
    for i in range(n):
        if cross(p[i], p[(i + 1) % n], p[(i + 2) % n]) < -eps:
            return False
    return True


def convex_hull_idx(p):
    """凸包の頂点番号 (反時計回り)。"""
    idx = sorted(range(len(p)), key=lambda i: (p[i][0], p[i][1]))
    if len(idx) < 3:
        return idx
    lo = []
    for i in idx:
        while len(lo) >= 2 and cross(p[lo[-2]], p[lo[-1]], p[i]) <= 1e-9:
            lo.pop()
        lo.append(i)
    up = []
    for i in reversed(idx):
        while len(up) >= 2 and cross(p[up[-2]], p[up[-1]], p[i]) <= 1e-9:
            up.pop()
        up.append(i)
    return lo[:-1] + up[:-1]


def point_in_tri(q, a, b, c):
    return cross(a, b, q) >= -1e-12 and cross(b, c, q) >= -1e-12 and cross(c, a, q) >= -1e-12


def triangulate(p):
    """耳切り法。反時計回りの単純多角形 → 三角形 (頂点番号 3 つ組) のリスト。"""
    n = len(p)
    if n < 3:
        return []
    v = list(range(n))
    tris = []
    guard = 0
    while len(v) > 3 and guard < 10 * n * n:
        m = len(v)
        best = -1
        for k in range(m):
            i0, i1, i2 = v[k - 1], v[k], v[(k + 1) % m]
            a, b, c = p[i0], p[i1], p[i2]
            if cross(a, b, c) <= 1e-10:
                continue
            ok = True
            for j in v:
                if j in (i0, i1, i2):
                    continue
                if point_in_tri(p[j], a, b, c):
                    ok = False
                    break
            if ok:
                best = k
                break
        guard += m
        if best < 0:
            # 退化 (自己交差など): 一番つぶれた頂点を捨てて続ける
            best = min(range(m), key=lambda k: abs(cross(p[v[k - 1]], p[v[k]], p[v[(k + 1) % m]])))
            del v[best]
            continue
        tris.append((v[best - 1], v[best], v[(best + 1) % len(v)]))
        del v[best]
    if len(v) == 3 and cross(p[v[0]], p[v[1]], p[v[2]]) > 1e-10:
        tris.append((v[0], v[1], v[2]))
    return tris


def convex_pieces(p, tris):
    """三角形を凸のままつなげて凸多角形 (頂点番号の列) にまとめる (Hertel-Mehlhorn の貪欲版)。"""
    polys = [list(t) for t in tris]
    merged = True
    while merged:
        merged = False
        edge = {}
        for pi, poly in enumerate(polys):
            if poly is None:
                continue
            for k in range(len(poly)):
                edge[(poly[k], poly[(k + 1) % len(poly)])] = (pi, k)
        for (a, b), (pi, ka) in list(edge.items()):
            if (b, a) not in edge:
                continue
            pj, kb = edge[(b, a)]
            if pi == pj or polys[pi] is None or polys[pj] is None:
                continue
            A, B = polys[pi], polys[pj]
            if A[ka] != a or A[(ka + 1) % len(A)] != b or B[kb] != b or B[(kb + 1) % len(B)] != a:
                continue  # このパスの中ですでに変わった
            # A: ... a b ...  /  B: ... b a ...  → 共有辺を消してつなぐ
            new = A[ka + 1:] + A[:ka + 1]      # b ... a
            rest = B[kb + 1:] + B[:kb + 1]     # a ... b
            cand = new + rest[1:-1]
            if is_convex([p[i] for i in cand], eps=-1e-7) and len(set(cand)) == len(cand):
                polys[pi] = cand
                polys[pj] = None
                merged = True
        polys = [q for q in polys if q is not None]
    return polys


def min_rect(p):
    """最小面積の外接長方形 → (中心, 長軸の単位ベクトル, 長辺の半分, 短辺の半分)。"""
    h = [p[i] for i in convex_hull_idx(p)]
    best = None
    for i in range(len(h)):
        a, b = h[i], h[(i + 1) % len(h)]
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L < 1e-9:
            continue
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        us = [q[0] * ux + q[1] * uy for q in h]
        vs = [-q[0] * uy + q[1] * ux for q in h]
        w, d = max(us) - min(us), max(vs) - min(vs)
        if best is None or w * d < best[0]:
            cu, cv = (max(us) + min(us)) / 2, (max(vs) + min(vs)) / 2
            c = (cu * ux - cv * uy, cu * uy + cv * ux)
            if w >= d:
                best = (w * d, c, (ux, uy), w / 2, d / 2)
            else:
                best = (w * d, c, (-uy, ux), d / 2, w / 2)
    if best is None:
        return ((0, 0), (1, 0), 0, 0)
    return best[1:]


def point_in_poly(q, p):
    inside = False
    n = len(p)
    j = n - 1
    for i in range(n):
        yi, yj = p[i][1], p[j][1]
        if (yi > q[1]) != (yj > q[1]):
            x = p[i][0] + (q[1] - yi) / (yj - yi) * (p[j][0] - p[i][0])
            if q[0] < x:
                inside = not inside
        j = i
    return inside


def polyline_length(p):
    return sum(math.hypot(p[i + 1][0] - p[i][0], p[i + 1][1] - p[i][1]) for i in range(len(p) - 1))


def clip_polygon_rect(p, x0, y0, x1, y1):
    """Sutherland-Hodgman で長方形に切り取る。"""
    def clip(pts, inside, inter):
        out = []
        for i in range(len(pts)):
            a, b = pts[i - 1], pts[i]
            ia, ib = inside(a), inside(b)
            if ia and ib:
                out.append(b)
            elif ia and not ib:
                out.append(inter(a, b))
            elif not ia and ib:
                out.append(inter(a, b))
                out.append(b)
        return out

    def ix(x):
        return lambda a, b: (x, a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0]))

    def iy(y):
        return lambda a, b: (a[0] + (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]), y)

    p = clip(p, lambda q: q[0] >= x0, ix(x0))
    if p:
        p = clip(p, lambda q: q[0] <= x1, ix(x1))
    if p:
        p = clip(p, lambda q: q[1] >= y0, iy(y0))
    if p:
        p = clip(p, lambda q: q[1] <= y1, iy(y1))
    return p
