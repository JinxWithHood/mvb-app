"""Welche Halte entfallen oder kommen dazu? Steht oft wörtlich in der Meldung, je Linie:

    Linie 9: Verkehrt über Schönebecker Straße …
    Nicht bediente Haltestellen: Halberstädter Straße, Leipziger Straße und Am Fuchsberg.
    Zusätzlich bediente Haltestellen: Dodendorfer Straße, …
"""
import re

_HEAD = re.compile(r'^\s*((?:Nacht|Straßenbahn|Bus)?linien?\b[^:.]{0,80}|Schienenersatzverkehr[^:.]{0,40}|SEV\s?\d+)\s*:', re.I)
_OUT = re.compile(r'(?:nicht\s+(?:mehr\s+)?bediente|entfallende|nicht\s+angefahrene)\s+halte(?:stellen|punkte)?\s*:\s*(.+)', re.I)
_ADD = re.compile(r'(?:zusätzlich(?:e)?(?:\s+(?:bediente|angefahrene))?|neu\s+bediente)\s+halte(?:stellen|punkte)?\s*:\s*(.+)', re.I)
_NOISE = re.compile(r'^(?:und|sowie|zeitweise|teilweise|die|der|den|haltestellen?)\s+', re.I)


# the Verkehrsmelder still uses the old name, the timetable the new one
_RENAMED = {'halberstädter str': 'landgericht', 'leipziger str': 'landgericht',
            'halberstädter str/leipziger str': 'landgericht', 'leipziger str/halberstädter str': 'landgericht'}


def spaced(text):
    """"SEV 40:Vom 11.01." -> "SEV 40: Vom 11.01." (the site glues bold words to the next one)"""
    return re.sub(r'([:.!?])(?=[A-ZÄÖÜ–][\wäöüß\s])', r'\1 ', text or '')


def norm(name):
    n = re.sub(r'\([^)]*\)', '', str(name or '')).lower()
    n = re.sub(r'str(?:asse|aße|\.)', 'str', n)
    n = re.sub(r'\bs-bhf\.?|\bs-bf\.?', 's-bahnhof', n)
    n = re.sub(r'\bhbf\b\.?', 'hauptbahnhof', n)
    n = re.sub(r'^magdeburg,\s*', '', n)
    return re.sub(r'\s+', ' ', re.sub(r'\s*/\s*', '/', n)).strip(' .,')


def _names(text):
    text = re.sub(r'\([^)]*\)', '', text)
    text = re.split(r'(?<!tr)\.\s|\.$', text)[0]       # up to the end of the sentence ("Str." is no end)
    out = []
    for part in re.split(r'\s*,\s*|\s+und\s+|\s+sowie\s+', text):
        while _NOISE.match(part):
            part = _NOISE.sub('', part)
        part = re.sub(r'\s*/\s*', '/', part).strip(' .')
        if 3 <= len(part) <= 60:
            out.append(part)
    return out


def parse(item, line_nums):
    """{'9': {'served': [...], 'skipped': [...]}} – line_nums(text) finds the line numbers in a text."""
    out, cur = {}, line_nums(item.get('title'))
    for row in re.split(r'\n+', spaced(item.get('desc'))):
        h = _HEAD.match(row)
        if h:
            cur = line_nums(h.group(1)) or cur
        for rx, what in ((_OUT, 'skipped'), (_ADD, 'served')):
            m = rx.search(row)
            if m:
                for n in cur:
                    have = out.setdefault(n, {'served': [], 'skipped': []})[what]
                    have += [x for x in _names(m.group(1)) if x not in have]
                    some = re.split(r'\b(?:zeitweise|teilweise)\b', m.group(1), maxsplit=1, flags=re.I)
                    if what == 'served' and len(some) > 1:     # "sowie zeitweise City Carré …": no fixed part of the way
                        out[n]['sometimes'] = _names(some[1])
    return out


def locate(names, stops):
    """[[name, lat, lon], …] with the names of the timetable; unknown ones keep None, None."""
    by = {norm(n): (n, p) for n, p in stops.items()}
    parts = {}
    for n, p in stops.items():
        for x in norm(n).split('/'):
            parts.setdefault(x, []).append((n, p))
    out = []
    for name in names:
        k = norm(name)
        hit = by.get(k) or by.get('/'.join(reversed(k.split('/'))))
        if not hit:                                    # "Halberstädter Straße" -> "Halberstädter Str./Leipziger Str."
            cand = {n: p for x in k.split('/') for n, p in parts.get(x, [])}
            hit = next(iter(cand.items())) if len(cand) == 1 else None
        hit = hit or by.get(_RENAMED.get(k))
        row = [hit[0], hit[1][0], hit[1][1]] if hit else [name, None, None]
        if all(o[0] != row[0] for o in out):
            out.append(row)
    return out
