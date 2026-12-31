"""Angekündigte Umleitung einer Straßenbahn: der Weg über die Halte, die in der Meldung stehen.

Von Halt zu Halt entlang der echten Gleise (OpenStreetMap), an beiden Enden bis zum normalen Linienweg.
Lässt sich ein Stück nicht sicher finden, gibt es für diese Linie keinen Weg – geraten wird nicht.
"""
import routesnap as rs


def _len(p):
    return sum(rs.dist(a, b) for a, b in zip(p, p[1:]))


def _dense(pl, step=15):
    out = []
    for a, b in zip(pl, pl[1:]):
        n = max(1, int(rs.dist(a, b) // step))
        out += [[a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n] for i in range(n)]
    return out + [list(pl[-1])] if pl else []


def bypassed(normal, runs, stops):
    """Stops of the normal way between leaving and coming back: {name: [lat, lon]} -> [[name, lat, lon], …]"""
    out = {}
    for run in runs:
        way = list(zip(run, run[1:]))
        for r in normal:
            d = _dense(r)
            if len(d) < 3:
                continue
            i, j = (min(range(len(d)), key=lambda n: rs.dist(d[n], e)) for e in (run[0], run[-1]))
            if rs.dist(d[i], run[0]) > 60 or rs.dist(d[j], run[-1]) > 60 or i == j:
                continue
            part = d[min(i, j):max(i, j) + 1]
            seg = list(zip(part, part[1:]))
            for n, p in stops.items():
                if min(rs._seg_dist(p, a, b) for a, b in seg) < 40 and min(rs._seg_dist(p, a, b) for a, b in way) > 70:
                    out[n] = [n, p[0], p[1]]
    return sorted(out.values(), key=lambda x: x[1])


def plan(graph, normal, stops, closed):
    """graph: track graph, normal: [[…]] normal way, stops: [[lat, lon], …] extra stops in order,
    closed: [[…]] closed street. -> runs that leave the normal way."""
    segs = [(a, b) for r in normal for a, b in zip(r, r[1:])]
    shut = [p for r in closed for p in _dense(r)] if closed else []
    if not graph or not segs:
        return []

    def off(p, m):
        return min(rs._seg_dist(p, a, b) for a, b in segs) > m

    def path(a, b):
        p = graph.path(a, b)
        if not p or len(p) < 2:
            return None
        p = _dense([list(q) for q in p])
        # through the closed street? (just touching its end is fine)
        if shut and sum(1 for q in p if min(rs.dist(q, s) for s in shut) < 12) * 15 > 90:
            return None
        return p

    pts = [p for p in stops if off(p, 60)]
    if not pts:
        return []

    def to_normal(p):
        cand = sorted((q for r in normal for q in _dense(r, 60) if not shut or min(rs.dist(q, s) for s in shut) > 25),
                      key=lambda q: rs.dist(p, q))[:14]
        ways = [w for w in (path(p, q) for q in cand) if w]
        return min(ways, key=_len) if ways else None

    head, tail = to_normal(pts[0]), to_normal(pts[-1])
    if not head or not tail:
        return []
    way = head[::-1]
    for a, b in zip(pts, pts[1:]):
        p = path(a, b)
        if not p:
            return []
        way += p[1:]
    way += tail[1:]
    runs, cur, before = [], [], None
    for q in way + [None]:
        if q and off(q, 14):
            cur = cur or ([before] if before else [])
            cur.append(q)
            continue
        if _len(cur) > 150:
            runs.append([[round(x, 5), round(y, 5)] for x, y in cur + ([q] if q else [])])
        cur, before = [], q
    return runs
