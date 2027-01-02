"""Störung als Kartenbild (PNG) – ein Ausschnitt der Live-Karte für Discord & Co.

render(item, lines, regular, tiles=None) zeichnet:
  * den Stadtplan (Esri Canvas, wie in der Live-Karte) – ohne Netz: nur Gleise/Linien als Hintergrund
  * alle anderen Linien blass, die betroffenen Linien kräftig auf ihrem NORMALEN Weg
  * die Sperrung (rot) und gepunktet den Weg, den die Linie JETZT fährt (bis zum Bildrand)
  * oben links eine kleine Karte mit Art, Linien und Titel, unten eine schmale Zeile mit Legende und Quellen

item    – ein Eintrag aus /api/disruptions/map  ({'lines', 'closed', 'detour', 'stops', 'pins', 'kind', …})
lines   – {key: {'short', 'type', 'color', 'shapes': [[[lat, lon], …], …], 'stops': [[name, lat, lon], …]}}
regular – {key: [[[lat, lon], …], …]}  der normale Linienweg (Straßenbahn: OSM-Route), fehlt er: lines[key]
tiles   – tiles(layer, z, x, y) -> PNG/JPEG-Bytes oder None; layer 'base' | 'labels'
"""
import datetime
import io
import math
import os
import re

import discord_feed  # what kind of message it is
import pin  # fonts + colour helpers

W, H = 1280, 720          # final size (16:9 – Discord shows it big)
FOOT = 32                 # the slim strip at the bottom: legend and sources
SS = 2                    # vectors are drawn twice as big and scaled down: smooth lines
TILE = 256

RED = (220, 38, 38)
AMBER = (245, 158, 11)
GREEN = (22, 163, 74)
INK = (17, 24, 39)
MUTED = (100, 110, 122)
CARD = (255, 255, 255)

def kind_name(item):
    return discord_feed.sign(item)[1]


# ---------------------------------------------------------------- projection (Web Mercator, like the tiles)
def _wpx(lat, lon, z):
    s = TILE * (2 ** z)
    x = (lon + 180.0) / 360.0 * s
    sl = math.sin(math.radians(max(-85.0, min(85.0, lat))))
    y = (0.5 - math.log((1 + sl) / (1 - sl)) / (4 * math.pi)) * s
    return x, y


def _frame(pts, min_span_m=1400, pad=(120, 62, 120, 78)):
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
        z -= 0.125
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


def _bez(*pts, n=14):
    """Closed outline from cubic curves: start, then (c1, c2, end) again and again."""
    out, p0 = [pts[0]], pts[0]
    for i in range(1, len(pts), 3):
        a, b, c = pts[i:i + 3]
        for t in (k / n for k in range(1, n + 1)):
            u = 1 - t
            out.append(tuple(u ** 3 * p0[j] + 3 * u * u * t * a[j] + 3 * u * t * t * b[j] + t ** 3 * c[j] for j in (0, 1)))
        p0 = c
    return out


def _sign(d, name, x, y, s, color):
    """The sign for a kind of message: white on a round coloured field of radius s."""
    white = (255, 255, 255, 255)
    color = tuple(color[:3]) + (255,)
    d.ellipse((x - s, y - s, x + s, y + s), fill=color, outline=white, width=max(1, int(s * 0.12)))
    P = lambda *q: [(x + a * s, y + b * s) for a, b in q]
    poly = lambda q, c=white: d.polygon(P(*q), fill=c)
    oval = lambda cx, cy, rx, ry=None, c=white: d.ellipse(P((cx - rx, cy - (ry or rx)), (cx + rx, cy + (ry or rx))), fill=c)
    rect = lambda a, b, c_, e, r=0, c=white: d.rounded_rectangle(P((a, b), (c_, e)), radius=r * s, fill=c)

    def line(q, w, c=white):
        q, r = P(*q), w * s / 2
        d.line(q, fill=c, width=max(1, int(w * s)), joint='curve')
        for a, b in (q[0], q[-1]):
            d.ellipse((a - r, b - r, a + r, b + r), fill=c)

    if name == 'fire':
        poly(_bez((.06, -.74), (.12, -.42), (.5, -.22), (.5, .18), (.5, .5), (.28, .68), (0, .68), (-.3, .68), (-.5, .48), (-.5, .16),
                  (-.5, -.06), (-.38, -.22), (-.3, -.34), (-.26, -.2), (-.2, -.14), (-.12, -.1), (-.16, -.34), (-.1, -.58), (.06, -.74)))
        poly(_bez((.03, .02), (.06, .16), (.23, .22), (.23, .4), (.23, .55), (.12, .62), (0, .62), (-.13, .62), (-.23, .54), (-.23, .4),
                  (-.23, .24), (-.04, .2), (.03, .02)), color)
    elif name == 'police':                             # the blue light on the roof
        poly(_bez((-.34, .3), (-.34, -.34), (-.2, -.36), (0, -.36), (.2, -.36), (.34, -.34), (.34, .3), (.34, .3), (-.34, .3), (-.34, .3)))
        rect(-.5, .34, .5, .54, .06)
        for q in (((0, -.72), (0, -.54)), ((-.5, -.52), (-.38, -.38)), ((.5, -.52), (.38, -.38)), ((-.7, -.08), (-.52, -.06)), ((.7, -.08), (.52, -.06))):
            line(q, .11)
    elif name == 'medical':
        rect(-.19, -.6, .19, .6, .05)
        rect(-.6, -.19, .6, .19, .05)
    elif name == 'bomb':
        oval(-.12, .2, .42)
        line(((.14, -.1), (.24, -.22)), .2)
        line(_bez((.24, -.24), (.3, -.4), (.38, -.42), (.44, -.36)), .08)
        for q in (((.46, -.62), (.46, -.54)), ((.68, -.38), (.6, -.37)), ((.6, -.18), (.55, -.24))):
            line(q, .07)
        oval(-.28, .04, .09, c=color)
    elif name == 'accident':                           # a car and the crash
        poly(_bez((-.72, .34), (-.74, .1), (-.66, .04), (-.5, .02), (-.4, -.26), (-.34, -.3), (-.2, -.3), (.0, -.3), (.06, -.26), (.2, .0), (.34, .04), (.4, .1), (.4, .34), (.4, .34), (-.72, .34), (-.72, .34)))
        poly(((-.38, .0), (-.3, -.18), (-.17, -.18), (-.17, .0)), color)
        poly(((-.09, .0), (-.09, -.18), (-.03, -.18), (.08, .0)), color)
        for cx in (-.44, .12):
            oval(cx, .36, .17, c=color)
            oval(cx, .36, .115)
        poly([(.5 + math.cos(a * math.pi / 8 + .2) * (.3 if a % 2 == 0 else .14), -.28 + math.sin(a * math.pi / 8 + .2) * (.3 if a % 2 == 0 else .14)) for a in range(16)])
    elif name in ('parked', 'blocked'):                # a car from the front; parked wrongly: with a P
        dx, dy, k = (-.16, .14, .84) if name == 'parked' else (0, -.02, 1)
        q = lambda *v: [(a * k + dx, b * k + dy) for a, b in v]
        poly(q((-.5, .36), (-.5, .02), (-.42, -.06), (-.3, -.42), (.3, -.42), (.42, -.06), (.5, .02), (.5, .36)))
        poly(q((-.29, -.06), (-.21, -.3), (.21, -.3), (.29, -.06)), color)
        for a in (-.33, .33):
            oval(*q((a, .15))[0], .085 * k, c=color)
            (ax, ay), (bx, by) = q((a - .12, .3), (a + .12, .5))
            rect(ax, ay, bx, by, .04)
        if name == 'parked':
            oval(.44, -.4, .31, c=color)
            oval(.44, -.4, .26)
            d.text((x + .445 * s, y - .4 * s), 'P', font=pin._font('Bold', max(6, .42 * s)), fill=color, anchor='mm')
        else:
            line(((-.58, .6), (.58, .6)), .09)
    elif name == 'closure':
        rect(-.58, -.16, .58, .16, .04)
    elif name == 'construction':                       # a traffic cone
        poly(((-.09, -.62), (.09, -.62), (.38, .4), (-.38, .4)))
        rect(-.58, .4, .58, .56, .05)
        for a, b in ((-.34, -.18), (.04, .2)):
            wa, wb = .09 + (a + .62) * .285, .09 + (b + .62) * .285
            poly(((-wa, a), (wa, a), (wb, b), (-wb, b)), color)
    elif name == 'event':
        poly([(math.sin(a * math.pi / 5) * (.66 if a % 2 == 0 else .28), .04 - math.cos(a * math.pi / 5) * (.66 if a % 2 == 0 else .28)) for a in range(10)])
    elif name == 'defect':                             # a spanner
        line(((-.42, .42), (.2, -.2)), .24)
        oval(.3, -.3, .31)
        poly(((.24, -.24), (.28, -.44), (.5, -.64), (.64, -.5), (.44, -.28)), color)
        oval(-.42, .42, .06, c=color)
    elif name == 'power':
        poly(((.14, -.7), (-.4, .1), (-.04, .1), (-.16, .7), (.4, -.14), (.04, -.14)))
    elif name == 'water':
        poly(_bez((0, -.68), (.12, -.4), (.46, -.1), (.46, .2), (.46, .48), (.24, .66), (0, .66), (-.24, .66), (-.46, .48), (-.46, .2), (-.46, -.1), (-.12, -.4), (0, -.68)))
        d.arc(P((-.28, -.04), (.28, .48)), 95, 170, fill=color, width=max(1, int(.09 * s)))
    elif name == 'snow':
        for n in range(6):
            a = n * math.pi / 3 + math.pi / 6
            at = lambda r, t=0: (math.cos(a + t) * r, math.sin(a + t) * r)
            line(((0, 0), at(.62)), .1)
            line((at(.36), at(.56, .38)), .08)
            line((at(.36), at(.56, -.38)), .08)
    elif name == 'weather':                            # a cloud with lightning
        for cx, cy, r in ((-.3, -.1, .25), (.02, -.26, .32), (.34, -.08, .24)):
            oval(cx, cy, r)
        rect(-.5, -.14, .54, .16, .15)
        poly(((.06, .2), (-.18, .5), (-.02, .5), (-.1, .76), (.2, .42), (.04, .42), (.14, .2)))
    elif name == 'delay':
        oval(0, 0, .6)
        oval(0, 0, .47, c=color)
        line(((0, -.3), (0, .02), (.2, .16)), .11)
    else:                                              # the little warning triangle
        poly(((0, -.6), (-.58, .43), (.58, .43)))
        line(((0, -.22), (0, .1)), .13, color)
        oval(0, .27, .075, c=color)


_sev_img = {}


def _sev_sign(size, state):
    """The SEV sign (bus instead of tram): as it is, grey and crossed out, or with a question mark."""
    from PIL import Image, ImageDraw
    if 'src' not in _sev_img:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'public', 'assets', 'sev.png'), 'rb') as f:
            _sev_img['src'] = Image.open(io.BytesIO(f.read())).convert('RGBA')
    im = _sev_img['src'].resize((size, size), Image.LANCZOS)
    if state == 'no':
        alpha = im.getchannel('A')
        im = Image.merge('RGBA', (*[im.convert('L').point(lambda v: int(v * .55 + 105))] * 3, alpha))
        d = ImageDraw.Draw(im)
        m = size * .1
        d.line([(m, size - m), (size - m, m)], fill=(255, 255, 255, 255), width=int(size * .2))
        d.line([(m, size - m), (size - m, m)], fill=RED + (255,), width=int(size * .11))
        im.putalpha(alpha)
    return im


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
    pcol = RED if item.get('critical') or item.get('kind') in ('accident', 'police') else AMBER
    head, head_w, head_h = _head(item, lines, pcol, now or datetime.datetime.now(), sample)
    z, ox, oy = _frame(focus)
    under = lambda p: (lambda x, y: x - ox < head_w + 40 and y - oy < head_h + 60)(*_wpx(p[0], p[1], z))
    if any(under(p) for p in focus):                   # the head must not cover what it is about
        z, ox, oy = _frame(focus, pad=(120, head_h + 62, 120, 78))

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

    hy_free = 8 * SS
    f_lab = pin._font('Bold', 15 * SS)
    f_stop = pin._font('SemiBold', 15 * SS)
    taken = [(x - 6 * SS, y - 6 * SS, x + 6 * SS, y + 6 * SS) for x, y, _ in now_dots]
    taken.append((0, 0, (head_w + 22) * SS, (head_h + 22) * SS))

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
            b[0] > 8 * SS and b[2] < (W - 8) * SS and b[1] > (hy_free) and b[3] < (H - FOOT - 6) * SS

    rails = [q for _, cur, _ in pieces for q in cur[::3]]

    def clear(b):
        return not any(b[0] - 2 * SS < x < b[2] + 2 * SS and b[1] < y < b[3] for x, y in rails)

    for x, y in pin_px:                                # keep the pin's place free for the labels
        taken.append((x - 22 * SS, y - 60 * SS, x + 22 * SS, y))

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
        ink = INK if name in final else (20, 83, 45) if name in sv else (127, 29, 29) if name in sk and name not in partly else INK
        name += f' ({partly[name]})' if name in partly else ''
        tw = d.textlength(name, font=f_stop)
        for strict, dx, dy in ((q, *o) for q in (True, False) for o in ((14, 6), (14, -20), (-14 - tw / SS, 6), (-14 - tw / SS, -20), (-tw / SS / 2, 30), (-tw / SS / 2, -34),
                       (18, 6), (-18 - tw / SS, 6), (14, 26), (-14 - tw / SS, 26), (26, 6), (-26 - tw / SS, 6), (26, -14), (-26 - tw / SS, -14))):
            b = (x + dx * SS - 3 * SS, y + dy * SS - 16 * SS, x + dx * SS + tw + 3 * SS, y + dy * SS + 4 * SS)
            if free(b) and (not strict or clear(b)):
                d.text((x + dx * SS, y + dy * SS), name, font=f_stop, fill=ink + (255,), anchor='ls',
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
            for strict, dx, dy in ((q, *o) for q in (True, False) for o in ((13, 5), (-13 - tw / SS, 5), (13, -14), (-13 - tw / SS, -14), (13, 24), (-13 - tw / SS, 24),
                           (-tw / SS / 2, 30), (-tw / SS / 2, -20 - up), (27, 5), (-27 - tw / SS, 5), (27, -14), (-27 - tw / SS, -14), (22, 34), (-22 - tw / SS, 34), (-tw / SS / 2, 42), (8, 38), (-8 - tw / SS, 38))):
                b = (x + dx * SS - 3 * SS, y + dy * SS - 14 * SS, x + dx * SS + tw + 3 * SS, y + (dy + up + 4) * SS)
                if free(b) and (not strict or clear(b)):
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
        if 0 < x < W * SS and hy_free < y < (H - FOOT - 6) * SS:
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
                d.rounded_rectangle(b, radius=16 * SS, fill=CARD + (255,), outline=AMBER + (255,), width=int(2.4 * SS))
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
            d.polygon([(x - 8 * SS, y - 23 * SS), (x + 8 * SS, y - 23 * SS), (x, y - 8 * SS)], fill=pcol + (255,))
            _sign(d, discord_feed.sign(item)[0], x, y - 38 * SS, 20 * SS, pcol)

    # ---- the strip at the bottom
    leg = []
    if aff:
        leg.append(('line', [c for _, _, c, _, r in aff if r][:3] or [aff[0][2]], 'Normaler Weg'))
    if unused:
        leg.append(('line', [RED], (f"Ab {str(item['starts'])[8:10]}.{str(item['starts'])[5:7]}. " + ('fährt hier keine')) if item.get('starts')
                    else 'Fährt hier nicht'))
    if slow:
        leg.append(('slow', AMBER, 'Dauert länger'))
    if closed:
        st = str(item.get('starts') or '')
        leg.append(('closed', RED, f'Sperrung ab {st[8:10]}.{st[5:7]}.' if st else 'Sperrung' if re.search(r'sperr|einbahn|nicht (?:befahrbar|passierbar)|bauarbeit|baustelle|neubau', f"{item.get('title')} {item.get('desc')}", re.I) else 'Strecke zu'))
    if now_dots:
        st_ = str(item.get('starts') or '')
        nc = [lcol[k] for k in lcol if any(k in q[2] for q in now_dots)]
        leg.append(('detour', nc, (f'Umleitung ab {st_[8:10]}.{st_[5:7]}.' if st_ else 'Umleitung' + (f' ({oneway})' if oneway else '') if told else 'Fährt jetzt so')))
    show = inside
    if any(show(p) for p in sv.values()):
        leg.append(('served', GREEN, 'Zusätzlicher Halt'))
    if oneway and any(show(p) for p in sk.values()):
        leg.append(('skip', AMBER, f'Halt entfällt {oneway}' if oneway.startswith(('stadt', 'Richtung')) else 'Halt entfällt in eine Richtung'))
    elif any(show(sk[n]) for n in partly if n in sk):
        leg.append(('skip', AMBER, 'Nur manche Linien'))
    if not oneway and any(n not in partly and show(p) for n, p in sk.items()):
        leg.append(('skip', RED, 'Halt entfällt'))
    elif sk:
        pass
    elif skipped:
        leg.append(('skip', RED, 'Im Sperrbereich'))
    if any(_clean_stop(q.get('name')) not in sv and _clean_stop(q.get('name')) not in sk and _clean_stop(q.get('name')) not in final for q in named):
        leg.append(('stop', INK, 'Genannter Halt'))
    if any(show(px((q['lat'], q['lon']))) for q in named if _clean_stop(q.get('name')) in final):
        leg.append(('end', INK, 'Endstation'))
    fy = (H - FOOT / 2) * SS
    d.rectangle((0, (H - FOOT) * SS, W * SS, H * SS), fill=(255, 255, 255, 238))
    d.line([(0, (H - FOOT) * SS), (W * SS, (H - FOOT) * SS)], fill=(209, 213, 219, 255), width=SS)
    f_src = pin._font('Medium', 11 * SS)
    src = ('Karte © Esri · ' if have_map else '') + 'Daten © OpenStreetMap-Mitwirkende'
    room = (W - 14 - 16 - 20) * SS - d.textlength(src, font=f_src)
    d.text(((W - 14) * SS, fy), src, font=f_src, fill=(107, 114, 128, 255), anchor='rm')
    size, gap = 13.5, 18                               # one row: smaller when there is much to explain
    wide = lambda f, g: sum((38 if t[0] in ('line', 'slow', 'closed', 'detour') else 20) * SS + d.textlength(t[2], font=f) + g * SS for t in leg)
    while size > 10.5 and wide(pin._font('SemiBold', size * SS), gap) > room:
        size, gap = size - .5, max(9, gap - 2)
    f_leg, x = pin._font('SemiBold', size * SS), 16 * SS
    for kind_, c, t in leg:
        sign = 38 if kind_ in ('line', 'slow', 'closed', 'detour') else 20
        need = sign * SS + d.textlength(t, font=f_leg)
        if x + need > 16 * SS + room:
            break
        _symbol(d, kind_, c, x, fy)
        d.text((x + sign * SS, fy), t, font=f_leg, fill=INK + (255,), anchor='lm')
        x += need + gap * SS

    small = over.resize((W, H), Image.LANCZOS)
    out = base.convert('RGBA')
    out.alpha_composite(small)
    out.alpha_composite(head, (0, 0))
    buf = io.BytesIO()
    out.convert('RGB').save(buf, 'PNG', optimize=False)
    return buf.getvalue()


def _wrap(d, text, font, width, most):
    """text in at most `most` rows; what does not fit ends in …"""
    rows = ['']
    words = str(text).split()
    for n, wd in enumerate(words):
        t = (rows[-1] + ' ' + wd).strip()
        if d.textlength(t, font=font) <= width or not rows[-1]:
            rows[-1] = t
        elif len(rows) < most:
            rows.append(wd)
        else:
            rows[-1] += ' ' + ' '.join(words[n:])
            break
    return [pin._fit(d, r, font, width) for r in rows]


def _symbol(d, kind, c, x, y):
    """One sign of the legend, starting at x, its middle at height y."""
    a, b = (x + 4 * SS, y), (x + 28 * SS, y)
    if kind == 'line':
        span = (b[0] - a[0]) / len(c)
        for q, cc in enumerate(c):
            _line(d, [(a[0] + q * span, y), (a[0] + (q + 1) * span, y)], cc + (255,), 6 * SS)
    elif kind == 'slow':
        for col, wd in ((AMBER, 15), (CARD, 10), (MUTED, 5)):
            _line(d, [a, b], col + (255,), wd * SS)
    elif kind == 'closed':
        _line(d, [a, b], tuple(int(v * .35 + 255 * .65) for v in RED) + (255,), 14 * SS)
        _line(d, [a, b], CARD + (255,), 8 * SS)
        _line(d, [a, b], RED + (255,), 5.5 * SS, dash=(0.1, 8 * SS))
    elif kind == 'detour':
        _line(d, [a, b], tuple(int(v * .35 + 255 * .65) for v in AMBER) + (255,), 12 * SS)
        for q in range(4):
            xx, rr = a[0] + q * 8 * SS, 3 * SS
            d.ellipse((xx - rr, y - rr, xx + rr, y + rr), fill=c[q % len(c)] + (255,))
    elif kind == 'end':
        cx, rr, h_ = x + 7 * SS, 7.5 * SS, 2.5 * SS
        d.ellipse((cx - rr, y - rr, cx + rr, y + rr), fill=INK + (255,))
        d.rectangle((cx - h_, y - h_, cx + h_, y + h_), fill=CARD + (255,))
    else:
        cx, rr = x + 7 * SS, 6 * SS
        d.ellipse((cx - rr, y - rr, cx + rr, y + rr), fill=CARD + (255,), outline=c + (255,), width=int(2.6 * SS))


def _head(item, lines, pcol, now, sample):
    """The small card top left: kind, lines, title, place, time. -> (picture, right edge, bottom edge)"""
    from PIL import Image, ImageDraw
    im = Image.new('RGBA', (W * SS, 260 * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f_kind, f_head, f_no, f_sub = pin._font('Bold', 13 * SS), pin._font('Bold', 21 * SS), pin._font('Bold', 15 * SS), pin._font('Medium', 13 * SS)
    short = lambda k: str((lines.get(k) or {}).get('short') or k.split(':', 1)[-1])
    color = lambda k: pin._rgb((lines.get(k) or {}).get('color') or '#64748b')
    bwid = lambda k: max(d.textlength(short(k), font=f_no) + 15 * SS, 32 * SS)
    m, px_, py_ = 16 * SS, 16 * SS, 13 * SS            # margin, padding
    most = 560 * SS
    title = str(item.get('title') or 'Störung').strip()
    if item.get('lines'):                              # the lines come as badges
        title = re.sub(r'^Linien?\s[^:]{1,60}:\s*(?=\S)', '', title) or title
    title = title[:1].upper() + title[1:]
    rows = _wrap(d, title, f_head, most, 2)
    key = lambda t: re.sub(r'[^a-zäöü]', '', str(t).lower().replace('ß', 'ss'))
    spot = ', '.join(dict.fromkeys(str(q.get('label') or '') for q in (item.get('pins') or [])[:2] if q.get('label')))
    sub = [spot] if spot and key(spot)[:9] not in key(title) else []
    sub = ' · '.join(sub + [f"Stand {now.strftime('%d.%m.%Y, %H:%M')} Uhr"])
    sub = pin._fit(d, sub, f_sub, most)
    kind = kind_name(item).upper()
    own = (item.get('lines') or [])[:10]
    also = [k for k in (item.get('also') or [])[:6] if k in lines]      # run there too, but are not in the message
    note, also_t = 'Alle Linien, hier fahren:' if item.get('net') and own else '', 'dort auch:'
    test_w = d.textlength('TEST', font=f_kind) + 14 * SS if sample else 0
    top_w = 32 * SS + d.textlength(kind, font=f_kind) + (10 * SS + test_w if sample else 0)
    bad_w = (d.textlength(note, font=f_sub) + 8 * SS if note else 0) + sum(bwid(k) + 5 * SS for k in own)
    bad_w += (10 * SS + d.textlength(also_t, font=f_sub) + 7 * SS + sum(bwid(k) + 5 * SS for k in also)) if also else 0
    one = top_w + 14 * SS + bad_w <= max(most, max(d.textlength(t, font=f_head) for t in rows))      # kind and lines side by side
    w = max([d.textlength(t, font=f_head) for t in rows] + [d.textlength(sub, font=f_sub), top_w + 14 * SS + bad_w if one else max(top_w, bad_w)]) + 2 * px_
    sev = discord_feed.sev(item)
    sev_t = {'yes': 'SEV fährt', 'no': 'Kein SEV', 'check': 'SEV in Prüfung'}.get(sev)
    if sev == 'yes' and item.get('starts'):            # announced: not running yet
        sev_t = f"SEV ab {str(item['starts'])[8:10]}.{str(item['starts'])[5:7]}."
    f_sev = pin._font('Bold', 11.5 * SS)
    sev_w = max(58 * SS, d.textlength(sev_t, font=f_sev)) if sev else 0
    main = w                                           # the sign for the replacement buses stands right of it
    w += sev_w + 14 * SS + px_ if sev else 0
    h = 2 * py_ + 26 * SS + (0 if one else 31 * SS) + 7 * SS + 27 * SS * len(rows) + 19 * SS
    d.rounded_rectangle((m, m + 3 * SS, m + w, m + h + 3 * SS), radius=12 * SS, fill=(15, 23, 42, 46))
    d.rounded_rectangle((m, m, m + w, m + h), radius=12 * SS, fill=CARD + (250,), outline=(209, 213, 219, 255), width=SS)
    x, y = m + px_, m + py_ + 13 * SS
    if sev:
        lx = m + main
        d.line([(lx, m + 12 * SS), (lx, m + h - 12 * SS)], fill=(226, 229, 234, 255), width=int(1.2 * SS))
        mid, size = lx + 14 * SS + sev_w / 2, 58 * SS
        top = m + (h - size - 20 * SS) / 2
        im.alpha_composite(_sev_sign(size, sev), (int(mid - size / 2), int(top)))
        d = ImageDraw.Draw(im)
        if sev != 'no':                                # a tick or a question mark in the corner
            r, cx, cy = 11 * SS, mid + size / 2 - 3 * SS, top + size - 4 * SS
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(GREEN if sev == 'yes' else AMBER) + (255,), outline=CARD + (255,), width=2 * SS)
            if sev == 'yes':
                d.line([(cx - 4.5 * SS, cy), (cx - 1.2 * SS, cy + 3.6 * SS), (cx + 4.8 * SS, cy - 3.8 * SS)], fill=CARD + (255,), width=int(2.6 * SS), joint='curve')
            else:
                d.text((cx, cy), '?', font=pin._font('Bold', 15 * SS), fill=CARD + (255,), anchor='mm')
        d.text((mid, top + size + 13 * SS), sev_t, font=f_sev, fill={'yes': (21, 128, 61), 'no': (185, 28, 28)}.get(sev, (180, 83, 9)) + (255,), anchor='mm')
    _sign(d, discord_feed.sign(item)[0], x + 11 * SS, y, 14 * SS, pcol)
    x += 32 * SS
    d.text((x, y), kind, font=f_kind, fill=(pcol if pcol == RED else (180, 83, 9)) + (255,), anchor='lm')      # amber is too pale for letters
    x += d.textlength(kind, font=f_kind) + 10 * SS
    if sample:
        d.rounded_rectangle((x, y - 10 * SS, x + test_w, y + 10 * SS), radius=5 * SS, fill=INK + (255,))
        d.text((x + test_w / 2, y), 'TEST', font=f_kind, fill=CARD + (255,), anchor='mm')
        x += test_w + 10 * SS
    x += 4 * SS
    if not one:
        x, y = m + px_, y + 31 * SS
    if note:
        d.text((x, y), note, font=f_sub, fill=MUTED + (255,), anchor='lm')
        x += d.textlength(note, font=f_sub) + 8 * SS
    for ks, hollow in ((own, False), (also, True)):
        if hollow and ks:
            x += 10 * SS
            d.text((x, y), also_t, font=f_sub, fill=MUTED + (255,), anchor='lm')
            x += d.textlength(also_t, font=f_sub) + 7 * SS
        for k in ks:
            c, bw = color(k), bwid(k)
            d.rounded_rectangle((x, y - 12 * SS, x + bw, y + 12 * SS), radius=6 * SS, fill=(CARD if hollow else c) + (255,), outline=c + (255,) if hollow else None, width=int(2.2 * SS) if hollow else 0)
            d.text((x + bw / 2, y), short(k), font=f_no, fill=(INK if hollow else pin._on(c)) + (255,), anchor='mm')
            x += bw + 5 * SS
    y += 13 * SS + 7 * SS
    for t in rows:
        d.text((m + px_, y + 13 * SS), t, font=f_head, fill=INK + (255,), anchor='lm')
        y += 27 * SS
    d.text((m + px_, y + 9 * SS), sub, font=f_sub, fill=MUTED + (255,), anchor='lm')
    return im.resize((W, 260), Image.LANCZOS), (m + w) / SS, (m + h) / SS
