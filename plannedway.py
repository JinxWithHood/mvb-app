"""Angekündigte Umleitung einer Straßenbahn: der Weg über die Halte, die in der Meldung stehen.

Von Halt zu Halt entlang der echten Gleise (OpenStreetMap), an beiden Enden bis zum normalen Linienweg.
Lässt sich ein Stück nicht sicher finden, gibt es für diese Linie keinen Weg – geraten wird nicht.
"""
import copy
import itertools

import routesnap as rs


def _len(p):
    return sum(rs.dist(a, b) for a, b in zip(p, p[1:]))


def _dense(pl, step=15):
    out = []
    for a, b in zip(pl, pl[1:]):
        n = max(1, int(rs.dist(a, b) // step))
        out += [[a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n] for i in range(n)]
    return out + [list(pl[-1])] if pl else []


def along(runs, normal, stops):
    """Stops on the way round (not on the normal way), in the order they are passed."""
    way = [p for r in runs for p in _dense(r)]
    segs = [(a, b) for r in normal for a, b in zip(r, r[1:])]
    out = []
    for n, places in stops.items():                    # a stop can have platforms in several streets
        places = places if isinstance(places[0], (list, tuple)) else [places]
        i, p = min(((n_, p) for n_ in range(len(way)) for p in places), key=lambda t: rs.dist(way[t[0]], t[1])) if way else (None, None)
        if i is not None and rs.dist(way[i], p) < 45 and min(rs._seg_dist(q, a, b) for q in places for a, b in segs) > 60:
            out.append((i, [n, p[0], p[1]]))
    return [x for _, x in sorted(out, key=lambda t: t[0])]


def main_ways(shapes):
    """Without the odd runs (to the depot, on a holiday): the pair of ends most ways have in common."""
    long_ = [s for s in shapes if len(s) > 1 and _len(s) > 1500]
    groups = []
    for s in long_:
        for g in groups:
            a, b = g[0][0], g[0][-1]
            if (rs.dist(a, s[0]) < 900 and rs.dist(b, s[-1]) < 900) or (rs.dist(a, s[-1]) < 900 and rs.dist(b, s[0]) < 900):
                g.append(s)
                break
        else:
            groups.append([s])
    best = max((len(g) for g in groups), default=0)
    return [s for g in groups if len(g) == best for s in g]


def _through(normal, site):
    """The way of the line that passes the problem (a line can have two branches)."""
    if not site:
        return max(normal, key=_len)
    return min(normal, key=lambda r: (round(min(rs._seg_dist(s, a, b) for s in site for a, b in zip(r, r[1:])) / 100), -_len(r)))


def _sides(normal, site):
    """The normal way cut in two at the problem: [(points before it, points after it), …]"""
    out = []
    for r in normal:
        d = _dense(r, 30)
        if len(d) < 4 or not site:
            continue
        j = min(range(len(d)), key=lambda n: min(rs.dist(d[n], s) for s in site))
        if min(rs.dist(d[j], s) for s in site) < 700:
            out.append((d[:j], d[j + 1:]))
    return out


def _mid_of(runs):
    pts = [p for r in runs for p in _dense(r)]
    if not pts:
        return []
    c = [sum(p[i] for p in pts) / len(pts) for i in (0, 1)]
    return [min(pts, key=lambda p: rs.dist(p, c))]


def new_end(graph, normal, target, site, shut=()):
    """The line ends somewhere else. -> (runs from the normal way to the new end, cut: the part of the
    normal way beyond the turning point, on the side where the problem (site) is)"""
    segs = [(a, b) for r in normal for a, b in zip(r, r[1:])]
    if not graph or not segs or not site:
        return [], []
    runs, leave, keep = [], list(target), None
    if min(rs._seg_dist(target, a, b) for a, b in segs) > 80:
        path = _finder(graph, shut)
        full = _through(normal, site)
        found = []
        for pts in (x for pair in _sides([full], site) for x in pair):
            if len(pts) < 8:
                continue
            w = _nearest(path, target, pts)
            if w:
                kept = _len(pts[:min(range(len(pts)), key=lambda n: rs.dist(pts[n], w[-1])) + 1])
                if pts[0] != _dense(full, 30)[0]:
                    kept = _len(pts) - kept
                found.append((_len(w), kept, w))
        if not found:
            return [], []
        found.sort(key=lambda t: t[0])
        # both halves of the line could go there: a clearly shorter way wins, else the longer half stays
        if len(found) > 1 and found[1][0] < 1.6 * found[0][0]:
            found.sort(key=lambda t: -t[1])
        runs = _off_runs(found[0][2][::-1], segs)
        runs = runs[-1:]                               # the last piece leads to the new end
        if not runs or rs.dist(runs[0][-1], target) > 120:
            return [], []
        leave, keep = runs[0][0], found[0][2][-1]
    elif min(rs._seg_dist(target, a, b) for a, b in segs) > 20:      # a turning loop right beside the line: it leaves at its switch
        w = _nearest(_finder(graph, shut), target, [q for r in normal for q in _dense(r) if rs.dist(q, target) < 250])
        if w and _len(w) < 300:
            leave = w[-1]
    cut = []
    for r in normal:
        d = _dense(r)
        i = min(range(len(d)), key=lambda n: rs.dist(d[n], leave))
        j, s = min(((n, s) for s in site for n in range(len(d))), key=lambda t: rs.dist(d[t[0]], t[1]))
        if rs.dist(d[i], leave) > 90 or rs.dist(d[j], s) > 700 or abs(i - j) < 5:
            continue
        cut.append(d[i:] if j > i else d[:i + 1][::-1])
    return (runs, cut) if cut else ([], [])


def part(graph, normal, site, tip, places, back=False):
    """One half of a line that is cut in two: from its end (tip) over places ([[lat, lon], …] = the platforms of a stop) to
    the last of them, or with back=True home again (a loop). -> (runs off the normal way, [lat, lon] on the normal
    way where the half gets closest to the problem) or None"""
    if not graph or not site or not places:
        return None
    side = min((p for r in normal for pair in _sides([r], site) for p in pair if len(p) > 3),
               key=lambda s: min(rs.dist(s[0], tip), rs.dist(s[-1], tip)), default=None)
    if not side or min(rs.dist(side[0], tip), rs.dist(side[-1], tip)) > 1500:
        return None
    if rs.dist(side[0], tip) > rs.dist(side[-1], tip):
        side = side[::-1]                              # from the end of the line towards the problem
    segs, all_ = list(zip(side, side[1:])), [(a, b) for r in normal for a, b in zip(r, r[1:])]
    off = lambda p, ss=segs: min(rs._seg_dist(p, a, b) for a, b in ss)
    at = lambda p: min(range(len(side)), key=lambda n: rs.dist(side[n], p))
    find, seen = _finder(graph, (), far=True), {}

    def path(a, b):
        k = (*a[:2], *b[:2])
        if k not in seen:
            seen[k] = find(a, b)
        return seen[k]
    path.shut = find.shut

    def onward(way, go):
        """go(path) from the end of way, without turning round on the spot there."""
        w = go(path)
        if w and len(way) > 8 and _spur(way + w[1:], len(way) - 1):
            x = go(_finder(graph, [way[-40:-6]], far=True))
            if x and _len(x) < _len(w) + 3000 and not _spur(way + x[1:], len(way) - 1):
                return x
        return w
    if len(places) == 1 and not back and min(off(p) for p in places[0]) < 80:       # turns at a stop of its own way
        p = min(places[0], key=off)
        w = _nearest(path, p, [q for q in side if rs.dist(q, p) < 250]) if off(p) > 20 else None
        return [], w[-1] if w and _len(w) < 300 else side[at(p)]
    best = None
    for pick in itertools.islice(itertools.product(*[ps[:6 if len(places) > 1 and len(ps) > 4 else 3] for ps in places]), 90):
        way = []
        if off(pick[0]) > 60:
            h = _nearest(path, pick[0], side)
            if not h:
                continue
            way = _first_touch(h, side[::-1], graph)[::-1]
        for a, b in zip(pick, pick[1:]):
            w = onward(way, lambda f: f(a, b))
            if not w:
                way = None
                break
            way = way + w if not way else way + w[1:]
        if not way:
            continue
        if back and off(pick[-1]) > 60:
            t = onward(way, lambda f: _nearest(f, pick[-1], side))
            if not t:
                continue
            way = way + _first_touch(t, side[::-1], graph)[1:]
        if back and len(pick) > 1:                     # a loop: it can neither come nor go the way it has to drive the other way round
            home = side[:max(0, min(at(p) for p in pick) - 5)]
            for first in (True, False):
                w = way if first else way[::-1]
                p = w[0]
                if off(p) > 60 or not home:
                    continue
                h = side[max(0, at(p) - 20):at(p) + 1]
                # a few metres twice only mean: the stop has a platform in each branch (Südring), the tram just turns off there
                if len(h) > 8 and _spur(_dense(h) + w[1:], len(_dense(h)) - 1, 9):
                    x = _nearest(_finder(graph, [w[6:60]], far=True), p, home)
                    x = _first_touch(x, side[::-1], graph) if x else None
                    if not x or _spur(x[::-1] + w[1:], len(x) - 1):
                        way = None
                        break
                    w = x[::-1] + w[1:]
                    way = w if first else w[::-1]
            if not way:
                continue
        cost = _len(way) + 2000 * sum(1 for p in (pick if back else pick[:-1]) if _spur(way, min(range(len(way)), key=lambda n: rs.dist(way[n], p))))
        if best is None or cost < best[0]:
            best = (cost, way, pick)
    if not best:
        return None
    runs = _off_runs(best[1], all_)
    if not runs and not any(off(p) < 80 for p in places[-1]):
        return None
    out = max([at(q) for q in best[1] if off(q) < 25] + [at(p) for p in best[2] if back and off(p) < 80] or [0])
    return runs, side[out]


def away(graph, normal, site, lead, places):
    """The line leaves its way for good: over places to the last of them, on the side of the problem where lead lies.
    -> (runs, the rest of the normal way that is not served) or None"""
    best = None
    for r in normal:
        for pair in _sides([r], site):
            for a, b in (pair, pair[::-1]):
                if len(a) < 4:
                    continue
                gap_ = min(rs.dist(q, lead) for q in a)
                if best is None or (round(gap_ / 100), -_len(a)) < best[0]:
                    best = ((round(gap_ / 100), -_len(a)), r, a, b)
    if not best:
        return None
    _, r, side, _ = best
    d = _dense(r)
    s = min(range(len(d)), key=lambda n: min(rs.dist(d[n], x) for x in site))
    m = min(range(len(d)), key=lambda n: rs.dist(d[n], side[len(side) // 2]))
    if m > s:
        d = d[::-1]                                    # now: from the served end of the line outwards
    got = part(graph, [d], site, d[0], places)
    if not got or not got[0]:
        return None
    i = min(range(len(d)), key=lambda n: rs.dist(d[n], got[0][-1][0]))
    return got[0], d[i:]


def behind(normal, ps):
    """The line leaves its way at a stop (platforms ps), but the message does not say where the trouble is: it lies on the
    shorter side. -> ([[lat, lon]] just behind the stop, a point before it) or (None, None) when both sides are about as long"""
    d = max((_dense(r) for r in normal), key=_len, default=[])
    if len(d) < 30:
        return None, None
    i, p = min(((n, p) for n in range(len(d)) for p in ps), key=lambda t: rs.dist(d[t[0]], t[1]))
    one, two = _len(d[:i + 1]), _len(d[i:])
    if rs.dist(d[i], p) > 80 or max(one, two) < 1.3 * min(one, two) or min(one, two) < 200:
        return None, None
    step = 8 if two < one else -8
    return [d[max(0, min(len(d) - 1, i + step))]], d[max(0, min(len(d) - 1, i - 2 * step))]


def gap(normal, one, two):
    """The piece of the normal way between two points."""
    d = _dense(max(normal, key=_len))
    i, j = sorted(min(range(len(d)), key=lambda n: rs.dist(d[n], p)) for p in (one, two))
    return d[i:j + 1]


def like(normal, other, site):
    """"Same way as line 1": the piece of the other line's way that leaves the own one and comes back,
    around the problem."""
    segs = [(a, b) for r in normal for a, b in zip(r, r[1:])]
    if not segs or not site:
        return []
    full = _through(normal, site)
    d = _dense(full, 30)
    j = min(range(len(d)), key=lambda n: min(rs.dist(d[n], s) for s in site))
    for r in sorted(other, key=_len, reverse=True):
        for run in _off_runs(_dense(r), segs):
            a, b = (min(range(len(d)), key=lambda n: rs.dist(d[n], e)) for e in (run[0], run[-1]))
            if rs.dist(d[a], run[0]) < 60 and rs.dist(d[b], run[-1]) < 60 and min(a, b) <= j <= max(a, b):
                return [run]
    # the trouble is further out: along the other line's way back to the own one
    home = []
    for r in other:
        for run in _off_runs(_dense(r), segs):
            a, b = (min(range(len(d)), key=lambda n: rs.dist(d[n], e)) for e in (run[0], run[-1]))
            if rs.dist(d[a], run[0]) < 60 and rs.dist(d[b], run[-1]) < 60 and abs(a - b) > 20:
                home.append((min(abs(a - j), abs(b - j)), run))
    return [min(home, key=lambda t: t[0])[1]] if home else []


def headed(runs, normal, goal, away=False):
    """The runs in the direction of travel: towards goal ([lat, lon]) along the line, or away from it."""
    out = []
    for run in runs:
        best = None
        for r in normal:
            d = _dense(r, 30)
            a, b, g = (min(range(len(d)), key=lambda n: rs.dist(d[n], e)) for e in (run[0], run[-1], goal))
            if a != b and rs.dist(d[a], run[0]) < 90 and rs.dist(d[b], run[-1]) < 90:
                off = rs.dist(d[g], goal)
                if best is None or off < best[0]:
                    best = (off, abs(a - g) >= abs(b - g))
        right = best[1] if best else rs.dist(run[0], goal) >= rs.dist(run[-1], goal)
        out.append(run if right != away else run[::-1])
    return out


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


def _near_set(pts, metres):
    """-> f(p): is one of pts closer than that? With a grid: this is asked hundreds of thousands of times."""
    dy, dx = metres / 111000, metres / 67000
    grid = {}
    for q in pts:
        grid.setdefault((int(q[0] / dy), int(q[1] / dx)), []).append(q)

    def f(p):
        y, x = int(p[0] / dy), int(p[1] / dx)
        return any(rs.dist(p, q) < metres for a in (y - 1, y, y + 1) for b in (x - 1, x, x + 1) for q in grid.get((a, b), ()))
    return f


def _finder(graph, shut, far=False):
    shut = [p for r in shut or [] for p in _dense(r)]
    at_shut = _near_set(shut, 12)

    def path(a, b):
        p = graph.path(a, b)
        p = _dense([list(q) for q in p]) if p and len(p) > 1 else None
        # through the closed street? (just touching its end is fine)
        if p and not through(p):
            return p
        if not p and not far:
            return None
        if blocked[0] is None:                         # then the long way round it
            blocked[0] = {(u, v) for u, v in graph.segs if near(graph.pts[u], graph.pts[v])} if shut else set()
        p = rs.path_around(graph, a, b, blocked[0], 8000)
        p = _dense([list(q) for q in p]) if p and len(p) > 1 else None
        return p if p and not through(p) else None

    def through(p):
        return bool(shut) and sum(1 for q in p if at_shut(q)) * 15 > 90

    def near(a, b):
        return at_shut([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2])
    blocked = [None]
    path.shut = shut
    return path


def _nearest(path, p, pts, away=False):
    """Shortest way along the tracks from p to one of pts (the normal way)."""
    row = pts                                          # away: ordered so that the line goes on from the problem outwards
    if path.shut:
        close = _near_set(path.shut, 25)
        pts = [q for q in pts if not close(q)]
    near = sorted(pts, key=lambda q: rs.dist(p, q))
    # the closest ones, and some further away: the junction need not be the closest point
    cand = near[:14] + near[14:120:7] + near[120:300:10]
    best, size = None, 1e9
    for q in cand:
        if rs.dist(p, q) >= size:                      # even as the crow flies longer than the best way so far
            continue
        w = path(p, q)
        n = _len(w) if w else 1e9
        if n < size and (not away or _goes_on(w, row)):     # away: no turning back where it joins the normal way
            best, size = w, n
    return best


def _goes_on(way, row):
    if len(way) < 3:
        return True
    i = min(range(len(row)), key=lambda n: rs.dist(row[n], way[-1]))
    a, b, c, d = way[-3], way[-1], row[max(0, min(i, len(row) - 3))], row[min(i + 2, len(row) - 1)]
    k = 0.614                                          # a degree of longitude is shorter here
    return (b[0] - a[0]) * (d[0] - c[0]) + (b[1] - a[1]) * (d[1] - c[1]) * k * k > 0


def _off_runs(way, segs):
    """The pieces of a way that are not on the normal one (with the points where they join it)."""
    runs, cur, before = [], [], None
    close = _near_set([q for a, b in segs for q in _dense([a, b])], 24)
    for q in way + [None]:
        if q and (not close(q) or min(rs._seg_dist(q, a, b) for a, b in segs) > 14):
            cur = cur or ([before] if before else [])
            cur.append(q)
            continue
        if _len(cur) > 150:
            runs.append([[round(x, 5), round(y, 5)] for x, y in cur + ([q] if q else [])])
        cur, before = [], q
    return runs


def around(path, normal, site, segs):
    """Shortest way from the normal way before the problem to the normal way behind it."""
    best = None
    for before, after in _sides([_through(normal, site)], site):
        free = lambda pts: [p for p in pts if min(rs.dist(p, s) for s in path.shut) > 30]
        for p in free(before)[-12:]:
            for q in free(after)[:12]:
                w = path(p, q)
                if w and (best is None or _len(w) < _len(best)):
                    best = w
    return _off_runs(best, segs) if best and _len(best) < 2500 else []


def _spur(way, i, least=3):
    """Does the way run to point i and straight back on the same track? (a tram cannot turn round at a stop)"""
    lo, hi = i - 1, i + 1
    while lo >= 0 and hi < len(way):
        m = next((n for n in range(hi, min(hi + 4, len(way))) if rs.dist(way[lo], way[n]) < 12), None)
        if m is None:
            break
        lo, hi = lo - 1, m + 1
    return i - 1 - lo >= least                         # three points = more than 40 m


def plan(graph, normal, stops, closed, site=(), fix=(None, None), turns=()):
    """graph: track graph, normal: [[…]] normal way, stops: extra stops in order, each [lat, lon] or
    [[lat, lon], …] when the stop has platforms on several tracks (Landgericht: one in each branch),
    closed: [[…]] closed street, site: where the problem is, turns: ends of lines, a tram can turn round there. -> runs that leave the normal way."""
    segs = [(a, b) for r in normal for a, b in zip(r, r[1:])]
    if not graph or not segs:
        return []
    path = _finder(graph, closed)
    known = {}

    def quick(a, b):
        key = (*a[:2], *b[:2])
        if key not in known:
            known[key] = path(a, b)
        return known[key]
    quick.shut = path.shut
    far_ = lambda p: min(rs._seg_dist(p, a, b) for a, b in segs) > 60
    # a street is given by several of its points: those beside the normal way count, if there are any
    places = [([q for q in p['street'] if far_(q)] or p['street'][:1]) if isinstance(p, dict) else p if isinstance(p[0], (list, tuple)) else [p] for p in stops]
    # one of its platforms lies on the normal way: no stop of the way round
    on = [min(rs._seg_dist(p, a, b) for p in ps for a, b in segs) <= 60 for ps in places]
    # … but it tells in which branch its neighbour lies ("über Landgericht, Südring")
    for n, ps in enumerate(places):
        side = next((places[m] for m in (n + 1, n - 1) if 0 <= m < len(places) and on[m]), None)
        if side and not on[n] and len(ps) > 1:
            to = min(side, key=lambda p: min(rs._seg_dist(p, a, b) for a, b in segs))
            size = {tuple(p): _len(quick(p, to) or []) or 1e9 for p in ps}
            ps.sort(key=lambda p: size[tuple(p)])
    all_ = places
    places = [ps for ps, o in zip(places, on) if not o]
    site = list(site) or _mid_of(closed or [])
    # a named place on the normal way after the last (before the first) one of the way round: there it joins again
    k = [n for n, o in enumerate(on) if not o]
    last = ([places_[-1] for places_ in [[ps for ps, o in zip(all_, on) if o and all_.index(ps) > k[-1]]] if places_] if k else []) or ([fix[1]] if fix[1] else [])
    frst = ([places_[0] for places_ in [[ps for ps, o in zip(all_, on) if o and all_.index(ps) < k[0]]] if places_] if k else []) or ([fix[0]] if fix[0] else [])
    fix = (frst[0] if frst else None, last[0] if last else None)
    if not places:                                     # the named places are on the normal way anyway: just round the problem
        return around(quick, normal, site, segs) if stops and closed else []
    loop = lambda p: any(rs.dist(p, t) < 200 for t in turns)
    use, first = [0] * len(places), None
    for _ in range(12):
        way, at = _over(quick, normal, [ps[u] for ps, u in zip(places, use)], site, fix, graph)
        if first is None:
            first = way
        bad = next((n for n, i in enumerate(at) if (len(places[n]) > 1 or len(places) > 1) and _spur(way, i) and not loop(way[i])), None)
        if way and bad is None and len(places) == 1 and _spur(way, at[0]):
            break
        if way and bad is None:
            return _off_runs(way, segs)
        bad = bad if bad is not None else next((n for n, ps in enumerate(places) if len(ps) > use[n] + 1), None)
        if bad is None:
            break
        if use[bad] + 1 < len(places[bad]):            # the wrong platform: try the next one
            use[bad] += 1
        elif way and len(places) > 1:                  # none is on this way
            del places[bad], use[bad]
        else:
            break
    if len(places) == 1:                               # out one way and home another: the line turns round there
        for p in places[0]:
            way = _round_trip(graph, quick, normal, p, closed, site)
            if way:
                return _off_runs(way, segs)
    return [] if first and any(_spur(first, i) and not (len(places) > 1 and loop(first[i])) for i in at if i < len(first)) else _off_runs(first, segs) if first else []


def _round_trip(graph, path, normal, p, closed, site):
    """From the open side of the line to p and back to the open side by another way."""
    best = None
    for before, after in _sides([_through(normal, site)], site):
        for side in (before[::-1], after):
            h = _nearest(path, p, side)
            if not h or _len(h) < 250:
                continue
            other = _finder(graph, list(closed or []) + [h[12:]], far=True)
            t = _nearest(other, p, side)
            if t and rs.dist(t[-1], h[-1]) > 250 and not _spur(h[::-1] + t[1:], len(h) - 1) and (best is None or _len(h) + _len(t) < _len(best)):
                best = h[::-1] + t[1:]
    return best if best and _len(best) < 9000 else None


def beyond(normal, runs, site):
    """The trouble lies further out than the whole way round: the line turns back, its end is not served.
    -> [[…]] that end of the normal way, from where the line leaves it; [] for an ordinary way round."""
    out = []
    ends = [e for r in runs for e in (r[0], r[-1])]
    for r in normal if site and ends else []:
        d = _dense(r)
        at = [min(range(len(d)), key=lambda n: rs.dist(d[n], e)) for e in ends]
        if any(rs.dist(d[i], e) > 90 for i, e in zip(at, ends)):
            continue
        j, s = min(((n, s) for s in site for n in range(len(d))), key=lambda t: rs.dist(d[t[0]], t[1]))
        if rs.dist(d[j], s) > 700:
            continue
        if j > max(at) + 8:
            out.append(d[max(at):])
        elif j < min(at) - 8:
            out.append(d[:min(at) + 1][::-1])
    return out


def _first_touch(way, side, graph=None):
    """Joins the normal way at the first place it meets it, not further along."""
    segs = list(zip(side, side[1:]))
    if not way or not segs or min(rs._seg_dist(way[0], a, b) for a, b in segs) < 40:
        return way
    close = _near_set(_dense(side), 20)
    for i, q in enumerate(way[:-3]):
        if i > 2 and close(q) and min(rs._seg_dist(q, a, b) for a, b in segs) < 9:
            if _goes_on(way[:i + 1], side):
                return way[:i + 1]
            # can a tram go on outwards from here?
            k = min(range(len(side)), key=lambda n: rs.dist(side[n], q))
            on = side[min(k + 5, len(side) - 1)]
            w = rs.path_around(graph, way[max(0, i - 6)], on, set(), 600) if graph else None
            return way[:i + 1] if w and _len(w) < 90 + rs.dist(way[max(0, i - 6)], q) + rs.dist(q, on) * 1.3 else way
    return way


def _to_place(graph, normal, p, place):
    """From p to the normal way at a named place, although the closed street may reach up to there."""
    if not place:
        return None
    pts = [q for r in normal for q in _dense(r, 30) if min(rs.dist(q, x) for x in place) < 260]
    w = _nearest(_finder(graph, ()), p, pts) if pts else None
    return _first_touch(w, pts, graph) if w else None


def _over(path, normal, pts, site, fix=(None, None), graph=None):
    """-> (the way over the points from the normal way and back to it, [index of each point in it])"""
    mid, at = [], [0]
    for a, b in zip(pts, pts[1:]):
        p = path(a, b)
        if not p:
            return [], []
        mid += p[1:]
        at.append(len(mid))
    ends = []                                          # leave before the problem, come back behind it
    for before, after in _sides([_through(normal, site)], site):
        for x, y in ((before, after), (after, before)):
            out = lambda s: s[::-1] if s is before else s
            h, t = _nearest(path, pts[0], out(x), True), _nearest(path, pts[-1], out(y), True)
            if h and t:
                ends.append((_first_touch(h, out(x), graph), _first_touch(t, out(y), graph)))
    if any(fix):                                       # the message says where
        a, z = _to_place(graph, normal, pts[0], fix[0]), _to_place(graph, normal, pts[-1], fix[1])
        if a and z:
            ends = [(a, z)]
        elif a or z:
            far = lambda u, v: rs.dist(u[-1], v[-1]) > 200
            told = [(a or h, z or t) for e in ends for h, t in (e, e[::-1]) if far(a or h, z or t)] if len(pts) == 1 else [(a or h, z or t) for h, t in ends if far(a or h, z or t)]
            ends = told or ends
    if not ends:
        allp = [q for r in normal for q in _dense(r, 60)]
        h, t = _nearest(path, pts[0], allp), _nearest(path, pts[-1], allp)
        if not h or not t:
            return [], []
        ends = [(h, t)]
    head, tail = min(ends, key=lambda e: _len(e[0]) + _len(e[1]))
    return head[::-1] + mid + tail[1:], [len(head) - 1 + i for i in at]


def _remember(f):
    """The same message is asked for again and again; the server is small."""
    seen = {}

    def g(graph, *args):
        if not graph:
            return f(graph, *args)
        key = (repr(graph) if isinstance(graph, list) else id(graph), repr(args))
        if key not in seen:
            if len(seen) > 60:
                seen.clear()
            seen[key] = f(graph, *args)
        return copy.deepcopy(seen[key])
    return g


plan, new_end, along, bypassed, part, away = (_remember(f) for f in (plan, new_end, along, bypassed, part, away))
