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


# more than one stop has this name: the one the trams turn at
_USUAL = {'hauptbahnhof': 'hauptbahnhof/willy-brandt-platz'}

# what people in Magdeburg call a stretch of track -> the stops along it
_STRETCH = {
    'nordbrückenzug': ['Askanischer Platz', 'Gartenstr.', 'Turmschanzenstr./Friedensbrücke', 'Jerichower Platz'],
    'strombrückenzug': ['Heumarkt', 'Zollbrücke', 'Allee-Center'],
}
_SECTIONS = (
    (r'breite[rn]? weg(?:es)?,?\s+(?:\(?\s*)?nord(?:abschnitt|teil|lich\w*)?|(?:nordabschnitt|nordteil)\s+(?:des\s+)?breite[rn]?\s+weg', 'Breiter Weg Nord',
     ['Alter Markt', 'Am Katharinenturm', 'Opernhaus']),
    (r'breite[rn]? weg(?:es)?,?\s+(?:\(?\s*)?süd(?:abschnitt|teil|lich\w*)?|(?:südabschnitt|südteil)\s+(?:des\s+)?breite[rn]?\s+weg', 'Breiter Weg Süd',
     ['Alter Markt', 'Goldschmiedebrücke', 'Leiterstr.', 'Domplatz', 'Hasselbachplatz']),
)


def sections(item):
    """[(name, [stops])]: a part of a street that is only known by its nickname."""
    t = f"{item.get('title') or ''}. {item.get('desc') or ''}"
    return [(name, stops) for rx, name, stops in _SECTIONS if re.search(rx, t, re.I)]


def spaced(text):
    """"SEV 40:Vom 11.01." -> "SEV 40: Vom 11.01." (the site glues bold words to the next one)"""
    return re.sub(r'([:.!?])(?=[A-ZÄÖÜ–][\wäöüß\s])', r'\1 ', text or '')


def norm(name):
    n = re.sub(r'\([^)]*\)', '', str(name or '')).lower().replace('é', 'e')
    n = re.sub(r'str(?:asse|aße|\.)', 'str', n)
    n = re.sub(r'(?<=\w)-str\b', ' str', n)            # "Otto-von-Guericke-Str." = "Otto-von-Guericke Str."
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
        for x in {*norm(n).split('/'), norm(n).split(',')[0]}:      # "Alte Neustadt, Lostauer Str." -> "Alte Neustadt"
            parts.setdefault(x, []).append((n, p))
    out = []
    for name in names:
        k = norm(name)
        hit = by.get(k) or by.get('/'.join(reversed(k.split('/'))))
        if not hit:                                    # "Halberstädter Straße" -> "Halberstädter Str./Leipziger Str."
            cand = {n: p for x in k.split('/') for n, p in parts.get(x, [])}
            hit = next(iter(cand.items())) if len(cand) == 1 else None
        hit = hit or by.get(_RENAMED.get(k)) or by.get(_USUAL.get(k))
        row = [hit[0], hit[1][0], hit[1][1]] if hit else [name, None, None]
        if all(o[0] != row[0] for o in out):
            out.append(row)
    return out


_VIA = re.compile(r'\b[üÜ]ber\s+(?:die\s+|den\s+|das\s+)?(?:Haltestellen?\s+|Straßen?\s+)?([A-ZÄÖÜ].+?)'
                  r'(?=\s+(?:umgeleitet|umgelenkt|gefahren|geführt|geleitet|um\b|zur?\b|zum\b|nach\b|bis\b|in\s+Richtung|weiter|sowie\s+zwischen|'
                  r'und\s+(?:danach|dann|weiter|fahren|fährt|verkehr))|\.\s+[A-ZÄÖÜ–]|[.;]?\s*$)')


def _places(text):
    out = []
    for n in _names(text + ' '):
        n = re.sub(r'^(?:die|den|das|der|dem)\s+', '', n)
        out += _STRETCH.get(n.lower(), [n])
    return out


def same_as(item, line_nums):
    """{'10': '1'} from "Linie 10: Gleiche Linienführung wie Linie 1"."""
    out = {}
    for row in re.split(r'\n+', spaced(item.get('desc'))):
        m = re.search(r'\bwie\s+(?:die\s+)?Linie\s+(\d{1,2})\b', row, re.I)
        if m:
            for n in line_nums(row[:m.start()]):
                if n != m.group(1):
                    out[n] = m.group(1)
    return out


def via(item, line_nums):
    """{'9': ['Listemannstr.', 'Agnetenstr.']} from "Linien 1, 9 und 10 werden über … umgeleitet"."""
    out, cur = {}, line_nums(item.get('title'))
    for row in re.split(r'\n+', spaced(item.get('desc'))):
        h = _HEAD.match(row)
        if h:
            cur = line_nums(h.group(1)) or cur
            rest = row[h.end():].strip()               # "Linie 2: City Carré, Otto-von-Guericke-Str." - just the places
            if rest and not re.search(r'\b(?:über|fähr\w*|fahr\w*|verkehr\w*|wegen|nicht|wird|werden|ist|sind|kommt|haltestellen?|gleich\w*|wie)\b|\d', rest, re.I):
                names = _places(rest)
                if len(names) > 1 or (names and re.search(r'folgende\s+(?:linienführung|umleitung|fahrwege?)', item.get('desc') or '', re.I)):
                    for n in cur:
                        out.setdefault(n, names)
                    continue
        for sent in re.split(r'(?<=[a-zäöüß\d)][.!?])\s+(?=[A-ZÄÖÜ])', row):
            m = _VIA.search(sent)
            if not m:
                continue
            names = _places(m.group(1))
            for n in line_nums(sent[:m.start()]) or cur:
                if names and n not in out:
                    out[n] = names
    return out


def one_way(item):
    """'stadtauswärts' / 'stadteinwärts' / 'Richtung …' when only that direction is affected, else ''."""
    t = f"{item.get('title') or ''}. {spaced(item.get('desc'))}"
    if re.search(r'beide[nr]?\s+(?:Fahrt)?richtungen', t, re.I):
        return ''
    found = {m.group(0).lower() for m in re.finditer(r'\bstadt(?:aus|ein)wärts\b', t, re.I)}
    if len(found) == 1:
        return found.pop()
    if re.search(r'gegenrichtung\s+(?:ist\s+|sind\s+|bleibt\s+)?(?:davon\s+)?nicht\s+betroffen|gegenrichtung\s+(?:verkehrt|fährt)[^.]*(?:normal|planmäßig|regulär)', t, re.I) and not found:
        m = re.search(r'(?:Fahrt)?richtung\s+([A-ZÄÖÜ][\wäöüß./ -]{2,30}?)(?=[,.;:]|\s+(?:ist|sind|wird|werden|kommt|gesperrt|nicht)\b|$)', t)
        return f'Richtung {m.group(1).strip()}' if m else 'nur eine Richtung'
    return ''


_END = re.compile(r'\b(?:fahren|fährt|verkehrt|verkehren|enden|endet|wenden|wendet)\b(?P<mid>[^.!?]{0,40}?)\b(?:bis|zum|zur|nach|an\s+der|am|in)\s+'
                  r'(?:zum\s+|zur\s+)?(?:Haltestelle\s+)?(?P<to>[A-ZÄÖÜ][\wäöüß./-]*(?:\s*/\s*[A-ZÄÖÜ][\wäöüß.-]*|\s+[A-ZÄÖÜ][\wäöüß./-]*|\s*\([^)]*\))*)')


def new_end(item, line_nums):
    """{'4': ['Messegelände']} from "Wir fahren zum Messegelände." / "verkehren nur bis Buckau (Wasserwerk)"."""
    out, cur = {}, line_nums(item.get('title'))
    for row in re.split(r'\n+', spaced(item.get('desc'))):
        h = _HEAD.match(row)
        if h:
            cur = line_nums(h.group(1)) or cur
        for sent in re.split(r'(?<=[a-zäöüß\d)][.!?])\s+(?=[A-ZÄÖÜ])', row):
            if re.search(r'\b(?:über|zwischen|wieder|planmäßig|regulär|normal\w*)\b', sent, re.I):
                continue
            m = _END.search(sent)
            if m:
                to = [m.group('to').strip(' .')]
                more = re.match(r'\s*(?:und|oder|bzw\.?|/)\s+(?:zum\s+|zur\s+|nach\s+|bis\s+)?([A-ZÄÖÜ][\wäöüß./-]*(?:\s+[A-ZÄÖÜ][\wäöüß./-]*)*)', sent[m.end():])
                if more and re.search(r'abwechselnd|im\s+wechsel|wechselweise', sent, re.I):
                    to.append(more.group(1).strip(' .'))
                for n in line_nums(sent[:m.start()]) or cur:
                    out.setdefault(n, to)
    return out


def district(item, stops):
    """Points of the part of town a message names ("Falschparker in Cracau"): stops called "Cracau, …"."""
    for text in (item.get('title'), item.get('desc')):
        for m in re.finditer(r'\bin\s+(?:der\s+|dem\s+)?([A-ZÄÖÜ][a-zäöüß]{3,}(?:\s[A-ZÄÖÜ][a-zäöüß]{3,})?)', text or ''):
            for name in (m.group(1), m.group(1).split()[0]):
                got = [[p[0], p[1]] for n, p in stops.items() if re.match(re.escape(name) + r'(?:\s*[,/(]|$)', str(n))]
                if got:
                    return name, got
    return '', []
