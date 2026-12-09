"""Liniennetz als Bild (PNG) – nur die Linien und Haltestellen, ohne Fahrzeuge.

render(lines, ...) bekommt dieselben Linien wie /api/line-shapes:
  {'short', 'type' ('tram'|'bus'), 'color', 'shapes': [[[lat, lon], …], …], 'stops': [[name, lat, lon], …]}
"""
import io
import math
import re
import datetime

import pin  # fonts

SS = 2  # draw bigger, then scale down: smooth lines


def _rgb(h, fallback=(1, 142, 74)):
    m = re.fullmatch(r'#?([0-9a-fA-F]{6})', str(h or ''))
    if not m:
        return fallback
    n = int(m.group(1), 16)
    return (n >> 16, (n >> 8) & 255, n & 255)


def _lum(c):
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def _sort_key(short):
    m = re.match(r'([A-Za-z]*)(\d+)', str(short or ''))
    return (m.group(1).upper(), int(m.group(2))) if m else (str(short), 0)


def render(lines, kind='all', dark=False, width=2400, title='Liniennetz Magdeburg'):
    from PIL import Image, ImageDraw

    kinds = {'all': ('tram', 'bus'), 'tram': ('tram',), 'bus': ('bus',)}.get(kind, ('tram', 'bus'))
    lines = [l for l in lines if l.get('type') in kinds and any(len(s) >= 2 for s in l.get('shapes') or [])]
    bg = (13, 17, 23) if dark else (246, 247, 244)
    ink = (236, 240, 245) if dark else (22, 28, 36)
    muted = (140, 150, 165) if dark else (110, 118, 128)
    casing = bg

    W = width * SS
    head = 170 * SS
    pad = 70 * SS
    pts = [p for l in lines for s in l['shapes'] for p in s]
    if not pts:
        img = Image.new('RGB', (width, 400), bg)
        d = ImageDraw.Draw(img)
        d.text((60, 60), title, font=pin._font('Bold', 56), fill=ink)
        d.text((60, 140), 'Die Linien werden gerade noch geladen – bitte in einer Minute nochmal öffnen.', font=pin._font('Medium', 30), fill=muted)
        out = io.BytesIO(); img.save(out, 'PNG'); return out.getvalue()
    lat0, lat1 = min(p[0] for p in pts), max(p[0] for p in pts)
    lon0, lon1 = min(p[1] for p in pts), max(p[1] for p in pts)
    kx = math.cos(math.radians((lat0 + lat1) / 2))
    span_x, span_y = max(1e-6, (lon1 - lon0) * kx), max(1e-6, lat1 - lat0)
    scale = (W - 2 * pad) / span_x
    H = int(head + 2 * pad + span_y * scale)
    if H > W * 1.6:                                    # very tall: fit the height instead
        H = int(W * 1.6)
        scale = (H - head - 2 * pad) / span_y
    ox = (W - span_x * scale) / 2

    def xy(p):
        return (ox + (p[1] - lon0) * kx * scale, head + pad + (lat1 - p[0]) * scale)

    img = Image.new('RGB', (W, H), bg)
    d = ImageDraw.Draw(img)

    def poly(pl, color, w):
        if len(pl) < 2:
            return
        d.line(pl, fill=color, width=int(w), joint='curve')
        r = w / 2
        for x, y in (pl[0], pl[-1]):
            d.ellipse((x - r, y - r, x + r, y + r), fill=color)

    order = sorted(lines, key=lambda l: (0 if l['type'] == 'bus' else 1, _sort_key(l.get('short'))))
    proj = {id(l): [[xy(p) for p in s] for s in l['shapes'] if len(s) >= 2] for l in order}
    for l in order:                                       # casings first, then colours: crossings stay clean
        w = (7 if l['type'] == 'tram' else 4.5) * SS
        for pl in proj[id(l)]:
            poly(pl, casing, w + 5 * SS)
    for l in order:
        c = _rgb(l.get('color'))
        w = (7 if l['type'] == 'tram' else 4.5) * SS
        for pl in proj[id(l)]:
            poly(pl, c, w)

    # stops: white dots, names where there is room (busiest first)
    stops = {}
    for l in order:
        for n, la, lo in l.get('stops') or []:
            name = re.sub(r'^Magdeburg,\s*', '', str(n))
            name = re.sub(r'\s*\((Tram|Bus|Tram/Bus)\)\s*$', '', name)
            st = stops.setdefault(name, {'p': xy((la, lo)), 'n': 0, 'tram': False})
            st['n'] += 1
            st['tram'] = st['tram'] or l['type'] == 'tram'
    taken = []

    def free(box):
        x0, y0, x1, y1 = box
        return all(x1 < a or x0 > c or y1 < b or y0 > e for a, b, c, e in taken)

    for st in stops.values():
        x, y = st['p']
        r = (5.5 if st['tram'] else 4) * SS
        d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255), outline=(40, 44, 52), width=int(1.6 * SS))
        taken.append((x - r, y - r, x + r, y + r))
    f_stop = pin._font('SemiBold', 15 * SS)
    for name, st in sorted(stops.items(), key=lambda kv: (-kv[1]['n'], not kv[1]['tram'])):
        if st['n'] < 2 and not st['tram']:
            continue
        x, y = st['p']
        tw = d.textlength(name, font=f_stop)
        for dx, dy, anchor in ((10, -8, 'ls'), (10, 20, 'ls'), (-10 - tw / SS, -8, 'ls'), (-10 - tw / SS, 20, 'ls')):
            bx, by = x + dx * SS, y + dy * SS
            box = (bx - 2, by - 15 * SS, bx + tw + 2, by + 4 * SS)
            if free(box) and 0 < box[0] and box[2] < W and box[1] > head:
                d.text((bx, by), name, font=f_stop, fill=ink, anchor=anchor, stroke_width=int(3 * SS), stroke_fill=bg)
                taken.append(box)
                break

    # line numbers at both ends of each route
    f_badge = pin._font('Bold', 17 * SS)
    placed = []
    for l in order:
        c = _rgb(l.get('color'))
        txt = str(l.get('short') or '')
        tw = d.textlength(txt, font=f_badge)
        bw, bh = max(tw + 16 * SS, 34 * SS), 26 * SS
        for pl in proj[id(l)]:
            for (x, y) in (pl[0], pl[-1]):
                if any(abs(x - a) < bw * 0.9 and abs(y - b) < bh * 1.1 and t == txt for a, b, t in placed):
                    continue
                box = (x - bw / 2, y - bh - 8 * SS, x + bw / 2, y - 8 * SS)
                if not free(box):
                    box = (x - bw / 2, y + 8 * SS, x + bw / 2, y + 8 * SS + bh)
                d.rounded_rectangle(box, radius=7 * SS, fill=c, outline=bg, width=int(2 * SS))
                d.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), txt, font=f_badge,
                       fill=(17, 17, 17) if _lum(c) > 170 else (255, 255, 255), anchor='mm')
                taken.append(box)
                placed.append((x, y, txt))

    # header: title, what is shown, legend of the line numbers
    d.text((pad, 46 * SS), title, font=pin._font('Bold', 46 * SS), fill=ink, anchor='ls')
    what = {'all': 'Straßenbahn und Bus', 'tram': 'Straßenbahn', 'bus': 'Bus'}.get(kind, '')
    d.text((pad, 84 * SS), f'{what} · ohne Fahrzeuge · Stand {datetime.date.today().strftime("%d.%m.%Y")}',
           font=pin._font('Medium', 22 * SS), fill=muted, anchor='ls')
    x, y = pad, 112 * SS
    f_leg = pin._font('Bold', 15 * SS)
    for l in sorted(lines, key=lambda l: (0 if l['type'] == 'tram' else 1, _sort_key(l.get('short')))):
        txt = str(l.get('short') or '')
        c = _rgb(l.get('color'))
        bw = max(d.textlength(txt, font=f_leg) + 12 * SS, 30 * SS)
        if x + bw > W - pad:
            x, y = pad, y + 30 * SS
            if y > head - 22 * SS:
                break
        d.rounded_rectangle((x, y, x + bw, y + 22 * SS), radius=5 * SS, fill=c)
        d.text((x + bw / 2, y + 11 * SS), txt, font=f_leg, fill=(17, 17, 17) if _lum(c) > 170 else (255, 255, 255), anchor='mm')
        x += bw + 6 * SS
    d.text((W - pad, H - 24 * SS), 'Linienverläufe aus Live-Fahrten · Gleis- und Straßennetz © OpenStreetMap-Mitwirkende',
           font=pin._font('Medium', 14 * SS), fill=muted, anchor='rs')

    img = img.resize((W // SS, H // SS), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, 'PNG', optimize=True)
    return out.getvalue()
