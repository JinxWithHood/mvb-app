"""Welche Halte entfallen oder kommen dazu? Steht oft wörtlich in der Meldung, je Linie:

    Linie 9: Verkehrt über Schönebecker Straße …
    Nicht bediente Haltestellen: Halberstädter Straße, Leipziger Straße und Am Fuchsberg.
    Zusätzlich bediente Haltestellen: Dodendorfer Straße, …
"""
import functools
import re

import routesnap as rs

_HEAD = re.compile(r'^\s*((?:Nacht|Straßenbahn|Bus)?linien?\b[^:.]{0,80}|Schienenersatzverkehr[^:.]{0,40}|SEV\s?\d+)\s*:', re.I)
_OUT = re.compile(r'(?:nicht\s+(?:mehr\s+)?bediente|entfallende|nicht\s+angefahrene)\s+halte(?:stellen|punkte)?\s*(?:in\s+(?:Fahrt)?richtung\s+[^:.]{2,40}?\s*)?(?::|\bsind\b|\bist\b)\s*:?\s*(.+)', re.I)
_OUT_SAID = re.compile(r'\bhaltestellen?\s+([A-ZÄÖÜ].+?)\s+(?:in\s+(?:Fahrt)?[Rr]ichtung\s+[^.]{2,40}?\s+)?(?:entf[aä]ll(?:en|t)|nicht\s+(?:mehr\s+)?(?:bedient|angefahren)|(?:wird|werden|kann|können)\s+(?:[\w.-]+\s+){0,7}nicht\s+(?:mehr\s+)?(?:bedient|angefahren))', re.I)
_ADD = re.compile(r'(?:zusätzlich(?:e)?(?:\s+(?:bediente|angefahrene))?|neu\s+bediente)\s+halte(?:stellen|punkte)?\s*:\s*(.+)', re.I)
_NOISE = re.compile(r'^(?:und|sowie|zeitweise|teilweise|die|der|den|haltestellen?)\s+', re.I)


# the Verkehrsmelder still uses the old name, the timetable the new one
_RENAMED = {'halberstädter str': 'landgericht', 'leipziger str': 'landgericht',
            'halberstädter str/leipziger str': 'landgericht', 'leipziger str/halberstädter str': 'landgericht'}


# more than one stop has this name: the one the trams turn at
_USUAL = {'hauptbahnhof': 'hauptbahnhof/willy-brandt-platz', 'bahnhof': 'hauptbahnhof/willy-brandt-platz',
          'sudenburg': 'sudenburg, kroatenweg', 'olvenstedt': 'klinikum olvenstedt', 'neu olvenstedt': 'klinikum olvenstedt',
          'klinikum': 'klinikum olvenstedt', 'uniklinik': 'universitätsklinikum', 'uniklinikum': 'universitätsklinikum',
          'uni': 'universität', 'universitätsplatz': 'universität', 'messe': 'messegelände/elbauenpark',
          'damaschkeplatz': 'zob/adelheidring', 'zentraler omnibusbahnhof': 'zob/adelheidring', 'bördepark': 'bördepark ost',
          'wasserwerk': 'buckau (wasserwerk)', 'puppentheater': 's-bahnhof buckau/puppentheater',
          'bibliothek': 'universitätsbibliothek', 'museum': 'haeckelstr/museum'}

# parts of town -> tram stops there (for "Unfall in Stadtfeld": roughly where it is)
_DISTRICTS = {
    'Altstadt': ['Alter Markt', 'City Carré', 'Goldschmiedebrücke', 'Leiterstr.', 'Am Katharinenturm'],
    'Innenstadt': ['Alter Markt', 'City Carré', 'Goldschmiedebrücke', 'Leiterstr.', 'Am Katharinenturm'],
    'Alte Neustadt': ['Alte Neustadt, Lostauer Str.', 'Stendaler Str.', 'Sieverstorstr.', 'Agnetenstr.', 'Am Nordpark'],
    'Neue Neustadt': ['Nicolaiplatz', 'Mittagstr.', 'Kastanienstr.', 'Neustädter Friedhof'],
    'Neustädter See': ['Neustädter See', 'Krähenstieg', 'Neustädter Platz'],
    'Neustädter Feld': ['Milchweg', 'Hanns-Eisler-Platz'],
    'Kannenstieg': ['Kannenstieg', 'Pablo-Picasso-Str.'],
    'Rothensee': ['Rothensee', 'Schule Rothensee', 'Hohenwarther Str.', 'Havelstr.'],
    'Stadtfeld Ost': ['Arndtstr.', 'Gerhart-Hauptmann-Str.', 'Goethestr.', 'Wilhelmstädter Platz', 'Friesenstr.', 'Liebknechtstr.'],
    'Stadtfeld West': ['Eisnerstr.', 'Flechtinger Str.', 'Harsdorfer Str.', 'Alexander-Puschkin-Str.', 'Westfriedhof'],
    'Stadtfeld': ['Arndtstr.', 'Gerhart-Hauptmann-Str.', 'Westring', 'Goethestr.', 'Wilhelmstädter Platz', 'Alexander-Puschkin-Str.'],
    'Olvenstedt': ['Am Stern', 'Sternbogen/Bürgerbüro', 'Brunnenstieg', 'Drosselsteig', 'Eisvogelstr.', 'Klinikum Olvenstedt'],
    'Diesdorf': ['Diesdorf', 'Hannoversche Str.', 'Schmeilstr.'],
    'Sudenburg': ['Eiskellerplatz', 'Ambrosiusplatz', 'Sudenburg, Braunlager Str.', 'Sudenburg, Kroatenweg'],
    'Leipziger Straße': ['Am Fuchsberg', 'Raiffeisenstr.', 'Südfriedhof', 'Fermersleber Weg', 'Universitätsklinikum'],
    'Reform': ['Reform', 'Bördepark Ost', 'Pallasweg', 'Merkurweg'],
    'Hopfengarten': ['Am Hopfengarten', 'Weinbrennerallee'],
    'Buckau': ['Budenbergstr.', 'Thiemstr.', 'Neue Str./Zirkusmuseum', 'Buckau (Wasserwerk)'],
    'Fermersleben': ['Friedrich-List-Str.', 'Mariannenstr.', 'SKL'],
    'Salbke': ['Turmpark', 'Salbker Platz', 'Blumenberger Str.'],
    'Westerhüsen': ['Husumer Str.', 'Sohlener Str.', 'Schleswiger Str.', 'Westerhüsen (Betriebshof)'],
    'Werder': ['Zollbrücke'],
    'Brückfeld': ['Heumarkt', 'Arenen', 'Jerichower Platz'],
    'Cracau': ['Cracau, Pechauer Platz', 'Pfeiffersche Stiftungen', 'Simonstr.', 'Mehringstr.', 'Am Cracauer Tor'],
    'Herrenkrug': ['Herrenkrug', 'Bahnhof Herrenkrug', 'Hochschule Magdeburg-Stendal'],
}

# what people in Magdeburg call a stretch of track -> the stops along it
_STRETCH = {
    'europaring': ['Harsdorfer Str.', 'Alexander-Puschkin-Str.'],
    'nordbrücken': ['Askanischer Platz', 'Gartenstr.', 'Turmschanzenstr./Friedensbrücke', 'Jerichower Platz'],
    'strombrücken': ['Heumarkt', 'Zollbrücke', 'Allee-Center'],
    'strombrücke': ['Heumarkt', 'Zollbrücke', 'Allee-Center'],
    'nordbrückenzug': ['Askanischer Platz', 'Gartenstr.', 'Turmschanzenstr./Friedensbrücke', 'Jerichower Platz'],
    'otto-von-guericke str': ['Verkehrsbetriebe', 'Haeckelstr./Museum'],
    'strombrückenzug': ['Heumarkt', 'Zollbrücke', 'Allee-Center'],
}
_SECTIONS = (
    (r'breite[rn]? weg(?:es)?,?\s+(?:\(?\s*)?nord(?:abschnitt|teil|lich\w*)?|(?:nordabschnitt|nordteil)\s+(?:des\s+)?breite[rn]?\s+weg', 'Breiter Weg Nord',
     ['Alter Markt', 'Am Katharinenturm', 'Opernhaus']),
    (r'breite[rn]? weg(?:es)?,?\s+(?:\(?\s*)?süd(?:abschnitt|teil|lich\w*)?|(?:südabschnitt|südteil)\s+(?:des\s+)?breite[rn]?\s+weg', 'Breiter Weg Süd',
     ['Alter Markt', 'Goldschmiedebrücke', 'Leiterstr.', 'Domplatz', 'Hasselbachplatz']),
)


def closed_stops(item, stops):
    """[(name, [[lat, lon], …])] for "Hauptbahnhof gesperrt" / "Haltestelle Alter Markt gesperrt": the tracks at
    a stop. The main station has two stops; without a closer name both are meant."""
    out = []
    for sent in re.split(r'(?<=[a-zäöüß)])[.!?]\s+|\n+', f"{item.get('title') or ''}\n{item.get('desc') or ''}"):
        m = (re.search(r'(?:^|\b(?:haltestellen?|bereich|am|der|die|den|dem|ist|sind)\s+)([A-ZÄÖÜ][\wäöüß./-]*(?:\s+(?:[/-]\s+)?[A-ZÄÖÜ][\wäöüß./-]*)*)\s+(?:ist\s+|sind\s+|derzeit\s+|aktuell\s+|voll\s?|komplett\s+)*(?:gesperrt|nicht\s+befahrbar)', sent)
             or re.search(r'(?:Voll)?[Ss]perrung\s+(?:am\s+|an\s+der\s+|der\s+|des\s+|im\s+Bereich\s+)?(?:Haltestelle\s+)?([A-ZÄÖÜ][\wäöüß./-]*(?:\s+(?:[/-]\s+)?[A-ZÄÖÜ][\wäöüß./-]*)*)', sent))
        if not m:
            continue
        name = re.sub(r'^(?:Haltestellen?|Linien?)\s+', '', m.group(1)).strip(' .')
        k = norm(re.sub(r'(?<=hof)s$', '', name))
        if k in ('hauptbahnhof', 'hbf'):
            got = [p for n, p in stops.items() if norm(n).startswith('hauptbahnhof/')]
        else:
            got = [p for n, p in stops.items() if k and (norm(n) == k or (len(k) >= 8 and k in norm(n).split('/')))]
            got = got[:1]
        if got and all(o[0] != name for o in out):
            out.append((name, [[p[0], p[1]] for p in got]))
    return out


ALL_LINES = re.compile(r'\balle(?:\s+(?:betroffenen|dortigen|straßenbahn|tram)\w*)?\s*-?\s*(?:straßenbahn|tram)?(?:linien|bahnen|straßenbahnen)\b', re.I)


DELAY = re.compile(r'\b(?:verzögerung|verspätung|behinderung|fahrzeitverlängerung|unregelmäßigkeit)|\bstau(?:s|ungen)?\b|verspätet', re.I)
WHOLE_NET = re.compile(r'\balle\w*\s+(?:straßenbahn|tram|bus)?-?\s*linien\b[^.!?\n]{0,30}\b(?:stadtgebiet|liniennetz|netz|magdeburg)|\b(?:im|ins)\s+(?:gesamten?|ganzen?)\s+(?:stadtgebiet|liniennetz|netz)', re.I)


_MORE_THAN_SLOW = re.compile(r'sperr|umleit|umgeleitet|umgelenkt|umfahr|ersatz|\bsev\b|entf[aä]ll|unterbroch|unterbrech|eingestellt|befahrbar|passierbar|'
                             r'nicht\s+(?:bedient|angefahren|möglich)|blockier|verlegt|nur\s+bis|pendel', re.I)


_RAMP = re.compile(r'\b((?:Auf|Ab|Zu)fahrt)\s+(?:von\s+|vom\s+|(?:von\s+)?der\s+)?([A-ZÄÖÜ][\wäöüß.-]*(?:\s+[A-ZÄÖÜ][\wäöüß.-]*)*)\s+(?:auf|zu[rm]?|in)\s+(?:die\s+|den\s+|das\s+)?([A-ZÄÖÜ][\wäöüß.-]*(?:\s+[A-ZÄÖÜ][\wäöüß.-]*)*)')


def ramp(item):
    """("Auffahrt", "Sudenburger Wuhne", "Westringbrücke") from "in der Auffahrt Sudenburger Wuhne auf die Westringbrücke":
    only the ramp is shut, not the bridge. None when nothing like that is in the title or the first sentence."""
    first = re.split(r'(?<=[a-zäöüß])[.!?]\s|\n', item.get('desc') or '')[0]
    m = _RAMP.search(item.get('title') or '') or _RAMP.search(first)
    return m.groups() if m else None


def only_slow(item):
    """Building work, an accident …, but the trams still run: "es kann zu Verzögerungen kommen" and nothing about a closure."""
    t = f"{item.get('title') or ''}. {item.get('desc') or ''}"
    return bool(DELAY.search(t)) and not _MORE_THAN_SLOW.search(t)


def sections(item):
    """[(name, [stops])]: a part of a street that is only known by its nickname."""
    t = f"{item.get('title') or ''}. {item.get('desc') or ''}"
    return [(name, stops) for rx, name, stops in _SECTIONS if re.search(rx, t, re.I)]


def spaced(text):
    """"SEV 40:Vom 11.01." -> "SEV 40: Vom 11.01." (the site glues bold words to the next one)"""
    t = re.sub(r'([:.!?])(?=[A-ZÄÖÜ–][\wäöüß\s])', r'\1 ', text or '')
    # "… wie die Linie 10. Linie 10: Ab …": every line gets its own row
    return re.sub(r'(?<=[.!?:])[ \t]*(?=(?:Linien?|SEV)\s+N?\d[\dN,\s]*(?:und\s+N?\d+\s*)?:)', '\n', t)


@functools.lru_cache(maxsize=6000)
def norm(name):
    n = re.sub(r'\([^)]*\)', '', str(name or '')).lower().replace('é', 'e')
    n = re.sub(r'str(?:asse|aße|\.)', 'str', n)
    n = re.sub(r'(?<=\w)-str\b', ' str', n)            # "Otto-von-Guericke-Str." = "Otto-von-Guericke Str."
    n = re.sub(r'\bs-bhf\.?|\bs-bf\.?', 's-bahnhof', n)
    n = re.sub(r'\bhbf\b\.?', 'hauptbahnhof', n)
    n = re.sub(r'^magdeburg,\s*', '', n)
    return re.sub(r'\s+', ' ', re.sub(r'\s*/\s*', '/', n)).strip(' .,')


def has_word(text, word):
    """re.search(r'(?<!\\w)word(?!\\w)') without building a pattern for each of the 900 stops."""
    i = text.find(word) if word else -1
    ok = lambda c: not (c.isalnum() or c == '_')
    while i >= 0:
        j = i + len(word)
        if (i == 0 or ok(text[i - 1])) and (j == len(text) or ok(text[j])):
            return True
        i = text.find(word, i + 1)
    return False


@functools.lru_cache(maxsize=6000)
def flat(text):
    """How people type it: "Pablo Picasso Str," = "Pablo-Picasso-Str." = "Pablo-Picasso-Straße"."""
    t = re.sub(r'\((?:tram|bus|tram/bus)\)', ' ', str(text or '').lower()).replace('é', 'e').replace('ß', 'ss')
    t = re.sub(r'(?:strasse|str\.|str\b)', 'str ', t)
    t = re.sub(r'\bs[- ]?(?:bahnhof|bhf|bf)\b\.?', 's bahnhof', t)
    return re.sub(r'\s+', ' ', re.sub(r"[-.,;:!?()\"'„“]", ' ', t)).strip()


def _one_slip(a, b):
    """One letter too many, missing, wrong, or two swapped."""
    if a == b:
        return True
    i = next((n for n, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return a[i + 1:] == b[i:] or a[i:] == b[i + 1:] or a[i + 1:] == b[i + 1:] or (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:])


def mentioned(name, text):
    """Is this stop named in the text? text: already flat()."""
    n = flat(name)
    if len(n) < 6:
        return False
    forms = [n] + ([n[:-4]] if n.endswith(' str') and n.count(' ') > 1 else [])      # "Unfall Pablo Picasso"
    return any(has_word(text, f) for f in forms)


def _names(text):
    text = re.sub(r'\([^)]*\)', '', text)
    text = re.split(r'(?<!tr)\.\s|\.$', text)[0]       # up to the end of the sentence ("Str." is no end)
    out = []
    for part in re.split(r'\s*,\s*|\s+und\s+|\s+sowie\s+', text):
        while _NOISE.match(part):
            part = _NOISE.sub('', part)
        part = re.sub(r'\s*/\s*', '/', part).strip(' .')
        part = re.sub(r'^(?:über|weiter|danach|dann)\s+(?=[A-ZÄÖÜ])|\s+(?:in\s+)?(?:[Ff]ahrt)?[Rr]ichtung\s.*$|\s+zurück(?:\s.*)?$', '', part)
        if re.search(r'planmäßig|normal|regulär|^wieder\b|^weiter\b', part):          # "ab Hasselbachplatz planmäßig"
            continue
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
            m = rx.search(row) or (_OUT_SAID.search(row) if what == 'skipped' else None)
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
        for x in {*norm(n).split('/'), norm(n).split(',')[0], *(re.split(r',\s*', norm(n))[1:] if n.split(',')[0] in _DISTRICTS else ())}:      # "Alte Neustadt, Lostauer Str." -> "Alte Neustadt"
            parts.setdefault(x, []).append((n, p))
    out = []
    for name in names:
        k = norm(name)
        hit = by.get(k) or by.get('/'.join(reversed(k.split('/'))))
        if not hit:                                    # "Halberstädter Straße" -> "Halberstädter Str./Leipziger Str."
            cand = {n: p for x in k.split('/') for n, p in parts.get(x, [])}
            hit = next(iter(cand.items())) if len(cand) == 1 else None
        if not hit:
            f = flat(str(name)).replace(' ', '')       # "Benediktiner Str./Gesellschaftshaus"
            like = [(n, p) for n, p in stops.items() if flat(n).replace(' ', '') == f]
            hit = like[0] if like else None
        hit = hit or by.get(_RENAMED.get(k)) or by.get(_USUAL.get(k))
        if not hit and '/' in k:                       # "Zoo/Pettenkoferstr.": two stops next to each other, the outer one
            both = [x for x in (by.get(p) or next(iter(parts.get(p, [])), None) for p in k.split('/')) if x]
            hit = both[-1] if len(both) == 2 and rs.dist(both[0][1], both[1][1]) < 900 else None
        if not hit and len(k) >= 7 and ' ' not in k.replace(' str', ''):              # a slip of the finger: "Agenetenstr."
            f = flat(str(name))
            like = [(n, p) for n, p in stops.items() if flat(n)[:1] == f[:1] and abs(len(flat(n)) - len(f)) < 2 and _one_slip(flat(n), f)]
            hit = like[0] if len({flat(n) for n, _ in like}) == 1 else None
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
        two = n.split('/')                             # "Listemannstraße / Agnetenstraße": two streets, not a stop
        if len(two) == 2 and all(re.search(r'str(?:aße|\.)?$', x) for x in two) and norm(n) not in _RENAMED:
            out += two
            continue
        out += _STRETCH.get(n.lower()) or _STRETCH.get(norm(n)) or [n]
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


def via(item, line_nums, every=()):
    """{'9': ['Listemannstr.', 'Agnetenstr.']} from "Linien 1, 9 und 10 werden über … umgeleitet"."""
    out, cur = {}, line_nums(item.get('title')) or list(every)     # every: "Alle Linien fahren …"
    for row in re.split(r'\n+', spaced(item.get('desc'))):
        h = _HEAD.match(row)
        if h:
            cur = line_nums(h.group(1)) or cur
            rest = row[h.end():].strip()               # "Linie 2: City Carré, Otto-von-Guericke-Str." - just the places
            if rest and not re.search(r'\b(?:über|fähr\w*|fahr\w*|verkehr\w*|wegen|nicht|wird|werden|ist|sind|kommt|haltestellen?|gleich\w*|wie|störung|unfall|zwischen|\w*einsatz|steh\w*|bereich|ab)\b|\d', rest, re.I):
                names = _places(rest)
                if len(names) > 1 or (names and re.search(r'folgende\s+(?:linienführung|umleitung|fahrwege?)', item.get('desc') or '', re.I)):
                    for n in cur:
                        out.setdefault(n, names)
                    continue
        for sent in [p for x in re.split(r'(?<=[a-zäöüß\d)][.!?])\s+(?=[A-ZÄÖÜ])', row) for p in _by_line(x)]:
            m = _VIA.search(sent)
            if not m:
                continue
            names = _places(m.group(1))
            for n in line_nums(sent[:m.start()]) or cur:
                if names and n not in out:
                    out[n] = names
    return out


_TOWARDS = re.compile(r'(?:[Ff]ahrt)?[Rr]ichtung\s+([A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*(?:\s+[A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*)*)')
_AS_USUAL = re.compile(r'nicht\s+(?:davon\s+)?(?:betroffen|beeinträchtigt)|planmäßig\.?$|(?:verkehr|fahr|fähr)\w*[^.]*\b(?:planmäßig|normal|regulär)', re.I)


def one_way(item):
    """'stadtauswärts' / 'stadteinwärts' / 'Richtung …' when only that direction is affected, else ''."""
    t = f"{item.get('title') or ''}. {spaced(item.get('desc'))}"
    if re.search(r'beide[nr]?\s+(?:Fahrt)?richtungen|\bwie\s+(?:die\s+)?Linie\s+\d|jede\s+(?:zweite|andere)', t, re.I):
        return ''
    sents = re.split(r'(?<=[A-Za-zäöüß)][.!?])\s+(?=[A-ZÄÖÜ])|\n+', t)
    free = [s_ for s_ in sents if _AS_USUAL.search(s_) and not re.search(r'über|umleit|leiten', s_, re.I)]
    about = ' '.join(s_ for s_ in sents if s_ not in free)
    word = lambda text: {re.sub(r'(?<=wärts)e\w*$', '', m.group(0).lower()) for m in re.finditer(r'\bstadt(?:aus|ein)wärt(?:s|ige\w*)\b', text, re.I)}
    found = {'stadteinwärts' if w.startswith('stadtein') else 'stadtauswärts' for w in word(about)}
    other = {'stadteinwärts' if w.startswith('stadtein') else 'stadtauswärts' for w in word(' '.join(free))}
    if len(found) == 1:
        return found.pop()
    if len(other) == 1 and not found:                  # "Die stadteinwärtige Richtung ist nicht betroffen."
        return 'stadtauswärts' if other.pop() == 'stadteinwärts' else 'stadteinwärts'
    if re.search(r'gegenrichtung\s+(?:ist\s+|sind\s+|bleibt\s+)?(?:davon\s+)?nicht\s+betroffen|gegenrichtung\s+(?:verkehrt|fährt)[^.]*(?:normal|planmäßig|regulär)|betrifft\s+nur', t, re.I):
        hit = [s_ for s_ in sents if re.search(r'betrifft\s+nur', s_)] or [about]
        m = _TOWARDS.search(hit[0])
        return f'Richtung {m.group(1).strip(" .")}' if m else 'nur eine Richtung'
    if any(re.search(r'\büber\b', s_) and not _TOWARDS.search(s_) for s_ in sents if s_ not in free):
        return ''                                      # a way round without a direction: for both
    # the direction of the diversion, or of the stops left out: "In Richtung Messegelände ab …", "betrifft nur die Fahrtrichtung …"
    to = [m.group(1).strip(' .') for s_ in sents if s_ not in free for m in _TOWARDS.finditer(s_)
          if re.search(r'über\b|umleit|leiten|\bab\b|nicht\s+(?:\w+\s+){0,2}(?:bedien|angefahr)|betrifft\s+nur', s_, re.I)
          and not re.search(r'^\s*Linien?\s+[\d, und]+:\s*(?:Unfall|Störung|\w*einsatz)', s_)]
    if to and len({flat(x) for x in to}) == 1:
        return f'Richtung {to[0]}'
    return ''


_STRETCH_OF = re.compile(r'\bzwischen\s+(?:den\s+Haltestellen\s+|der\s+Haltestelle\s+|dem\s+|der\s+)?([A-ZÄÖÜ][\wäöüß./-]*(?:\s+[A-ZÄÖÜ(][\wäöüß./()-]*)*)\s+und\s+'
                         r'(?:dem\s+|der\s+)?([A-ZÄÖÜ][\wäöüß./-]*(?:\s+[A-ZÄÖÜ(][\wäöüß./()-]*)*)')


_ARROWED = re.compile(r'(?:\b(?:[Ss]perrung|[Gg]esperrt|[Uu]nterbrechung|[Uu]nterbrochen|[Ss]trecken?(?:abschnitt|sperrung)?)\s*:?\s+(?P<a>[A-ZÄÖÜ][\wäöüß./-]*(?: [A-ZÄÖÜ(][\wäöüß./()-]*){0,4})\s+(?:↔|<-*>|[–—-])\s+|'
                      r'(?P<b>[A-ZÄÖÜ][\wäöüß./-]*(?: [A-ZÄÖÜ(][\wäöüß./()-]*){0,4})\s*(?:↔|<-*>)\s*)(?P<z>[A-ZÄÖÜ][\wäöüß./-]*(?: [A-ZÄÖÜ(][\wäöüß./()-]*){0,4})')
_ROUND = re.compile(r'\b[vV]o[mn]\s+(?:der\s+)?(?P<home>[A-ZÄÖÜ][^,.:;\n]{2,45}?)\s+über\s+(?P<way>[A-ZÄÖÜ][^:;\n]{2,200}?)\s+(?:wieder\s+)?zurück\s+(?:zum|zur|nach|bis)\s+(?:zum\s+|zur\s+)?(?P<end>[A-ZÄÖÜ][^,.:;\n]{2,45})')


def stretch(item):
    """('Westring', 'Diesdorf') from "Der Streckenabschnitt zwischen Westring und Diesdorf ist gesperrt" /
    "Störung zwischen S-Bahnhof Südost und Westerhüsen" - not from "Ein Bus fährt SEV zwischen …"."""
    for s_ in re.split(r'(?<=[A-Za-zäöüß)][.!?])\s+(?=[A-ZÄÖÜ])|\n+', f"{item.get('title') or ''}\n{spaced(item.get('desc'))}"):
        m = _STRETCH_OF.search(s_) or re.search(r'\bvom?\s+(?:der\s+)?([A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*(?:\s+[A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*)*)\s+[Rr]ichtung\s+([A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*(?:\s+[A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*)*)', s_)
        if not m:                                      # "Sperrung Südring ↔ Sudenburg"
            m = _ARROWED.search(s_)
            if m and re.search(r'sperr|unterbr', s_, re.I) and not re.search(r'\bSEV\b|ersatz|\bbus(?:se)?\b|pendel', s_[:m.end()], re.I):
                return (m.group('a') or m.group('b')).strip(' .'), m.group('z').strip(' .')
            m = None
        if m and re.search(r'sperr|störung|unfall|einsatz|unterbroch|nicht\s+(?:bedien|befahr)|schaden|blockier|arbeiten', s_, re.I) \
                and not re.search(r'\bSEV\b|ersatz|\bbus(?:se)?\b|pendel', s_[:m.end()], re.I):
            return tuple(x.strip(' .') for x in m.groups())
    return None


def way_ends(item, line_nums):
    """{'5': ('Südring', 'Hasselbachplatz')}: "ab Südring über …", "über … zum Südring": where the way round begins and ends."""
    out = {}
    for row in re.split(r'\n+', spaced(item.get('desc'))):
        for s_ in re.split(r'(?<=[a-zäöüß\d)][.!?])\s+(?=[A-ZÄÖÜ])', row):
            v = re.search(r'\b[üÜ]ber\b', s_)
            if not v:
                continue
            a = re.search(r'\b[Aa]b\s+(?:der\s+|dem\s+)?([A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*(?:\s+[A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*)*)\s+(?:\w+\s+){0,3}$', s_[:v.start()])
            z = re.search(r'(?<!zurück )\b(?:zum|zur)\s+([A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*(?:\s+[A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*)*)', s_[v.end():]) or re.search(r'\bab\s+([A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*(?:\s+[A-ZÄÖÜ](?:[\wäöüß-]|(?<=tr)\.)*)*)\s+(?:\w+\s+)?planmäßig', s_[v.end():])
            head = _HEAD.match(row)
            for n in (line_nums(head.group(1)) if head else []) or line_nums(item.get('title')):
                out.setdefault(n, (a and a.group(1), z and z.group(1)))
    return out


def far_end(item, line_nums):
    """{'2': 'Leipziger Chaussee'} from "Linie 2 fährt ab … über S-Bahnhof Buckau nach Leipziger Chaussee": where the way named ends.
    (Whether that is a foreign place or just the usual end of the line, only the map can tell.)"""
    out, cur = {}, line_nums(item.get('title'))
    for row in re.split(r'\n+', spaced(item.get('desc'))):
        h = _HEAD.match(row)
        cur = (line_nums(h.group(1)) or cur) if h else cur
        for s_ in [p for x in re.split(r'(?<=[a-zäöüß\d)][.!?])\s+(?=[A-ZÄÖÜ])', row) for p in _by_line(x)]:
            v = re.search(r'\b[üÜ]ber\b', s_)
            if not v or not re.search(r'fahr|fähr|verkehr|leite|umleit', row, re.I) or re.search(r'planmäßig|regulär|normal|zurück|SEV|ersatz|\bbus', s_, re.I):
                continue
            z = re.search(r'\b(?:nach|zum|zur|bis)\s+(?:zum\s+|zur\s+)?(?:Haltestelle\s+)?([A-ZÄÖÜ][\wäöüß./-]*(?:\s+[A-ZÄÖÜ][\wäöüß./-]*|\s*\([^)]*\))*)', s_[v.end():])
            if z:
                for n in line_nums(s_[:v.start()]) or cur:
                    out.setdefault(n, z.group(1).strip(' .'))
    return out


_NAME = r'[A-ZÄÖÜ][\wäöüß./-]*(?:\s+[A-ZÄÖÜ][\wäöüß./-]*|\s*\([^)]*\))*'
_FROM_TO = re.compile(r'\b[aA]b\s+(?:der\s+|dem\s+)?(?:Haltestelle\s+)?(' + _NAME + r')\s+(?:weiter\s+|direkt\s+|nur\s+)?(?:nach|zum|zur|bis)\s+(?:zum\s+|zur\s+)?(?:Haltestelle\s+)?(' + _NAME + ')')


def from_to(item, line_nums):
    """{'5': ('Listemannstr.', 'Alte Neustadt')} from "Linie 5 fährt ab Listemannstr. nach Alte Neustadt" (no way named)."""
    out, cur = {}, line_nums(item.get('title'))
    for row in re.split(r'\n+', spaced(item.get('desc'))):
        h = _HEAD.match(row)
        cur = (line_nums(h.group(1)) or cur) if h else cur
        for s_ in [p for x in re.split(r'(?<=[a-zäöüß\d)][.!?])\s+(?=[A-ZÄÖÜ])', row) for p in _by_line(x)]:
            m = _FROM_TO.search(s_)
            if m and not re.search(r'\büber\b|planmäßig|regulär|normal|zurück|wieder|SEV|ersatz|\bbus', s_, re.I):
                for n in line_nums(s_[:m.start()]) or cur:
                    out.setdefault(n, (_dot(m.group(1)), _dot(m.group(2))))
    return out


def only_between(item, line_nums):
    """{'10': ['Sudenburg', 'Betriebshof Nord']} from "Die Bahnen fahren nur zwischen Sudenburg und Betriebshof Nord."""
    out = {}
    for row in re.split(r'\n+', spaced(item.get('desc'))):
        m = re.search(r'\b(?:fahren|fährt|verkehr\w+)\s+(?:\w+\s+)?nur\s+(?:noch\s+)?' + _STRETCH_OF.pattern, row)
        if m:
            for n in line_nums(row[:m.start()]) or line_nums(item.get('title')):
                out[n] = [m.group(1).strip(' .'), m.group(2).strip(' .')]
    return out


def place_pos(name, text):
    """Where a stop is named as a PLACE in the text (flat()): not "Richtung X", "nach X", "ab X", "bis X".
    -> position, or None when it is never named that way."""
    best = None
    for f in {flat(name), *[flat(x) for x in str(name).split('/') if len(x) > 7]}:
        i = text.find(f) if len(f) >= 3 else -1
        while i >= 0:
            if not re.search(r'\b(?:richtung|nach|ab|bis|zum|zur|uber|über)\s+(?:zu[mr]?\s+|haltestelle\s+)?(?:[\wäöü ]{3,30}\s(?:und|bzw)\s)?(?:[\wäöü ]{2,30}/\s*)?$', text[:i]) and (best is None or i < best):
                best = i
            i = text.find(f, i + 1)
    return best


_END = re.compile(r'\b(?:fahren|fährt|verkehrt|verkehren|enden|endet|wenden|wendet)\b(?P<mid>[^.!?]{0,40}?)\b(?:bis|zum|zur|nach|an\s+der|am|in)\s+'
                  r'(?:zum\s+|zur\s+)?(?:Haltestelle\s+)?(?P<to>[A-ZÄÖÜ][\wäöüß./-]*(?:\s+/\s*[A-ZÄÖÜ][\wäöüß.-]*|\s+[A-ZÄÖÜ][\wäöüß./-]*|\s*\([^)]*\))*)')


_END_ROUND = re.compile(r'\b(?:(?:wird|werden)\s+(?:\w+\s+)?|[Uu]mleitung\s+|leiten\s+(?:\w+\s+)?um:?\s+)(?:bis\s+)?(?:[Zz]um|[Zz]ur|[Nn]ach|[Bb]is)\s+(?:Haltestelle\s+)?'
                        r'(?P<to>[A-ZÄÖÜ][\wäöüß./-]*(?:\s+[A-ZÄÖÜ][\wäöüß./-]*|\s*\([^)]*\))*)(?=\s+(?:umgeleitet|umgelenkt|geführt|geleitet)|\s*[.!]?\s*$)')


_AND_LINE = re.compile(r'\s*(?:,|\bund\b)\s+(?=(?:mit\s+)?(?:die\s+|der\s+)?Linien?\s+N?\d)')
_LINE_TO = re.compile(r'\bLinien?\s+(?:N?\d+[,\s]*(?:und\s+)?)+(?:\w+\s+){0,2}?(?:nur\s+)?(?:bis|nach|zum|zur)\s+(?:zum\s+|zur\s+)?(?:Haltestelle\s+)?(?P<to>[A-ZÄÖÜ][\wäöüß./-]*(?:\s+[A-ZÄÖÜ][\wäöüß./-]*|\s*\([^)]*\))*)')


def _by_line(sent):
    """"mit der Linie 1 bis Zoo und mit der Linie 9 nach Rothensee" -> one piece for each line"""
    pieces = _AND_LINE.split(sent)
    return pieces if len(pieces) > 1 and all(re.search(r'Linien?\s+N?\d', p) for p in pieces) else [sent]


_PART = re.compile(r'^\W*(?:Linie\s+(?P<no>N?\d+)\s*[,:–-]?\s*)?(?:(?:Teil|Ast|Abschnitt)\s+)?(?P<part>Nord|Süd|Ost|West)(?:ast|teil|abschnitt|seite|en)?\s*:\s*(?P<rest>.+)$', re.I)


def _dot(name):
    name = name.strip(' .')
    return re.sub(r'(?<=[Ss]tr)$', '.', name)


def parts(item, line_nums):
    """A line cut in two: "Linie 1 / Nord: Kannenstieg – Neustädter See / Süd: Sudenburg – Zoo"
    -> {'1': [('Nord', ['Kannenstieg', 'Neustädter See']), ('Süd', ['Sudenburg', 'Zoo'])]}
    A whole way written with arrows, without Nord / Süd, comes as one part: {'8': [('', ['Westerhüsen', …])]}"""
    out, cur = {}, line_nums(item.get('title'))
    text = re.sub(r'(?<=\S)[ \t]+(?=(?:Nord|Süd|Ost|West)(?:ast|teil|abschnitt)?\s*:)', '\n', spaced(item.get('desc')))
    for row in re.split(r'\n+', text):
        m = _PART.match(row)
        if not m:
            h = re.match(r'^\W*(Linien?\s+N?\d[\dN,\s]*(?:und\s+N?\d+)?)\s*(?::|$)', row)
            cur = line_nums(h.group(1)) if h else cur
            loop = _ROUND.search(row)                  # "vom Kannenstieg über Südring, Jordanstraße und Verkehrsbetriebe zurück zum Kannenstieg"
            if loop and norm(loop.group('home')) == norm(loop.group('end')):
                home = loop.group('home').split('/')[0].strip()      # "vom Barleber See/Rothensee": both come the same way
                over = [_dot(re.sub(r'^(?:die|den|der|das)\s+', '', x.strip())) for x in re.split(r'\s*,\s*|\s+(?:und|sowie)\s+', loop.group('way')) if x.strip()]
                if over and all(re.match(r'[A-ZÄÖÜ]', x) for x in over):
                    for n in line_nums(row[:loop.start()]) or cur:
                        out.setdefault(n, []).append(('', [home, *over, home]))
                    continue
            whole = [_dot(x) for x in re.split(r'\s*(?:-+>|→)\s*', row[h.end():] if h else row)]
            if len(whole) > 2 and all(re.match(r'[A-ZÄÖÜ]', x) and len(x) < 45 for x in whole):      # "Westerhüsen -> … -> Westerhüsen"
                for n in cur:
                    out.setdefault(n, []).append(('', whole))
            continue
        rest = re.sub(r'\b(?:fährt|fahren|verkehrt|verkehren|pendelt|pendeln|die|bahnen|bahn|nur|von|zwischen|haltestellen?|und\s+zurück)\b\s*', '', m.group('rest'), flags=re.I)
        rest = re.sub(r'^\s*(?:bis|nach|zum|zur)\s+(?:zum\s+|zur\s+)?', '', rest.strip(' .'))
        names = [x.strip(' .') for x in re.split(r'\s*(?:<?-+>|<-+>?|<>|↔|→|–|—)\s*|\s+-\s+|\s+(?:bis|nach|und)\s+(?:zum\s+|zur\s+)?', rest) if x.strip(' .')]
        names = [_dot(re.sub(r'^(?:bis|nach|zum|zur|der|dem)\s+', '', x)) for x in names]
        if names and all(re.match(r'[A-ZÄÖÜ]', x) for x in names):
            for n in line_nums('Linie ' + m.group('no')) if m.group('no') else cur:
                out.setdefault(n, []).append((m.group('part').capitalize(), names))
    return {n: v for n, v in out.items() if len(v) > 1 or not v[0][0]}


def new_end(item, line_nums, every=()):
    """{'4': ['Messegelände']} from "Wir fahren zum Messegelände." / "verkehren nur bis Buckau (Wasserwerk)"."""
    out, cur = {}, line_nums(item.get('title')) or list(every)     # every: "Alle Linien fahren …"
    for row in re.split(r'\n+', spaced(item.get('desc'))):
        h = _HEAD.match(row)
        if h:
            cur = line_nums(h.group(1)) or cur
        for sent in [p for x in re.split(r'(?<=[a-zäöüß\d)][.!?])\s+(?=[A-ZÄÖÜ])', row) for p in _by_line(x)]:
            if re.search(r'\b(?:über|zwischen|wieder|planmäßig|regulär|normal\w*)\b', sent, re.I):
                continue
            m = _LINE_TO.search(sent) or _END.search(sent) or _END_ROUND.search(sent)
            if m:
                to = [m.group('to').strip(' .')]
                more = re.match(r'\s*(?:und|oder|bzw\.?|/)\s+(?:zum\s+|zur\s+|nach\s+|bis\s+)?([A-ZÄÖÜ][\wäöüß./-]*(?:\s+[A-ZÄÖÜ][\wäöüß./-]*)*)', sent[m.end():])
                if more and re.search(r'abwechselnd|im\s+wechsel|wechselweise', sent, re.I):
                    to.append(more.group(1).strip(' .'))
                for n in line_nums(sent[:m.start('to')]) or cur:
                    out.setdefault(n, to)
    return out


def district(item, stops):
    """Points of the part of town a message names ("Falschparker in Cracau"): stops called "Cracau, …"."""
    for text in (item.get('title'), item.get('desc')):
        for d in sorted(_DISTRICTS, key=len, reverse=True):
            if re.search(r'\b(?:in|im|bereich|stadtteil|raum)\s+(?:der\s+|dem\s+)?' + re.escape(d) + r'(?![\w-]|\s*/)', text or '', re.I):
                got = [[p[1], p[2]] for p in locate(_DISTRICTS[d], stops) if p[1] is not None]
                if got:
                    return d, got
        for m in re.finditer(r'\bin\s+(?:der\s+|dem\s+)?([A-ZÄÖÜ][a-zäöüß]{3,}(?:\s[A-ZÄÖÜ][a-zäöüß]{3,})?)', text or ''):
            for name in (m.group(1), m.group(1).split()[0]):
                got = [[p[0], p[1]] for n, p in stops.items() if re.match(re.escape(name) + r'(?:\s*[,/(]|$)', str(n))]
                if got:
                    return name, got
    # "Oberleitungsschaden Europaring": a stretch of track as the place (not as the way round)
    first = f"{item.get('title') or ''}. " + re.split(r'(?<=[a-zäöüß])[.!?]\s|\n', item.get('desc') or '')[0]
    for d in sorted(_STRETCH, key=len, reverse=True):
        m = re.search(r'(?<![\wäöüß])' + re.escape(d) + r'(?![\wäöüß])', first, re.I)
        if m and not re.search(r'\büber\b[^.]*$', first[:m.start()], re.I):
            got = [[p[1], p[2]] for p in locate(_STRETCH[d], stops) if p[1] is not None]
            if got:
                return m.group(0), got
    return '', []
