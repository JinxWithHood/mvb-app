"""Störung als Kartenbild (PNG) – ein Ausschnitt der Live-Karte für Discord & Co.

render(item, lines, regular, tiles=None) zeichnet:
  * den Stadtplan (Esri Canvas, wie in der Live-Karte) – ohne Netz: nur Gleise/Linien als Hintergrund
  * alle anderen Linien blass, die betroffenen Linien kräftig auf ihrem NORMALEN Weg
  * die Sperrung (rot) und gepunktet den Weg, den die Linie JETZT fährt (bis zum Bildrand)
  * Kopf mit Linien und Art der Störung, Legende, Zeitstempel und Quellenangabe

item    – ein Eintrag aus /api/disruptions/map  ({'lines', 'closed', 'detour', 'stops', 'pins', 'kind', …})
lines   – {key: {'short', 'type', 'color', 'shapes': [[[lat, lon], …], …], 'stops': [[name, lat, lon], …]}}
regular – {key: [[[lat, lon], …], …]}  der normale Linienweg (Straßenbahn: OSM-Route), fehlt er: lines[key]
tiles   – tiles(layer, z, x, y) -> PNG/JPEG-Bytes oder None; layer 'base' | 'labels'
"""
import datetime
import io
import math
import re

import pin  # fonts + colour helpers

W, H = 1280, 720          # final size (16:9 – Discord shows it big)
SS = 2                    # vectors are drawn twice as big and scaled down: smooth lines
TILE = 256

RED = (220, 38, 38)
AMBER = (245, 158, 11)
GREEN = (22, 163, 74)
INK = (17, 24, 39)
MUTED = (100, 110, 122)
CARD = (255, 255, 255)

KIND_LABEL = {
    'blocked': 'Gleis blockiert', 'closure': 'Sperrung',    'parked': 'Falschparker',
    'accident': 'Unfall', 'police': 'Polizei-/Rettungseinsatz', 'construction': 'Bauarbeiten',
    'event': 'Veranstaltung', 'defect': 'Technische Störung', 'delay': 'Verzögerungen', 'weather': 'Unwetter', 'other': 'Störung',
}


def kind_name(item):
    return KIND_LABEL.get(item.get('kind') or 'other', 'Störung')


# ---------------------------------------------------------------- projection (Web Mercator, like the tiles)
def _wpx(lat, lon, z):
    s = TILE * (2 ** z)
    x = (lon + 180.0) / 360.0 * s
    sl = math.sin(math.radians(max(-85.0, min(85.0, lat))))
    y = (0.5 - math.log((1 + sl) / (1 - sl)) / (4 * math.pi)) * s
    return x, y


def _frame(pts, min_span_m=1400, pad=(120, 190, 120, 100)):
    """Zoom + top-left world pixel so that all pts fit into the picture (with room for the overlays)."""
    lat0, lat1 = min(p[0] for p in pts), max(p[0] for p in pts)
    lon0, lon1 = min(p[1] for p in pts), max(p[1] for p in pts)
    clat, clon = (lat0 + lat1) / 2, (lon0 + lon1) / 2
    # never closer than ~min_span_m across, so the place can be recognised
    dlat = min_span_m / 111320.0 / 2
    dlon = min_span_m / (111320.0 * math.cos(math.radians(clat))) / 2
    lat0, lat1 = min(lat0, clat - dlat * 0.56), max(lat1, clat + dlat * 0.56)
    lon0, lon1 = min(lon0, clon - dlon), max(lon1, clon + dlon)
    left, top, right, bottom = pad
    z = 16.0
    while z > 11:
        x0, y1 = _wpx(lat0, lon0, z)
        x1, y0 = _wpx(lat1, lon1, z)
        if x1 - x0 <= W - left - right and y1 - y0 <= H - top - bottom:
            break
        z -= 0.25
    x0, y1 = _wpx(lat0, lon0, z)
    x1, y0 = _wpx(lat1, lon1, z)
    cx = (x0 + x1) / 2 - (left - right) / 2
    cy = (y0 + y1) / 2 - (top - bottom) / 2
    return z, cx - W / 2, cy - H / 2


# ---------------------------------------------------------------- base map
def _base(z, ox, oy, tiles):
    """Stadtplan from tiles at an integer zoom, scaled to the (fractional) zoom of the picture."""
    from PIL import Image
    zi = int(math.ceil(z - 1e-9))
    f = 2 ** (z - zi)                                  # <= 1: tiles are drawn a little smaller
    img = None
    if tiles:
        bx, by = ox / f, oy / f                        # top-left in world pixels of zoom zi
        bw, bh = W / f, H / f
        canvas = Image.new('RGB', (int(math.ceil(bw)) + 1, int(math.ceil(bh)) + 1), (232, 234, 236))
        got = 0
        n = 2 ** zi
        if hasattr(tiles, 'prefetch'):
            tiles.prefetch([(la, zi, tx % n, ty) for la in ('base', 'labels')
                            for ty in range(int(by // TILE), int((by + bh) // TILE) + 1)
                            for tx in range(int(bx // TILE), int((bx + bw) // TILE) + 1) if 0 <= ty < n])
        for layer in ('base', 'labels'):
            for ty in range(int(by // TILE), int((by + bh) // TILE) + 1):
                for tx in range(int(bx // TILE), int((bx + bw) // TILE) + 1):
                    if not (0 <= ty < n):
                        continue
                    try:
                        raw = tiles(layer, zi, tx % n, ty)
                        if not raw:
                            continue
                        t = Image.open(io.BytesIO(raw)).convert('RGBA')
                    except Exception:
                        continue
                    px, py = int(round(tx * TILE - bx)), int(round(ty * TILE - by))
                    if layer == 'labels':
                        a = t.getchannel('A').point(lambda v: int(v * 0.8))
                        t.putalpha(a)
                    canvas.paste(t, (px, py), t)
                    got += layer == 'base'
        if got:
            img = canvas.resize((W, H), Image.LANCZOS, box=(0, 0, bw, bh))
    return img


# ---------------------------------------------------------------- drawing helpers
def _thin(pl, d=1.2):
    out = []
    for p in pl:
        if not out or abs(p[0] - out[-1][0]) + abs(p[1] - out[-1][1]) >= d:
            out.append(p)
    if len(pl) > 1 and out[-1] != pl[-1]:
        out.append(pl[-1])
    return out


def _clip(pl, box):
    """Pieces of a pixel polyline that touch box. The point before/after stays in, so a line
    that leaves the picture runs right up to its edge."""
    x0, y0, x1, y1 = box
    runs, cur = [], []
    for a, b in zip(pl, pl[1:]):
        if max(a[0], b[0]) < x0 or min(a[0], b[0]) > x1 or max(a[1], b[1]) < y0 or min(a[1], b[1]) > y1:
            if cur:
                runs.append(cur)
            cur = []
            continue
        if not cur:
            cur = [a]
        cur.append(b)
    if cur:
        runs.append(cur)
    return runs


def _dots(pl, step):
    """Points every `step` pixels along a polyline."""
    out, left = [], 0.0
    for a, b in zip(pl, pl[1:]):
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        t = left
        while t < seg:
            out.append((a[0] + (b[0] - a[0]) * t / seg, a[1] + (b[1] - a[1]) * t / seg))
            t += step
        left = t - seg
    return out


def _line(d, pl, color, w, dash=None):
    if len(pl) < 2:
        return
    if not dash:
        d.line(pl, fill=color, width=int(w), joint='curve')
        r = w / 2
        for x, y in (pl[0], pl[-1]):
            d.ellipse((x - r, y - r, x + r, y + r), fill=color)
        return
    on, off = dash
    pos, draw = 0.0, True
    left = on
    for (ax, ay), (bx, by) in zip(pl, pl[1:]):
        seg = math.hypot(bx - ax, by - ay)
        t = 0.0
        while seg - t > 1e-6:
            step = min(left, seg - t)
            if draw:
                sx, sy = ax + (bx - ax) * t / seg, ay + (by - ay) * t / seg
                ex, ey = ax + (bx - ax) * (t + step) / seg, ay + (by - ay) * (t + step) / seg
                if on <= w * 0.2:                       # "dots": round caps
                    r = w / 2
                    d.ellipse((sx - r, sy - r, sx + r, sy + r), fill=color)
                else:
                    d.line([(sx, sy), (ex, ey)], fill=color, width=int(w))
                    r = w / 2
                    for x, y in ((sx, sy), (ex, ey)):
                        d.ellipse((x - r, y - r, x + r, y + r), fill=color)
            t += step
            left -= step
            if left <= 1e-6:
                draw = not draw
                left = on if draw else off
        pos += seg


class _Grid:
    """Which labels have a point within `near` pixels? (hash grid)"""

    def __init__(self, near):
        self.near, self.cells = near, {}

    def add(self, pts, label):
        for q in pts:
            self.cells.setdefault((int(q[0] // self.near), int(q[1] // self.near)), []).append((q[0], q[1], label))

    def at(self, q):
        gx, gy, n2 = int(q[0] // self.near), int(q[1] // self.near), self.near ** 2
        return {c for i in (-1, 0, 1) for j in (-1, 0, 1) for a, b, c in self.cells.get((gx + i, gy + j), ())
                if (q[0] - a) ** 2 + (q[1] - b) ** 2 < n2}


def _dp(pl, eps):
    """Fewer points, same line: otherwise many tiny pieces look jagged."""
    if len(pl) < 3:
        return list(pl)
    (ax, ay), (bx, by) = pl[0], pl[-1]
    L = math.hypot(bx - ax, by - ay)
    far, at = -1, 0
    for i in range(1, len(pl) - 1):
        x, y = pl[i]
        e = abs((bx - ax) * (ay - y) - (ax - x) * (by - ay)) / L if L > 1e-6 else math.hypot(x - ax, y - ay)
        if e > far:
            far, at = e, i
    return _dp(pl[:at + 1], eps)[:-1] + _dp(pl[at:], eps) if far > eps else [pl[0], pl[-1]]


def _one_track(runs, ways, near):
    """A closed street comes as many snippets and two carriageways. One clean line instead: the
    stretch of the tram line inside it, or else the snippets joined together."""
    runs = [r for r in runs if len(r) > 1]
    if not runs:
        return []
    ext = lambda pts: math.hypot(max(p[0] for p in pts) - min(p[0] for p in pts), max(p[1] for p in pts) - min(p[1] for p in pts))
    shut = _Grid(near)
    for r in runs:
        shut.add(_dots(r, near / 3), 1)
    best = []
    for w in ways:
        cur, gap = [], 0
        for q in _dots(w, near / 4) + [None]:
            if q and shut.at(q):
                cur.append(q)
                gap = 0
                continue
            gap += 1
            if q and cur and gap < 12:
                cur.append(q)
                continue
            cur = cur[:len(cur) - gap + 1] if gap > 1 else cur
            if len(cur) > 1 and (not best or ext(cur) > ext(best)):
                best = cur
            cur, gap = [], 0
    if best and ext(best) > 0.55 * ext([p for r in runs for p in r]):
        return [best]
    out, done = [], _Grid(near * .8)                   # streets without tram: join the snippets, one side only
    for r in sorted(runs, key=lambda r: -ext(r)):
        cur = []
        for q in _dots(r, 4 * SS) + [r[-1], None]:
            if q and not done.at(q):
                cur.append(q)
            elif cur:
                if len(cur) > 1:
                    out.append(cur)
                cur = []
        done.add(_dots(r, 4 * SS) + [r[-1]], 1)
    joined = True
    while joined and len(out) > 1:
        joined = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i], out[j]
                for x, y in ((a, b), (a, b[::-1]), (a[::-1], b), (a[::-1], b[::-1])):
                    if math.hypot(x[-1][0] - y[0][0], x[-1][1] - y[0][1]) < near * 1.6:
                        out[i] = x + y
                        del out[j]
                        joined = True
                        break
                if joined:
                    break
            if joined:
                break
    return out


def _mid(pl):
    total = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pl, pl[1:]))
    half, acc = total / 2, 0.0
    for a, b in zip(pl, pl[1:]):
        s = math.hypot(b[0] - a[0], b[1] - a[1])
        if acc + s >= half and s:
            t = (half - acc) / s
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        acc += s
    return pl[len(pl) // 2]


def _chip(d, x, y, text, fill, fg, font, pad=10, r=None, anchor='mm', outline=None):
    tw = d.textlength(text, font=font)
    bb = font.getbbox('Hg')
    th = bb[3] - bb[1]
    w_, h_ = tw + 2 * pad, th + pad * 1.25
    if anchor == 'mm':
        box = (x - w_ / 2, y - h_ / 2, x + w_ / 2, y + h_ / 2)
    else:                                              # 'lt'
        box = (x, y, x + w_, y + h_)
    d.rounded_rectangle(box, radius=r if r is not None else h_ / 2, fill=fill, outline=outline, width=2 * SS if outline else 0)
    d.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), text, font=font, fill=fg, anchor='mm')
    return box


def _warn_icon(d, x, y, s, color):
    """Little warning triangle (the pin of the live map)."""
    d.ellipse((x - s, y - s, x + s, y + s), fill=color, outline=(255, 255, 255), width=int(s * 0.18))
    k = s * 0.55
    d.polygon([(x, y - k * 1.05), (x - k, y + k * 0.75), (x + k, y + k * 0.75)], fill=(255, 255, 255))
    d.line([(x, y - k * 0.4), (x, y + k * 0.18)], fill=color, width=max(2, int(s * 0.16)))
    rr = s * 0.08
    d.ellipse((x - rr, y + k * 0.42 - rr, x + rr, y + k * 0.42 + rr), fill=color)


def _clean_stop(n):
    n = re.sub(r'^Magdeburg,\s*', '', str(n or ''))
    return re.sub(r'\s*\((Tram|Bus|Tram/Bus)\)\s*$', '', n, flags=re.I)


# ---------------------------------------------------------------- the picture
def render(item, lines, regular=None, tiles=None, now=None, sample=False):
    from PIL import Image, ImageDraw

    regular = regular or {}
    keys = [k for k in (item.get('lines') or []) if k in lines or k in regular]
    closed = [run for runs in (item.get('closed') or {}).values() for run in runs if len(run) >= 1]
    detour = {k: [r for r in runs if len(r) >= 2] for k, runs in {**(item.get('planned') or {}), **(item.get('detour') or {})}.items()}
    told = {k for k in item.get('planned') or {} if not (item.get('detour') or {}).get(k)}   # way from the text, not seen live yet
    oneway = str(item.get('oneway') or '') if (told or item.get('skipped')) and not (item.get('detour') or {}) else ''
    named = item.get('stops') or []
    pins = item.get('pins') or []

    # close-up of the place itself: the closed part and what lies around it. A long way round
    # simply leaves the picture, its dots run up to the edge.
    slow = [run for runs in (item.get('slow') or {}).values() for run in runs if len(run) > 1]
    core = [p for run in closed or slow for p in run] or [[p['lat'], p['lon']] for p in pins] or [[q['lat'], q['lon']] for q in named]
    if core:
        mid = [(min(p[i] for p in core) + max(p[i] for p in core)) / 2 for i in (0, 1)]

        def near_core(p, m=1250):
            return math.hypot((p[0] - mid[0]) * 111320, (p[1] - mid[1]) * 111320 * math.cos(math.radians(mid[0]))) < m
        # a new end of the line, or a loop that is not too big, is shown whole; else a close-up
        focus = list(core)
        for k, runs in detour.items():
            for r in runs:
                whole = max(math.hypot((p[0] - mid[0]) * 111320, (p[1] - mid[1]) * 68300) for p in r) < (9500 if k in (item.get('ends') or {}) else 3600 if k in (item.get('planned') or {}) else 2200)
                focus += r if whole else [p for p in r if near_core(p)]
        focus += [p for runs in (item.get('cut') or {}).values() for r in runs for p in r if near_core(p, 3000 if not closed else 1250)]
        focus += [[p['lat'], p['lon']] for p in pins]
        if not closed:
            focus += [[q['lat'], q['lon']] for q in named if near_core([q['lat'], q['lon']])]
    else:
        focus = [p for runs in detour.values() for r in runs for p in r]
    if not focus:                                      # nothing to point at: show the affected lines whole
        focus = [p for k in keys for sh in (regular.get(k) or lines.get(k, {}).get('shapes') or []) for p in sh]
    if not focus:
        focus = [[52.1306, 11.6290]]                   # Magdeburg, Hauptbahnhof
    z, ox, oy = _frame(focus)

    def px(p):
        x, y = _wpx(p[0], p[1], z)
        return ((x - ox) * SS, (y - oy) * SS)

    box = (-60 * SS, -60 * SS, (W + 60) * SS, (H + 60) * SS)

    def proj(pl):
        return [r for r in _clip(_thin([px(p) for p in pl], 1.5 * SS), box)]

    base = _base(z, ox, oy, tiles)
    have_map = base is not None
    if base is None:
        base = Image.new('RGB', (W, H), (238, 240, 242))
    over = Image.new('RGBA', (W * SS, H * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)

    # no Stadtplan: all lines in light grey give at least the shape of the city
    if not have_map:
        for k, l in lines.items():
            for sh in l.get('shapes') or []:
                for r in proj(sh):
                    _line(d, r, (205, 209, 214, 255), 9 * SS)

    # the other lines: faint, in their colours (like the live map behind the message)
    for k, l in sorted(lines.items(), key=lambda kv: 0 if kv[1].get('type') == 'bus' else 1):
        if k in keys:
            continue
        c = pin._rgb(l.get('color'))
        w = (5 if l.get('type') == 'tram' else 3.5) * SS
        for sh in l.get('shapes') or []:
            for r in proj(sh):
                _line(d, r, (148, 156, 166, 95), w)      # grey: only the affected lines have colour

    # the affected lines on their NORMAL way: white casing, then the colour
    # Trams and buses in one message: only the trams are drawn. How the buses go round is not known, and
    # their usual way would run straight through the closed street. (They stay in the head of the picture.)
    trams = [k for k in keys if k.startswith('tram:') and (regular.get(k) or (lines.get(k) or {}).get('shapes'))]
    aff = []
    for k in trams or keys:
        l = lines.get(k) or {}
        segs = regular.get(k) or l.get('shapes') or []
        c = pin._rgb(l.get('color') or '#64748b')
        w = (8 if (l.get('type') or k.split(':')[0]) == 'tram' else 6) * SS
        aff.append((k, l, c, w, [r for sh in segs for r in proj(sh)]))
    lcol = {k: c for k, l, c, w, runs in aff}
    mpp = 156543.03 * math.cos(math.radians(52.12)) / 2 ** z / SS      # metres per (big) pixel
    cl_pts = [px(p) for run in closed for p in run]

    # the part of its normal way a line does NOT use right now (compared with the live route;
    # only stretches that belong to this diversion / closure)
    off = {}
    for k, l, c, w, runs in aff:
        if k not in regular or not detour.get(k) or k in told:
            continue
        live = _Grid(max(25 / mpp, 5 * SS))
        for sh in l.get('shapes') or []:
            for r in proj(sh):
                live.add(_dots(r, live.near / 2), k)
        if not live.cells:
            continue
        ends = [px(run[e]) for run in detour[k] for e in (0, -1)]
        gone = off[k] = _Grid(6 * SS)
        for r in runs:
            cur = []
            for q in _dots(r, 3 * SS) + [None]:
                if q and not live.at(q):
                    cur.append(q)
                    continue
                if len(cur) > 3 and (
                        any(math.hypot(e[0] - g[0], e[1] - g[1]) < 200 / mpp for e in ends for g in (cur[0], cur[-1]))
                        or any(math.hypot(e[0] - g[0], e[1] - g[1]) < 40 / mpp for e in cl_pts for g in cur[::3])):
                    gone.add(cur, k)
                cur = []

    # announced: show it as it will be - the stretch between leaving and coming back is not used then
    # (one direction only: the other one still runs there, so it stays in the line's colour)
    for k, gone_ in (item.get('cut') or {}).items():
        if k in lcol and not (item.get('detour') or {}).get(k):
            off[k] = _Grid(6 * SS)
            for r in gone_:
                off[k].add(_dots([px(p) for p in r], 3 * SS)[4:], k)
    if told and not oneway:
        for k, l, c, w, runs in aff:
            if k not in told or k in off:
                continue
            gone = _Grid(6 * SS)
            for run in detour.get(k) or []:
                a_, b_ = px(run[0]), px(run[-1])
                for sh in regular.get(k) or l.get('shapes') or []:
                    way = _dots([px(p) for p in sh], 3 * SS)
                    if len(way) < 2:
                        continue
                    i, j = (min(range(len(way)), key=lambda n: math.hypot(way[n][0] - e[0], way[n][1] - e[1])) for e in (a_, b_))
                    if all(math.hypot(way[n][0] - e[0], way[n][1] - e[1]) < 60 / mpp for n, e in ((i, a_), (j, b_))):
                        gone.add(way[min(i, j) + 2:max(i, j) - 1], k)
            if gone.cells:
                off[k] = gone

    # how the lines run NOW: from the point where a line leaves its normal way until it is back on it -
    # or up to the edge of the picture. Only what the live timetable really shows (detour), never guessed.
    # Lines that share a way round share its dots: the colours take turns.
    glow = tuple(int(v * .35 + 255 * .65) for v in AMBER) + (255,)
    now_dots, taken_dots = [], _Grid(8.5 * SS)          # now_dots: [x, y, [lines]]
    round_ = _Grid(9 * SS)
    for k, l, c, w, runs in aff:
        own = _Grid(max(14 / mpp, 5 * SS))             # its normal way
        for r in runs:
            own.add(_dots(r, own.near / 2), k)
        det = _Grid(max(40 / mpp, 8 * SS))             # where the timetable says it is diverted
        for run in detour.get(k) or []:
            for r in proj(run):
                det.add(_dots(r, det.near / 2), k)
        # follow the live way from the very point where it leaves the normal one
        found = []
        for sh in l.get('shapes') or [] if det.cells else []:
            for r in proj(sh):
                cur, before = [], None
                for q in _dots(r, 4 * SS) + [None]:
                    if q and not own.at(q):
                        cur = cur or ([before] if before else [])
                        cur.append(q)
                        continue
                    if len(cur) > 3 and any(det.at(p) for p in cur[1:]):
                        found.append(cur + ([q] if q else []))
                    cur, before = [], q
        if det.cells and not found:
            found = [r for run in detour[k] for r in proj(run)]
        for run in sorted(found, key=len, reverse=True):
            for r in (run,):
                _line(d, r, glow, 17 * SS)
                round_.add(_dots(r, 4 * SS), k)
                for q in _dots(r, 10 * SS):
                    hits = taken_dots.at(q)
                    for i in hits:
                        if k not in now_dots[i][2]:
                            now_dots[i][2].append(k)
                    if not hits:
                        taken_dots.add([q], len(now_dots))
                        now_dots.append([q[0], q[1], [k]])

    # the normal ways: line colour (several lines on one track: coloured stripes in turn), red where
    # none of the affected lines runs at the moment
    where = _Grid(max(12 / mpp, 5 * SS))
    for k, l, c, w, runs in aff:
        for r in runs:
            where.add(_dots(r, 4 * SS), k)
    where_wide = _Grid(max(60 / mpp, 10 * SS))
    for k, l, c, w, runs in aff:
        for r in runs:
            where_wide.add(_dots(r, 20 / mpp), k)
    unused, pieces = [], []
    for k, l, c, w, runs in aff:
        for r in runs:
            cur, state = [], None
            for q in _dots(r, 3 * SS) + [None]:
                new = None
                if q:
                    here = [o for o in lcol if o in where.at(q)]
                    if here and here[0] == k:          # the first line draws for all of them
                        on = tuple(o for o in here if not (o in off and off[o].at(q)))
                        new = on or (None if round_.at(q) - set(here) else ('red',))
                if new != state:
                    if state and len(cur) > 1:
                        pieces.append((state, cur, w))
                    cur, state = cur[-1:], new
                if q:
                    cur.append(q)
    for state, cur, w in pieces:
        _line(d, _dp(cur, .8 * SS), (255, 255, 255, 235), w + 5 * SS)
    for state, cur, w in pieces:
        if state == ('red',):
            _line(d, _dp(cur, .8 * SS), RED + (255,), w)
            unused += cur
        elif len(state) == 1:
            _line(d, _dp(cur, .8 * SS), lcol[state[0]] + (255,), w)
        else:
            _line(d, _dp(cur, .8 * SS), lcol[state[0]] + (255,), w)
            for n, a in enumerate(range(0, len(cur) - 1, 9)):
                d.line(_dp(cur[a:a + 10], .8 * SS), fill=lcol[state[n % len(state)]] + (255,), width=int(w), joint='curve')

    # stops of the affected lines (small white dots)
    seen = set()
    for k, l, c, w, runs in aff:
        for n, la, lo in l.get('stops') or []:
            x, y = px((la, lo))
            if not (0 < x < W * SS and 0 < y < H * SS) or (round(x), round(y)) in seen:
                continue
            if not where_wide.at((x, y)):              # a stop of an odd run, not on the way that is drawn
                continue
            seen.add((round(x), round(y)))
            rr = 4.2 * SS
            d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(255, 255, 255, 255), outline=(40, 44, 52, 255), width=int(1.6 * SS))

    for i, (x, y, ks) in enumerate(now_dots):
        rr = 4 * SS
        if where.at((x, y)) and not any(o in off and off[o].at((x, y)) for o in where.at((x, y))):
            d.ellipse((x - rr - 2 * SS, y - rr - 2 * SS, x + rr + 2 * SS, y + rr + 2 * SS), fill=(255, 255, 255, 255))
        ks = [o for o in lcol if o in ks]
        d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=lcol[ks[i % len(ks)]] + (255,))

    if oneway:
        done_ = _Grid(26 * SS)
        for k in lcol:
            for run in detour.get(k) or []:
                for r in proj(run):
                    ds = _dots(r, 6 * SS)
                    for n in range(14, len(ds) - 6, 20):
                        x, y = ds[n]
                        if done_.at((x, y)):
                            continue
                        done_.add([(x, y)], 1)
                        a_ = math.atan2(ds[n + 2][1] - ds[n - 2][1], ds[n + 2][0] - ds[n - 2][0])
                        tip = lambda f, t: (x + math.cos(a_ + t) * f * SS, y + math.sin(a_ + t) * f * SS)
                        d.polygon([tip(15, 0), tip(12, 2.45), tip(5, math.pi), tip(12, -2.45)], fill=(255, 255, 255, 255))
                        d.polygon([tip(11.5, 0), tip(9, 2.45), tip(3.5, math.pi), tip(9, -2.45)], fill=INK + (255,))

    # it only takes longer here: an amber glow, the line itself stays visible (nothing is closed)
    if slow:
        glow = Image.new('RGBA', over.size, (0, 0, 0, 0))
        g = ImageDraw.Draw(glow)
        for col, wd in ((AMBER + (255,), 27), ((255, 255, 255, 255), 18), ((0, 0, 0, 0), 11)):
            for run in slow:
                for r in proj(run):
                    _line(g, r, col, wd * SS)
        over.alpha_composite(glow)

    # the closed part: a red band with a dotted core
    cl_runs = _one_track([r for run in closed for r in proj(run)], [r for *_, rs_ in aff for r in rs_], max(26 / mpp, 9 * SS))
    if item.get('closedAt') and len(closed) > 1:       # a stop with tracks in two streets: each of them
        cl_runs = [r for run in closed for r in _one_track(proj(run), [r for *_, rs_ in aff for r in rs_], max(26 / mpp, 9 * SS))]
    for r in cl_runs:
        r = _dp(r, .8 * SS)
        _line(d, r, tuple(int(v * .35 + 255 * .65) for v in RED) + (255,), 22 * SS)
        _line(d, r, (255, 255, 255, 255), 12 * SS)
    for r in cl_runs:
        _line(d, _dp(r, .8 * SS), RED + (255,), 8 * SS, dash=(0.1, 12 * SS))
    pin_px = [_mid(max(cl_runs, key=len))] if cl_runs and not any(p.get('spot') for p in pins) else [px((p['lat'], p['lon'])) for p in pins[:1]]
    for run in closed:
        if len(run) == 1:
            x, y = px(run[0])
            rr = 12 * SS
            d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=RED + (255,), outline=(255, 255, 255, 255), width=3 * SS)

    hy_free = 130 * SS                                 # below the head card
    f_lab = pin._font('Bold', 15 * SS)
    f_stop = pin._font('SemiBold', 15 * SS)
    taken = [(x - 6 * SS, y - 6 * SS, x + 6 * SS, y + 6 * SS) for x, y, _ in now_dots]
    taken.append((0, (H - 262 - (26 if item.get('ends') else 0)) * SS, 304 * SS, H * SS))    # the legend's corner

    # stops on the closed part: not served right now (white dot, red ring)
    cl_px = [q for r in cl_runs for q in _dots(r, 6 * SS)] or [q for run in closed for r in proj(run) for q in r]
    named_set = {_clean_stop(x.get('name')) for x in named}
    skipped = []
    for k, l, c, w, runs in aff:
        for n, la, lo in l.get('stops') or []:
            x, y = px((la, lo))
            if _clean_stop(n) in named_set or not (0 < x < W * SS and 0 < y < H * SS):
                continue
            if cl_px and min(math.hypot(x - q[0], y - q[1]) for q in cl_px) < 14 * SS:
                if all(math.hypot(x - a_, y - b_) > 10 * SS for a_, b_, _ in skipped):
                    skipped.append((x, y, _clean_stop(n)))
    # better than looking at the map: what the live trips say (served on the way round / left out)
    sv = {_clean_stop(t[0]): px(t[1:3]) for k in keys for t in (item.get('served') or {}).get(k) or [] if t[1] is not None}
    sk = {_clean_stop(t[0]): px(t[1:3]) for k in keys for t in (item.get('skipped') or {}).get(k) or [] if t[1] is not None}
    sk = {n: p for n, p in sk.items() if n not in sv}  # another line may still call there
    # left out by one line, but another affected line still stops there: say which one is missing
    partly = {}
    ways_ = {k: _Grid(40 / mpp) for k in lcol}
    for k, g_ in ways_.items():
        for sh in (lines.get(k) or {}).get('shapes') or []:
            for r in proj(sh):
                g_.add(_dots(r, 20 / mpp), k)
    lacks = {}
    for k in lcol:
        for t in (item.get('skipped') or {}).get(k) or []:
            lacks.setdefault(_clean_stop(t[0]), []).append(k)
    final = {}
    for k, ns_ in (item.get('ends') or {}).items():
        for n in ns_:
            final.setdefault(_clean_stop(n), []).append(str((lines.get(k) or {}).get('short') or k.split(':', 1)[-1]))
    for n, who in final.items():
        half = [f"{(lines.get(k) or {}).get('short') or k.split(':', 1)[-1]} {t[0]}" for k, two in (item.get('split') or {}).items() for t in two if _clean_stop(t[2]) == n]
        partly[n] = 'Endstation ' + ', '.join(half) if half else 'Endstation' + (f" {', '.join(who)}" if len(aff) > 1 else '')
    for n in sv:                                       # extra stop for one line, left out by another
        if lacks.get(n) and n not in final:
            partly[n] = 'ohne ' + ', '.join(str((lines.get(k) or {}).get('short') or k.split(':', 1)[-1]) for k in lacks[n])
    for n, p in sk.items():
        without = lacks.get(n) or []
        still = [k for k, g_ in ways_.items() if k not in without and g_.at(p)
                 and any(_clean_stop(t[0]) == n for t in (lines.get(k) or {}).get('stops') or [])]
        if still and n not in final:
            partly[n] = 'ohne ' + ', '.join(str((lines.get(k) or {}).get('short') or k.split(':', 1)[-1]) for k in without)
    inside = lambda p: 0 < p[0] < W * SS and 0 < p[1] < H * SS
    if sv or sk:
        skipped = [(p[0], p[1], n) for n, p in sk.items() if inside(p) and n not in named_set]
    served = [(p[0], p[1], n) for n, p in sv.items() if inside(p) and n not in named_set]
    # the same stop in another branch, for another line (Landgericht): a ring with its name there too
    shown = [(n, (x, y)) for x, y, n in served] + [(_clean_stop(q.get('name')), px((q['lat'], q['lon']))) for q in named]
    for k in keys:
        for t in (item.get('served') or {}).get(k) or []:
            n, p = _clean_stop(t[0]), px(t[1:3]) if t[1] is not None else None
            if p and inside(p) and all(n != m or math.hypot(p[0] - q[0], p[1] - q[1]) * mpp > 60 * 1 for m, q in shown):
                served.append((p[0], p[1], n))
                shown.append((n, p))
    for x, y, n in served:
        rr = 7.5 * SS
        d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(255, 255, 255, 255), outline=GREEN + (255,), width=int(3.4 * SS))
        taken.append((x - rr, y - rr, x + rr, y + rr))
    for x, y, n in skipped:
        rr = 6 * SS
        d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(255, 255, 255, 255), outline=(AMBER if n in partly or oneway else RED) + (255,), width=int(3 * SS))
        taken.append((x - rr, y - rr, x + rr, y + rr))

    def free(b):
        return all(b[2] < a or b[0] > c_ or b[3] < bb or b[1] > e for a, bb, c_, e in taken) and \
            b[0] > 8 * SS and b[2] < (W - 8) * SS and b[1] > (hy_free) and b[3] < (H - 70) * SS

    pcol = RED if item.get('critical') or item.get('kind') in ('accident', 'police') else AMBER
    for x, y in pin_px:                                # keep the pin's place free for the labels
        taken.append((x - 20 * SS, y - 56 * SS, x + 20 * SS, y))

    # labels on the closure / diversion
    for street, runs in (item.get('closed') or {}).items():
        long_ = max((r for r in runs if len(r) >= 2), key=len, default=None)
        if not long_:
            continue
        x, y = _mid(max(cl_runs, key=len)) if cl_runs and len(item['closed']) == 1 else _mid([px(p) for p in long_])
        shut_ = re.search(r'sperr|einbahn|nicht (?:befahrbar|passierbar)|bauarbeit|baustelle|neubau', f"{item.get('title')} {item.get('desc')}", re.I)
        text = f"{'Sperrung' if shut_ else kind_name(item)} {street}".strip()
        tw = d.textlength(text, font=f_lab) / 2 + 12 * SS
        side = tw / SS + 18
        for dx, dy in ((0, -30), (0, 30), (0, -56), (0, 56), (-side, -8), (side, 8), (-side, -34), (side, 34), (-side - 25, -10), (-side - 25, 22), (side + 45, -20), (side + 45, 20), (-60, -70), (60, 70),
                       (-side - 20, -46), (side + 20, -46), (-side - 20, -80), (side + 20, -80), (-side - 20, 60), (side + 20, 60)):
            cx_, cy_ = x + dx * SS, y + dy * SS
            if free((cx_ - tw, cy_ - 15 * SS, cx_ + tw, cy_ + 15 * SS)):
                taken.append(_chip(d, cx_, cy_, text, RED + (255,), (255, 255, 255), f_lab, pad=11 * SS))
                break
    for street, runs in (item.get('slow') or {}).items():
        x, y = _mid([px(p) for p in max(runs, key=len)])
        text = f'Verzögerungen {street}' if item.get('kind') == 'delay' else f'{kind_name(item)} {street}'
        tw = d.textlength(text, font=f_lab) / 2 + 12 * SS
        side = tw / SS + 26
        for dx, dy in ((side, 0), (-side, 0), (side, 34), (-side, 34), (side, -34), (-side, -34), (side, 70), (-side, 70), (0, 60), (0, -90)):
            cx_, cy_ = x + dx * SS, y + dy * SS
            if free((cx_ - tw, cy_ - 15 * SS, cx_ + tw, cy_ + 15 * SS)):
                taken.append(_chip(d, cx_, cy_, text, AMBER + (255,), INK, f_lab, pad=11 * SS))
                break
    # stops the message names: big dots + names
    for s in named:
        x, y = px((s['lat'], s['lon']))
        if not (0 < x < W * SS and 0 < y < H * SS):
            continue
        rr = 7 * SS
        d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=(255, 255, 255, 255), width=int(3 * SS),
                  outline=(GREEN if _clean_stop(s.get('name')) in sv else AMBER if _clean_stop(s.get('name')) in partly or (oneway and _clean_stop(s.get('name')) in sk) else RED if _clean_stop(s.get('name')) in sk else INK) + (255,))
        taken.append((x - rr, y - rr, x + rr, y + rr))
    for s in named:
        x, y = px((s['lat'], s['lon']))
        name = _clean_stop(s.get('name'))
        name += f' ({partly[name]})' if name in partly else ''
        tw = d.textlength(name, font=f_stop)
        for dx, dy in ((14, 6), (14, -20), (-14 - tw / SS, 6), (-14 - tw / SS, -20), (-tw / SS / 2, 30), (-tw / SS / 2, -34),
                       (18, 6), (-18 - tw / SS, 6), (14, 26), (-14 - tw / SS, 26), (26, 6), (-26 - tw / SS, 6), (26, -14), (-26 - tw / SS, -14)):
            b = (x + dx * SS - 3 * SS, y + dy * SS - 16 * SS, x + dx * SS + tw + 3 * SS, y + dy * SS + 4 * SS)
            if free(b):
                d.text((x + dx * SS, y + dy * SS), name, font=f_stop, fill=INK + (255,), anchor='ls',
                       stroke_width=int(4 * SS), stroke_fill=(255, 255, 255, 255))
                taken.append(b)
                break

    if item.get('closedAt') and cl_px:                 # the closed stop itself gets its name first
        skipped.sort(key=lambda t: min(math.hypot(t[0] - q[0], t[1] - q[1]) for q in cl_px) > 14 * SS)
    for x, y, name, ink in [(*t, (127, 29, 29)) for t in skipped[:2] if item.get('closedAt')] + [(*t, (20, 83, 45)) for t in served] + [(*t, (127, 29, 29)) for t in (skipped[2:] if item.get('closedAt') else skipped)]:
        f_skip = pin._font('SemiBold' if ink[1] > 80 else 'Medium', (14.5 if ink[1] > 80 else 13.5) * SS)
        extra = f'({partly[name]})' if name in partly else ''
        done = False
        for rows in ([f'{name} {extra}'.strip()], [name, extra]) if extra else ([name],):   # little room: two lines
            tw = max(d.textlength(t, font=f_skip) for t in rows)
            up = 17 * (len(rows) - 1)
            for dx, dy in ((13, 5), (-13 - tw / SS, 5), (13, -14), (-13 - tw / SS, -14), (13, 24), (-13 - tw / SS, 24),
                           (-tw / SS / 2, 30), (-tw / SS / 2, -20 - up), (27, 5), (-27 - tw / SS, 5), (27, -14), (-27 - tw / SS, -14)):
                b = (x + dx * SS - 3 * SS, y + dy * SS - 14 * SS, x + dx * SS + tw + 3 * SS, y + (dy + up + 4) * SS)
                if free(b):
                    for n, t in enumerate(rows):
                        d.text((x + dx * SS, y + (dy + 17 * n) * SS), t, font=f_skip, fill=ink + (255,), anchor='ls',
                               stroke_width=int(3.5 * SS), stroke_fill=(255, 255, 255, 255))
                    taken.append(b)
                    done = True
                    break
            if done:
                break

    # 'Umleitung' chip with the numbers of the lines that go this way
    f_no = pin._font('Bold', 14 * SS)
    ways = {}
    for x, y, ks in now_dots:
        if 0 < x < W * SS and hy_free < y < (H - 70) * SS:
            ways.setdefault(tuple(o for o in lcol if o in ks), []).append((x, y))
    for ks, pts in sorted(ways.items(), key=lambda kv: -len(kv[1])):
        if len(pts) < 8:
            continue
        nos = [str((lines.get(o) or {}).get('short') or o.split(':', 1)[-1]) for o in ks]
        bws = [max(d.textlength(t, font=f_no) + 12 * SS, 25 * SS) for t in nos]
        lab_w = d.textlength('Umleitung', font=f_lab)
        full = lab_w + 20 * SS + sum(bws) + 4 * SS * len(bws)
        done = False
        for part in (.5, .35, .65, .2, .8):
            x, y = pts[int((len(pts) - 1) * part)]
            for dx, dy in ((0, -30), (0, 30), (full / SS / 2 + 16, 0), (-full / SS / 2 - 16, 0), (full / SS / 2 + 16, -26),
                           (-full / SS / 2 - 16, 26), (full / SS / 2 + 16, 26), (-full / SS / 2 - 16, -26)):
                cx_, cy_ = x + dx * SS, y + dy * SS
                b = (cx_ - full / 2, cy_ - 16 * SS, cx_ + full / 2, cy_ + 16 * SS)
                if not free(b):
                    continue
                d.rounded_rectangle(b, radius=16 * SS, fill=AMBER + (255,), outline=(255, 255, 255, 255), width=int(1.6 * SS))
                d.text((b[0] + 11 * SS, cy_), 'Umleitung', font=f_lab, fill=INK + (255,), anchor='lm')
                bx = b[0] + 16 * SS + lab_w
                for o, t, bw in zip(ks, nos, bws):
                    d.rounded_rectangle((bx, cy_ - 11 * SS, bx + bw, cy_ + 11 * SS), radius=6 * SS, fill=lcol[o] + (255,))
                    d.text((bx + bw / 2, cy_), t, font=f_no, fill=pin._on(lcol[o]) + (255,), anchor='mm')
                    bx += bw + 4 * SS
                taken.append(b)
                done = True
                break
            if done:
                break

    # line numbers on the affected lines, near the problem
    f_badge = pin._font('Bold', 17 * SS)
    labelled = set()
    for k, l, c, w, runs in aff:
        if k in labelled:
            continue
        cand = [p for r in runs for p in _dots(r, 14 * SS) if 0 < p[0] < W * SS and 0 < p[1] < H * SS]
        fx = [px(p) for p in focus[:40]]
        if k in off:                                   # not where this very line is missing
            cand = [p for p in cand if not off[k].at(p)] or cand
        if unused:                                     # the number belongs on the part in the line's colour
            cand = [p for p in cand if all(math.hypot(p[0] - q[0], p[1] - q[1]) > 24 * SS for q in unused[::3])] or cand
        if cl_px:                                      # and never on the closed part
            cand = [p for p in cand if all(math.hypot(p[0] - q[0], p[1] - q[1]) > 34 * SS for q in cl_px)] or cand
        cand.sort(key=lambda p: min(math.hypot(p[0] - q[0], p[1] - q[1]) for q in fx) if fx else 0)
        for (x, y) in cand[4:90] + cand[:4]:
            here = [o for o in lcol if o in where.at((x, y)) and not (o in off and off[o].at((x, y)))] or [k]
            nos = [str((lines.get(o) or {}).get('short') or o.split(':', 1)[-1]) for o in here]   # all that share this track
            bws = [max(d.textlength(t, font=f_badge) + 18 * SS, 36 * SS) for t in nos]
            full = sum(bws) + 3 * SS * (len(bws) - 1)
            if not free((x - full / 2, y - 15 * SS, x + full / 2, y + 15 * SS)):
                continue
            bx = x - full / 2
            for o, t, bw in zip(here, nos, bws):
                d.rounded_rectangle((bx, y - 15 * SS, bx + bw, y + 15 * SS), radius=8 * SS, fill=lcol[o] + (255,), outline=(255, 255, 255, 255), width=int(2.5 * SS))
                d.text((bx + bw / 2, y), t, font=f_badge, fill=pin._on(lcol[o]) + (255,), anchor='mm')
                bx += bw + 3 * SS
            taken.append((x - full / 2, y - 15 * SS, x + full / 2, y + 15 * SS))
            labelled.update(here)
            break

    # the end of a line that goes somewhere else now: a clear stop sign instead of a ring
    for q in named:
        if _clean_stop(q.get('name')) in final:
            x, y = px((q['lat'], q['lon']))
            if 0 < x < W * SS and 0 < y < H * SS:
                rr = 11 * SS
                d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=INK + (255,), outline=(255, 255, 255, 255), width=int(2.5 * SS))
                h_ = 3.6 * SS
                d.rectangle((x - h_, y - h_, x + h_, y + h_), fill=(255, 255, 255, 255))

    # the pin (kind of problem)
    for x, y in pin_px:
        if 0 < x < W * SS and 0 < y < H * SS:
            _warn_icon(d, x, y - 34 * SS, 17 * SS, pcol + (255,))
            d.polygon([(x - 7 * SS, y - 20 * SS), (x + 7 * SS, y - 20 * SS), (x, y - 8 * SS)], fill=pcol + (255,))

    # ---- overlays: head, legend, footer
    f_head = pin._font('Bold', 22 * SS)
    f_small = pin._font('SemiBold', 14 * SS)
    f_tiny = pin._font('Medium', 12.5 * SS)
    # head card: warning icon, kind, line badges, title
    hx, hy = 18 * SS, 18 * SS
    kind = KIND_LABEL.get(item.get('kind') or 'other', 'Störung')
    if item.get('net') and item.get('lines'):
        kind += ' · dort fährt'                        # the message is about all lines, these run at the place
    title = str(item.get('title') or 'Störung')
    max_w = (W - 36) * SS
    words, rows = title.split(), ['']
    for wd in words:                                   # up to two lines
        t_ = (rows[-1] + ' ' + wd).strip()
        if d.textlength(t_, font=f_head) <= max_w - 90 * SS or not rows[-1]:
            rows[-1] = t_
        elif len(rows) < 2:
            rows.append(wd)
        else:
            rows[-1] = t_
    rows = [pin._fit(d, r, f_head, max_w - 90 * SS) for r in rows]
    tw_t = max(d.textlength(r, font=f_head) for r in rows)
    hh = (84 + 30 * (len(rows) - 1)) * SS
    badges = []
    for k in (item.get('lines') or [])[:10]:
        l = lines.get(k) or {}
        badges.append((str(l.get('short') or k.split(':', 1)[-1]), pin._rgb(l.get('color') or '#64748b')))
    # trams that run through the same place but are not in the message: hollow badges behind the others
    also = [(str(lines[k].get('short') or k.split(':', 1)[-1]), pin._rgb(lines[k].get('color'))) for k in (item.get('also') or [])[:6] if k in lines]
    also_t = 'fährt dort auch:'
    also_w = 34 * SS + d.textlength(also_t, font=f_tiny) + 8 * SS + sum(max(d.textlength(t, font=f_small) + 16 * SS, 30 * SS) + 6 * SS for t, _ in also) if also else 0
    bw_sum = also_w + sum(max(d.textlength(t, font=f_small) + 16 * SS, 30 * SS) + 6 * SS for t, _ in badges)
    head_w = max(tw_t + 80 * SS, d.textlength(kind.upper(), font=f_small) + 96 * SS + bw_sum)
    head_w = min(head_w, max_w)
    d.rounded_rectangle((hx + 2 * SS, hy + 4 * SS, hx + head_w + 2 * SS, hy + hh + 4 * SS), radius=16 * SS, fill=(0, 0, 0, 40))
    d.rounded_rectangle((hx, hy, hx + head_w, hy + hh), radius=16 * SS, fill=CARD + (248,))
    _warn_icon(d, hx + 36 * SS, hy + hh / 2, 20 * SS, pcol + (255,))
    tx = hx + 68 * SS
    d.text((tx, hy + 28 * SS), kind.upper(), font=f_small, fill=pcol + (255,), anchor='lm')
    bx = tx + d.textlength(kind.upper(), font=f_small) + 12 * SS
    for t, c in badges:
        bw = max(d.textlength(t, font=f_small) + 16 * SS, 30 * SS)
        if bx + bw > hx + head_w - 12 * SS:
            break
        d.rounded_rectangle((bx, hy + 17 * SS, bx + bw, hy + 39 * SS), radius=6 * SS, fill=c + (255,))
        d.text((bx + bw / 2, hy + 28 * SS), t, font=f_small, fill=pin._on(c) + (255,), anchor='mm')
        bx += bw + 6 * SS
    if also:
        bx += 8 * SS
        d.text((bx, hy + 28 * SS), also_t, font=f_tiny, fill=MUTED + (255,), anchor='lm')
        bx += d.textlength(also_t, font=f_tiny) + 8 * SS
        for t, c in also:
            bw = max(d.textlength(t, font=f_small) + 16 * SS, 30 * SS)
            if bx + bw > hx + head_w - 8 * SS:
                break
            d.rounded_rectangle((bx, hy + 17 * SS, bx + bw, hy + 39 * SS), radius=6 * SS, fill=(255, 255, 255, 255), outline=c + (255,), width=int(2.4 * SS))
            d.text((bx + bw / 2, hy + 28 * SS), t, font=f_small, fill=INK + (255,), anchor='mm')
            bx += bw + 6 * SS
    for i, r in enumerate(rows):
        d.text((tx, hy + (60 + 30 * i) * SS), r, font=f_head, fill=INK + (255,), anchor='lm')

    # legend (bottom left)
    leg = []
    if aff:
        leg.append(('line', [c for _, _, c, _, r in aff if r][:3] or [aff[0][2]], 'Normaler Linienweg'))
    if unused:
        leg.append(('line', [RED], (f"Ab {str(item['starts'])[8:10]}.{str(item['starts'])[5:7]}. " + ('fährt sie hier nicht' if len(aff) == 1 else 'fährt hier keine davon')) if item.get('starts')
                    else 'Hier fährt sie gerade nicht' if len(aff) == 1 else 'Hier fährt gerade keine davon'))
    if slow:
        leg.append(('slow', AMBER, 'Hier dauert es länger'))
    if closed:
        st = str(item.get('starts') or '')
        leg.append(('closed', RED, f'Sperrung ab {st[8:10]}.{st[5:7]}.' if st else 'Sperrung (aktuell)' if re.search(r'sperr|einbahn|nicht (?:befahrbar|passierbar)|bauarbeit|baustelle|neubau', f"{item.get('title')} {item.get('desc')}", re.I) else 'Hier ist die Strecke zu'))
    if now_dots:
        st_ = str(item.get('starts') or '')
        nc = [lcol[k] for k in lcol if any(k in q[2] for q in now_dots)]
        leg.append(('detour', nc, (f'Weg ab {st_[8:10]}.{st_[5:7]}. laut Meldung' if st_ else 'Umleitung laut Meldung' + (f' ({oneway})' if oneway else '') if told else 'So fährt die Linie jetzt' if len(nc) == 1 else 'So fahren die Linien jetzt')))
    show = lambda p: 0 < p[0] < W * SS and 104 * SS < p[1] < (H - 34) * SS and not (p[0] < 280 * SS and p[1] > (H - 220) * SS)
    if any(show(p) for p in sv.values()):
        leg.append(('served', GREEN, 'Halt auf der Umleitung' if now_dots else 'Zusätzlicher Halt'))
    if oneway and any(show(p) for p in sk.values()):
        leg.append(('skip', AMBER, f'Halt entfällt {oneway}' if oneway.startswith(('stadt', 'Richtung')) else 'Halt entfällt in eine Richtung'))
    elif any(show(sk[n]) for n in partly if n in sk):
        leg.append(('skip', AMBER, 'Halt nur für manche Linien'))
    if not oneway and any(n not in partly and show(p) for n, p in sk.items()):
        leg.append(('skip', RED, 'Halt entfällt'))
    elif sk:
        pass
    elif skipped:
        leg.append(('skip', RED, 'Haltestelle im Sperrbereich'))
    if any(_clean_stop(q.get('name')) not in sv and _clean_stop(q.get('name')) not in sk and _clean_stop(q.get('name')) not in final for q in named):
        leg.append(('stop', INK, 'Genannte Haltestelle'))
    if any(show(px((q['lat'], q['lon']))) for q in named if _clean_stop(q.get('name')) in final):
        leg.append(('end', INK, 'Endstation, hier ist Schluss'))
    if leg:
        lw = max(d.textlength(t, font=f_small) for _, _, t in leg) + 76 * SS
        lh = (18 + 26 * len(leg)) * SS
        lx, ly = 18 * SS, (H - 18) * SS - lh - 34 * SS
        d.rounded_rectangle((lx, ly, lx + lw, ly + lh), radius=12 * SS, fill=CARD + (240,))
        for i, (kind_, c, t) in enumerate(leg):
            yy = ly + (22 + 26 * i) * SS
            a, b = (lx + 14 * SS, yy), (lx + 50 * SS, yy)
            if kind_ == 'line':
                _line(d, [a, b], (255, 255, 255, 255), 12 * SS)
                for q, cc in enumerate(c):
                    span = (b[0] - a[0]) / len(c)
                    _line(d, [(a[0] + q * span, yy), (a[0] + (q + 1) * span, yy)], cc + (255,), 7 * SS)
            elif kind_ == 'slow':
                for col, wd in ((AMBER, 19), ((255, 255, 255), 13), (MUTED, 7)):
                    _line(d, [a, b], col + (255,), wd * SS)
            elif kind_ == 'closed':
                _line(d, [a, b], RED + (70,), 18 * SS)
                _line(d, [a, b], (255, 255, 255, 255), 10 * SS)
                _line(d, [a, b], RED + (255,), 7 * SS, dash=(0.1, 11 * SS))
            elif kind_ == 'detour':
                _line(d, [a, b], tuple(int(v * .35 + 255 * .65) for v in AMBER) + (255,), 15 * SS)
                for q in range(5):
                    x, rr = a[0] + q * 9 * SS, 3.6 * SS
                    d.ellipse((x - rr, yy - rr, x + rr, yy + rr), fill=c[q % len(c)] + (255,))
            elif kind_ == 'end':
                rr, h_, cx_ = 9 * SS, 3 * SS, (a[0] + b[0]) / 2
                d.ellipse((cx_ - rr, yy - rr, cx_ + rr, yy + rr), fill=INK + (255,))
                d.rectangle((cx_ - h_, yy - h_, cx_ + h_, yy + h_), fill=(255, 255, 255, 255))
            else:
                rr = 6 * SS
                cx_ = (a[0] + b[0]) / 2
                d.ellipse((cx_ - rr, yy - rr, cx_ + rr, yy + rr), fill=(255, 255, 255, 255),
                          outline=c + (255,), width=int(2.6 * SS))
            d.text((lx + 62 * SS, yy), t, font=f_small, fill=INK + (255,), anchor='lm')

    # footer strip: brand + time (left), sources (right)
    now = now or datetime.datetime.now()
    left = f"Magdeburg Mobil · Live-Karte · {now.strftime('%d.%m.%Y %H:%M')} Uhr" + ('  ·  TEST' if sample else '')
    right = ('Karte © Esri · ' if have_map else '') + 'Daten © OpenStreetMap-Mitwirkende · Meldung: MVB-Verkehrsmelder · inoffiziell'
    fy0 = (H - 34) * SS
    d.rectangle((0, fy0, W * SS, H * SS), fill=(17, 24, 39, 222))
    d.text((18 * SS, fy0 + 17 * SS), left, font=f_small, fill=(255, 255, 255, 255), anchor='lm')
    d.text(((W - 18) * SS, fy0 + 17 * SS), pin._fit(d, right, f_tiny, (W - 40) * SS - d.textlength(left, font=f_small) - 30 * SS),
           font=f_tiny, fill=(203, 213, 225, 255), anchor='rm')

    small = over.resize((W, H), Image.LANCZOS)
    out = base.convert('RGBA')
    out.alpha_composite(small)
    buf = io.BytesIO()
    out.convert('RGB').save(buf, 'PNG', optimize=False)
    return buf.getvalue()
