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


_memo = {}


def usual(key, shapes):
    """shapes: [[…], …] -> the same without depot runs (joined from two of them when there is nothing else).
    Remembered: it is asked for with every request, and the server is small."""
    if not str(key).startswith('tram:') or 'N' in str(key):
        return shapes
    sig = tuple((len(s), *map(tuple, (s[0], s[len(s) // 2], s[-1]))) if s else () for s in shapes)
    hit = _memo.get(key)
    if not hit or hit[0] != sig:
        hit = _memo[key] = (sig, _usual(key, shapes))
    # the caller's own lists where a way is unchanged
    return [shapes[w] if isinstance(w, int) else w for w in hit[1]]


def _usual(key, shapes):
    """-> number of a way that stays as it is, or a new way"""
    ends = [depot_end(key, s) for s in shapes]
    good = [i for i, e in enumerate(ends) if e is None]
    odd = [i for i, e in enumerate(ends) if e is not None]
    if not odd or any(_len(shapes[i]) > 1500 for i in good):
        return good
    out = [_dense(shapes[i] if ends[i] == 0 else shapes[i][::-1]) for i in odd]    # all start at the depot
    cell = lambda p: (int(p[0] / .0004), int(p[1] / .00065))                       # about 44 m
    for i, a in enumerate(out):
        for b in out[i + 1:]:
            near = {(x + dx, y + dy) for x, y in map(cell, b) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
            j = next((n for n, p in enumerate(a) if cell(p) not in near), None)
            if not j or _len(a[j:]) < 800:
                continue
            # back to where they really part
            while j > 1 and min(rs.dist(a[j - 1], q) for q in b) > 30:
                j -= 1
            k = min(range(len(b)), key=lambda n: rs.dist(b[n], a[j - 1]))
            if _len(b[k:]) < 800:
                continue
            way = a[j - 1:][::-1] + b[k:]
            return [[[round(p[0], 5), round(p[1], 5)] for p in way]] + good
    return list(range(len(shapes)))
