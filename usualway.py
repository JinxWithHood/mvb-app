"""Depot runs are not the way of a line.

Early in the morning (and late at night) a "line 6 to Diesdorf" starts at the depot in Westerhüsen. Taken for
the usual way, the 6 would run through Buckau. Here such ways are recognised by where they begin or end; two
of them together still tell the real way: both leave the common piece from the depot at some point.
"""
import routesnap as rs

DEPOTS = {'Westerhüsen': (52.05621, 11.67834), 'Betriebshof Nord': (52.18817, 11.67094)}
HOME = {'tram:2': ('Westerhüsen',), 'tram:8': ('Westerhüsen',)}     # really end there


def _len(p):
    return sum(rs.dist(a, b) for a, b in zip(p, p[1:]))


def _dense(pl, step=25):
    out = []
    for a, b in zip(pl, pl[1:]):
        n = max(1, int(rs.dist(a, b) // step))
        out += [[a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n] for i in range(n)]
    return out + [list(pl[-1])]


def depot_end(key, pts):
    """0 / -1: this end of the way is a depot the line does not serve; None: a normal way."""
    if not str(key).startswith('tram:') or 'N' in str(key) or len(pts or []) < 2 or _len(pts) < 1500:
        return None
    for name, p in DEPOTS.items():
        if name in HOME.get(key, ()):
            continue
        for end in (0, -1):
            if rs.dist(pts[end], p) < 700:
                return end
    return None


def usual(key, shapes):
    """shapes: [[…], …] -> the same without depot runs (joined from two of them when there is nothing else)."""
    good = [s for s in shapes if depot_end(key, s) is None]
    odd = [s for s in shapes if depot_end(key, s) is not None]
    if not odd or any(_len(s) > 1500 for s in good):
        return good if odd else shapes
    out = [_dense(s if depot_end(key, s) == 0 else s[::-1]) for s in odd]          # all start at the depot
    for i, a in enumerate(out):
        for b in out[i + 1:]:
            segs = list(zip(b, b[1:]))
            j = next((n for n, p in enumerate(a) if min(rs._seg_dist(p, x, y) for x, y in segs) > 40), None)
            if not j or _len(a[j:]) < 800:
                continue
            fork = a[j - 1]
            k = min(range(len(b)), key=lambda n: rs.dist(b[n], fork))
            if _len(b[k:]) < 800:
                continue
            way = a[j - 1:][::-1] + b[k:]
            return [[[round(p[0], 5), round(p[1], 5)] for p in way]] + good
    return shapes
