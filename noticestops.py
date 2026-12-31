"""Welche Halte entfallen oder kommen dazu? Steht oft wörtlich in der Meldung, je Linie:

    Linie 9: Verkehrt über Schönebecker Straße …
    Nicht bediente Haltestellen: Halberstädter Straße, Leipziger Straße und Am Fuchsberg.
    Zusätzlich bediente Haltestellen: Dodendorfer Straße, …
"""
import functools
import re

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
        m = (re.search(r'(?:^|\b(?:haltestellen?|bereich|am|der|die|den|dem|ist|sind)\s+)([A-ZÄÖÜ][\wäöüß./-]*(?:\s*[/-]?\s*[A-ZÄÖÜ][\wäöüß./-]*)*)\s+(?:ist\s+|sind\s+|derzeit\s+|aktuell\s+|voll\s?|komplett\s+)*(?:gesperrt|nicht\s+befahrbar)', sent)
             or re.search(r'(?:Voll)?[Ss]perrung\s+(?:am\s+|an\s+der\s+|der\s+|des\s+|im\s+Bereich\s+)?(?:Haltestelle\s+)?([A-ZÄÖÜ][\wäöüß./-]*(?:\s*[/-]?\s*[A-ZÄÖÜ][\wäöüß./-]*)*)', sent))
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


_MORE_THAN_SLOW = re.compile(r'sperr|umleit|umgeleitet|umgelenkt|umfahr|ersatz|\bsev\b|entf[aä]ll|ausfall|ausfäll|unterbroch|unterbrech|eingestellt|befahrbar|passierbar|'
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
    return re.sub(r'([:.!?])(?=[A-ZÄÖÜ–][\wäöüß\s])', r'\1 ', text or '')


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
        for x in {*norm(n).split('/'), norm(n).split(',')[0]}:      # "Alte Neustadt, Lostauer Str." -> "Alte Neustadt"
            parts.setdefault(x, []).append((n, p))
    out = []
    for name in names:
        k = norm(name)
        hit = by.get(k) or by.get('/'.join(reversed(k.split('/'))))
        if not hit:                                    # "Halberstädter Straße" -> "Halberstädter Str./Leipziger Str."
            cand = {n: p for x in k.split('/') for n, p in parts.get(x, [])}
            hit = next(iter(cand.items())) if len(cand) == 1 else None
        if not hit:
            like = [(n, p) for n, p in stops.items() if flat(n) == flat(str(name))]
            hit = like[0] if like else None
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
    # "In Richtung Kastanienstraße ab …", "nicht bediente Haltestellen in Richtung Kastanienstraße": always the same one
    to = [m.group(1) for m in re.finditer(r'(?:[Ff]ahrt)?[Rr]ichtung\s+([A-ZÄÖÜ][\wäöüß.-]*(?:\s+[A-ZÄÖÜ][\wäöüß.-]*)*)', t)]
    if not found and len(to) > 1 and len({flat(x) for x in to}) == 1:
        return f'Richtung {to[0].strip(" .")}'
    if len(found) == 1:
        return found.pop()
    if re.search(r'gegenrichtung\s+(?:ist\s+|sind\s+|bleibt\s+)?(?:davon\s+)?nicht\s+betroffen|gegenrichtung\s+(?:verkehrt|fährt)[^.]*(?:normal|planmäßig|regulär)', t, re.I) and not found:
        m = re.search(r'(?:Fahrt)?richtung\s+([A-ZÄÖÜ][\wäöüß./ -]{2,30}?)(?=[,.;:]|\s+(?:ist|sind|wird|werden|kommt|gesperrt|nicht)\b|$)', t)
        return f'Richtung {m.group(1).strip()}' if m else 'nur eine Richtung'
    return ''


_END = re.compile(r'\b(?:fahren|fährt|verkehrt|verkehren|enden|endet|wenden|wendet)\b(?P<mid>[^.!?]{0,40}?)\b(?:bis|zum|zur|nach|an\s+der|am|in)\s+'
                  r'(?:zum\s+|zur\s+)?(?:Haltestelle\s+)?(?P<to>[A-ZÄÖÜ][\wäöüß./-]*(?:\s*/\s*[A-ZÄÖÜ][\wäöüß.-]*|\s+[A-ZÄÖÜ][\wäöüß./-]*|\s*\([^)]*\))*)')


_END_ROUND = re.compile(r'\b(?:(?:wird|werden)\s+(?:\w+\s+)?|[Uu]mleitung\s+)(?:bis\s+)?(?:zum|zur|nach|bis)\s+(?:Haltestelle\s+)?'
                        r'(?P<to>[A-ZÄÖÜ][\wäöüß./-]*(?:\s+[A-ZÄÖÜ][\wäöüß./-]*|\s*\([^)]*\))*)(?=\s+(?:umgeleitet|umgelenkt|geführt|geleitet)|\s*[.!]?\s*$)')


def new_end(item, line_nums, every=()):
    """{'4': ['Messegelände']} from "Wir fahren zum Messegelände." / "verkehren nur bis Buckau (Wasserwerk)"."""
    out, cur = {}, line_nums(item.get('title')) or list(every)     # every: "Alle Linien fahren …"
    for row in re.split(r'\n+', spaced(item.get('desc'))):
        h = _HEAD.match(row)
        if h:
            cur = line_nums(h.group(1)) or cur
        for sent in re.split(r'(?<=[a-zäöüß\d)][.!?])\s+(?=[A-ZÄÖÜ])', row):
            if re.search(r'\b(?:über|zwischen|wieder|planmäßig|regulär|normal\w*)\b', sent, re.I):
                continue
            m = _END.search(sent) or _END_ROUND.search(sent)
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
