"""Verkehrsmelder -> Discord.

Neue Meldungen, Änderungen und "erledigt" werden zu Ereignissen. Zugestellt werden sie
  1. vom eigenen Discord-Bot (er fragt alle ~30 s nach: GET /api/bot/stoerungen, dann /ack), oder
  2. wenn der Bot sie nicht binnen GRACE Sekunden abgeholt und bestätigt hat: über den Discord-Webhook.

Der Zustand (gesehene Meldungen, offene Ereignisse) liegt im gemeinsamen Speicher, damit ein
Neustart des Servers weder alte Meldungen neu meldet noch welche verschluckt.
"""
import datetime
import json
import re
import threading
import time

GRACE = 150            # seconds the bot gets before the webhook takes over
KEEP_UNSENT = 12 * 3600  # older undelivered events are dropped (nobody wants yesterday's news at 7 am)
KEEP_SENT = 24 * 3600
MISSING_ROUNDS = 2     # a message must be gone this many looks in a row before it counts as over
UPDATE_GAP = 30 * 60   # at most one "aktualisiert" per message and half hour

EMOJI = {'construction': '🚧', 'accident': '🚨', 'police': '🚨', 'event': '🎪', 'defect': '⚠️', 'parked': '🚗', 'blocked': '🚗', 'closure': '⛔',
         'delay': '🐌', 'weather': '🌩️', 'other': '⚠️'}
KIND_LABEL = {'accident': 'Unfall', 'parked': 'Falschparker', 'blocked': 'Gleis blockiert', 'closure': 'Sperrung', 'police': 'Polizei-/Rettungseinsatz', 'construction': 'Bauarbeiten',
              'event': 'Veranstaltung', 'defect': 'Technische Störung', 'delay': 'Verzögerungen', 'weather': 'Unwetter', 'other': 'Störung'}
# finer than the kind of the live map: what exactly is going on (sign, name, emoji)
_SIGNS = (
    ('police', 'bomb', 'Bombenfund', '💣', r'bombe|weltkriegs|kampfmittel'),
    ('police', 'fire', 'Feuerwehreinsatz', '🚒', r'feuerwehr|\bbrand\b|\bbrennt|\bfeuer\b'),
    ('police', 'medical', 'Rettungseinsatz', '🚑', r'rettungs|notarzt|personenschaden|medizinisch'),
    ('police', 'police', 'Polizeieinsatz', '🚓', r'polizei'),
    ('defect', 'power', 'Stromstörung', '⚡', r'oberleitung|fahrleitung|stromausfall|stromversorgung'),
    ('defect', 'water', 'Rohrbruch', '💧', r'rohrbruch'),
    ('weather', 'snow', 'Schnee und Glätte', '❄️', r'glätte|schnee|\beis\b|\bvereis'),
    ('weather', 'water', 'Hochwasser', '🌊', r'hochwasser|überflut'),
    ('other', 'fire', 'Brand', '🔥', r'\bbrand\b|\bbrennt|\bfeuer\b'),
)


def sign(item):
    """-> (name of the sign in the picture, what to call it, emoji). The title counts more than the text."""
    kind = item.get('kind') or 'other'
    for text in (item.get('title') or '', item.get('desc') or ''):
        for k, s, label, emoji, rx in _SIGNS:
            if k == kind and re.search(rx, text, re.I):
                return s, label, emoji
    return kind, KIND_LABEL.get(kind, 'Störung'), EMOJI.get(kind, '⚠️')


_SEV = re.compile(r'\bSEV\b|Schienenersatz|Ersatzverkehr|Ersatzbus', re.I)


def sev(item):
    """Do buses run instead? 'yes' | 'no' | 'check' (is being looked into) | None (the message does not say).
    Updates stand on top of a message, so the first sentence about it counts."""
    for s in re.split(r'(?<=[a-zäöüß)]{2}[.!?])\s+|\n', f"{item.get('desc') or ''}\n{item.get('title') or ''}"):
        if not _SEV.search(s):
            continue
        if re.search(r'nicht\s+(?:möglich|eingerichtet|geplant|verfügbar|fahren|angeboten)|\bkann\b[^.]{0,40}\bnicht\b|\bkein(?:e[nrs]?)?\b[^.]{0,25}(?:SEV|ersatz)|\bohne\s+(?:SEV|schienenersatz|ersatz)|eingestellt|beendet|entfällt', s, re.I):
            return 'no'
        if re.search(r'geprüft|\bprüfen|angefragt|in\s+(?:Planung|Vorbereitung|Organisation)|organisier|wird\s+(?:gerade\s+|derzeit\s+|aktuell\s+)?(?:vorbereitet|geplant)', s, re.I):
            return 'check'
        return 'yes'
    return None


RED, AMBER, GREEN, BLUE = 0xDC2626, 0xF59E0B, 0x16A34A, 0x2563EB


def _words(t):
    return {w for w in re.findall(r'[a-zäöüß0-9]{3,}', (t or '').lower()) if w not in ('linie', 'linien', 'erledigt')}


def _similar(a, b):
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.6


def _norm_desc(t):
    return re.sub(r'\s+', '', (t or '')).lower()


# ---------------------------------------------------------------- Discord shows day lines only
_NIGHT = re.compile(r':N\s?\d+$', re.I)
_NIGHT_NO = re.compile(r'^(?:und\s+)?(?:Nachtlinien?\s+)?N\s?\d+$', re.I)
_LIST = re.compile(r'^(\s*)((?:Nacht|Straßenbahn|Bus)?linien?)\s+([^:]{1,120}?)\s*(?=:|$)', re.I)


def is_night(key):
    return bool(_NIGHT.search(key or ''))


def _day_list(text):
    """"Linien 3, 9, N3 und SEV 40: …" -> "Linien 3, 9 und SEV 40: …"; None when only night lines are left out of it."""
    m = _LIST.match(text or '')
    if not m:
        return text
    parts = [p.strip() for p in re.split(r'\s*,\s*(?:und\s+)?|\s+und\s+|\s+sowie\s+', m.group(3)) if p.strip()]
    if not all(re.match(r'^(?:SEV\s?|N\s?)?\d{1,3}$', p, re.I) for p in parts):
        return text                                    # a sentence, not a list of lines
    day = [p for p in parts if not _NIGHT_NO.match(p)]
    if len(day) == len(parts):
        return text
    if not day:
        return None
    names = ', '.join(day[:-1]) + ' und ' + day[-1] if len(day) > 1 else day[0]
    return f"{m.group(1)}{'Linien' if len(day) > 1 else 'Linie'} {names}{text[m.end():]}"


def day_item(item):
    """The message without its night lines - or None when it is about night lines only."""
    lines = item.get('lines') or []
    day = [k for k in lines if not is_night(k)]
    if lines and not day:
        return None
    if len(day) == len(lines):
        return item
    out = dict(item, lines=day, title=_day_list(item.get('title')) or item.get('title'))
    for f in ('served', 'skipped', 'detour', 'planned', 'cut', 'ends', 'split'):
        if item.get(f):
            out[f] = {k: v for k, v in item[f].items() if not is_night(k)}
    rows, drop = [], False
    for row in (item.get('desc') or '').split('\n'):
        if re.match(r'^\s*(?:[\wäöüß]*linien?\b|Schienenersatzverkehr|SEV\b)[^:]{0,120}:', row, re.I):
            new = _day_list(row)
            drop = new is None                         # "Linien N3, N4 und N5: …" with everything below it
            row = new
        if not drop:
            rows.append(row)
    out['desc'] = '\n'.join(rows)
    return out


def _changed(old, new):
    """Did the text really change? A text that is only cut off ("… Weiterlesen"), or is complete
    again after that, is the same message."""
    a, b = _norm_desc(old), _norm_desc(new)
    if a == b:
        return False
    cut = lambda t: re.sub(r'(?:\[?…\]?|\.\.\.)?weiterlesen.*$', '', t)
    if cut(b) != b or len(b) < len(a):
        return not a.startswith(cut(b))
    return not (cut(a) != a and b.startswith(cut(a)))


def _slim(it):
    """What an event keeps of a map item (geometry for the picture, text for the embed)."""
    return {k: it.get(k) for k in ('id', 'title', 'desc', 'time', 'critical', 'done', 'lines', 'kind',
                                   'detour', 'closed', 'stops', 'pins', 'planned', 'oneway', 'also', 'closedAt', 'slow', 'net', 'split', 'derived', 'cut', 'ends', 'served', 'skipped', 'starts', 'from', 'until', 'way', 'gone') if k in it}


class Feed:
    def __init__(self, load=None, save=None):
        self._load, self._save = load, save
        self.lock = threading.Lock()
        self.state = None
        self.bot_seen = 0          # last time the bot asked (not stored)

    # ------------------------------------------------------------ state
    def _st(self):
        if self.state is None:
            st = None
            try:
                st = self._load() if self._load else None
            except Exception as ex:
                print(f"[WARN] Discord-Feed laden: {ex}")
            st = st if isinstance(st, dict) else {}
            st.setdefault('seen', {})
            st.setdefault('events', [])
            st.setdefault('seq', 0)
            st.setdefault('boot', False)
            self.state = st
        return self.state

    def _store(self):
        sig = json.dumps(self.state, sort_keys=True, ensure_ascii=False)
        if self._save and sig != getattr(self, '_sig', None):
            self._sig = sig
            try:
                self._save(json.loads(sig))
            except Exception as ex:
                print(f"[WARN] Discord-Feed speichern: {ex}")

    def _add(self, kind, item, now):
        st = self.state
        st['seq'] += 1
        st['events'].append({'seq': st['seq'], 'kind': kind, 'item': _slim(item), 'ts': now,
                             'claimed': 0, 'acked': None, 'via': None})

    # ------------------------------------------------------------ input
    def observe(self, items, now=None):
        """items: the entries of /api/disruptions/map (all current Verkehrsmelder messages)."""
        now = now or time.time()
        with self.lock:
            st = self._st()
            seen = st['seen']
            if not st['boot']:                         # first look ever: remember, don't announce the old stuff
                for it in items:
                    seen[it['id']] = {'done': bool(it.get('done')), 'title': it.get('title'), 'desc': _norm_desc(it.get('desc')),
                                      'miss': 0, 'upd': 0, 'item': _slim(it)}
                st['boot'] = True
                self._store()
                return 0
            before = len(st['events'])
            now_ids = {it['id'] for it in items}
            vanished = [i for i in seen if i not in now_ids and not seen[i]['done']]
            for it in items:
                i = it['id']
                done = bool(it.get('done'))
                rec = seen.get(i)
                if rec is None:
                    # the Verkehrsmelder's id is the title: an edited title looks like a new message
                    twin = next((v for v in vanished if _similar(seen[v]['title'], it.get('title'))), None)
                    if twin is not None:
                        old = seen.pop(twin)
                        vanished.remove(twin)
                        rec = seen[i] = dict(old, title=it.get('title'), miss=0, item=_slim(it))
                        if done and not old['done']:
                            self._add('done', it, now)
                            rec['done'] = True
                        continue
                    seen[i] = {'done': done, 'title': it.get('title'), 'desc': _norm_desc(it.get('desc')),
                               'miss': 0, 'upd': 0, 'item': _slim(it)}
                    if not done:                       # a message that arrives already "erledigt": nothing to say
                        self._add('new', it, now)
                    continue
                rec['miss'] = 0
                if done and not rec['done']:
                    self._add('done', it, now)
                elif not done and rec['done']:         # "erledigt" was taken back
                    self._add('new', it, now)
                elif not done and _changed(rec.get('desc'), it.get('desc')) and now - rec.get('upd', 0) > UPDATE_GAP:
                    self._add('update', it, now)
                    rec['upd'] = now
                elif not done and it.get('detour') and not (rec.get('item') or {}).get('detour') and not rec.get('way'):
                    self._add('update', dict(it, way=True), now)   # the live timetable now shows how the line runs
                    rec['way'] = True
                rec.update(done=done, title=it.get('title'), desc=_norm_desc(it.get('desc')), item=_slim(it))
            for i in list(seen):
                if i in now_ids:
                    continue
                rec = seen[i]
                rec['miss'] = rec.get('miss', 0) + 1
                if rec['miss'] >= MISSING_ROUNDS:
                    if not rec['done']:
                        self._add('done', dict(rec.get('item') or {}, id=i, title=rec.get('title'), gone=True), now)
                    del seen[i]
            self._prune(now)
            self._store()
            return len(st['events']) - before

    def _prune(self, now):
        st = self.state
        st['events'] = [e for e in st['events']
                        if (e['acked'] is None and now - e['ts'] < KEEP_UNSENT) or (e['acked'] and now - e['acked'] < KEEP_SENT)]

    # ------------------------------------------------------------ bot side
    def pending(self, now=None):
        """Undelivered events for the bot (marked as 'claimed' so the webhook waits)."""
        now = now or time.time()
        with self.lock:
            st = self._st()
            self.bot_seen = now
            out = [e for e in st['events'] if e['acked'] is None]
            for e in out:
                e['claimed'] = e['claimed'] or now      # only the first time: a bot that can't post must not block the webhook
            return [dict(e) for e in out]

    def ack(self, seqs, via='bot', now=None):
        now = now or time.time()
        with self.lock:
            st = self._st()
            n = 0
            for e in st['events']:
                if e['seq'] in seqs and e['acked'] is None:
                    e['acked'], e['via'] = now, via
                    n += 1
            if n:
                self._store()
            return n

    def event(self, seq):
        with self.lock:
            return next((dict(e) for e in self._st()['events'] if e['seq'] == seq), None)

    def overdue(self, now=None):
        """Events the bot didn't deliver in time -> for the webhook."""
        now = now or time.time()
        with self.lock:
            st = self._st()
            return [dict(e) for e in st['events'] if e['acked'] is None and now - e['ts'] >= GRACE
                    and (not e['claimed'] or now - e['claimed'] >= GRACE)]

    def info(self, now=None):
        now = now or time.time()
        with self.lock:
            st = self._st()
            return {'known': len(st['seen']), 'open': sum(1 for e in st['events'] if e['acked'] is None),
                    'sent': sum(1 for e in st['events'] if e['acked']), 'botSeenAgo': int(now - self.bot_seen) if self.bot_seen else None}


# ---------------------------------------------------------------- what is posted
def _line_text(keys, meta):
    out = []
    for k in keys or []:
        typ, _, short = k.partition(':')
        m = meta.get(k) or {}
        short = m.get('short') or short
        out.append(f"{'🚋' if typ == 'tram' else '🚌'} **{short}**")
    return ' · '.join(out)


def _stop_text(by_line, meta, derived=()):
    rows = []
    if by_line and len({tuple(str(s[0]) for s in v) for v in by_line.values()}) == 1:
        by_line = dict([next(iter(by_line.items()))])     # the same for all lines: say it once
    for k, stops in (by_line or {}).items():
        if k in derived and len(stops) > 7:            # half a line: "A bis B"
            clean = lambda n: re.sub(r'\s*\((Tram|Bus|Tram/Bus)\)$', '', str(n), flags=re.I)
            names = f"{clean(stops[0][0])} bis {clean(stops[-1][0])} ({len(stops)} Halte)"
        else:
            names = ' · '.join(re.sub(r'\s*\((Tram|Bus|Tram/Bus)\)$', '', str(s[0]), flags=re.I) for s in stops)
        short = (meta.get(k) or {}).get('short') or k.partition(':')[2]
        rows.append(f"**{short}:** {names}" if len(by_line) > 1 else names)
    return _clip('\n'.join(rows), 1000)


def _clip(t, n):
    t = (t or '').strip()
    return t if len(t) <= n else t[:n - 1].rsplit(' ', 1)[0] + ' …'


def message(event, meta=None, app_url='', image_name='stoerung.png'):
    """content + embed (Discord JSON) for one event – the same for bot and webhook."""
    meta = meta or {}
    it = event.get('item') or {}
    it = day_item(it) or it
    # a map only when there is something to show on it (not for "the app is down")
    has_map = bool(it.get('lines') or it.get('closed') or it.get('pins'))
    kind = event.get('kind')
    title = it.get('title') or 'Störung'
    lines = _line_text(it.get('lines'), meta)
    ts = datetime.datetime.fromtimestamp(event.get('ts') or time.time(), datetime.timezone.utc).isoformat()
    footer = {'text': 'Magdeburg Mobil · inoffiziell · Quelle: MVB-Verkehrsmelder · ohne Gewähr'}
    url = (app_url.rstrip('/') + '/?tab=alerts') if app_url else None
    if kind == 'done':
        desc = 'Die Meldung wurde beendet bzw. als erledigt markiert. Es sollte wieder planmäßig laufen.'
        if it.get('desc') and not it.get('gone'):
            desc = _clip(it.get('desc'), 1200)
        emb = {'title': _clip(f"✅ Wieder frei: {title}", 256), 'description': desc, 'color': GREEN,
               'footer': footer, 'timestamp': ts}
        if lines:
            emb['fields'] = [{'name': 'Linien', 'value': lines, 'inline': True}]
        if url:
            emb['url'] = url
        return {'content': '', 'embed': emb, 'image': False}
    crit = bool(it.get('critical')) or it.get('kind') in ('accident', 'police')
    _, art, emoji = sign(it)
    starts = None
    try:
        starts = datetime.date.fromisoformat(it.get('starts') or '')
    except ValueError:
        pass
    head = '🔄 Neuer Linienweg: ' if it.get('way') else '🔄 Aktualisiert: ' if kind == 'update' else f'{emoji} '
    fields = []
    if it.get('net'):
        fields.append({'name': 'Linien', 'value': '🚋 **Alle Linien** im Stadtgebiet' + (f'\nDirekt vor Ort: {lines}' if lines else ''), 'inline': True})
    elif lines:
        fields.append({'name': 'Linien', 'value': lines, 'inline': True})
    fields.append({'name': 'Art', 'value': art, 'inline': True})
    if it.get('time') and it.get('time') != 'Aktuell':
        fields.append({'name': 'Gemeldet', 'value': str(it.get('time'))[:60], 'inline': True})
    de = lambda x: '.'.join(reversed(x.split('-')))
    if it.get('slow'):
        fields.append({'name': 'Wo', 'value': ', '.join(it['slow']), 'inline': True})
    if it.get('from') or it.get('until'):
        span = ' '.join(([f"ab {de(it['from'])}"] if it.get('from') and not it.get('until') else [f"{de(it['from'])}"] if it.get('from') else [])
                        + ([f"bis {de(it['until'])}"] if it.get('until') else []))
        fields.append({'name': 'Zeitraum', 'value': span, 'inline': True})
    rows, round_ = [], []
    for k, two in (it.get('split') or {}).items():
        no = (meta.get(k) or {}).get('short') or k.partition(':')[2]
        plain = lambda x: re.sub(r' *[(](?:Tram|Bus|Tram/Bus)[)]$', '', str(x or '?'))
        (rows if len(two) > 1 else round_).extend([f"**{f'{no} {label}'.strip()}:** " + (' → '.join(map(plain, chain)) if chain else f'{plain(home)} ↔ {plain(end)}') for label, home, end, chain in two])
    if rows:
        fields.append({'name': '✂️ Linie geteilt', 'value': _clip('\n'.join(rows), 1000), 'inline': False})
    if round_:
        fields.append({'name': '🔁 Fährt zurzeit so', 'value': _clip('\n'.join(round_), 1000), 'inline': False})
    rows = []
    for k, ends in (it.get('ends') or {}).items():
        if k in (it.get('split') or {}):
            continue
        no = (meta.get(k) or {}).get('short') or k.partition(':')[2]
        rows.append(f"**{no}** fährt abwechselnd nach {' und '.join(ends)}" if len(ends) > 1 else
                    f"**{no}** fährt {'nach' if (it.get('planned') or {}).get(k) else 'nur bis'} {ends[0]}")
    if rows:
        fields.append({'name': '🏁 Neue Endstation', 'value': _clip('\n'.join(rows), 1000), 'inline': False})
    if it.get('served'):
        fields.append({'name': '🟢 Zusätzliche Halte' + (' voraussichtlich' if it.get('derived') else '') + (f" ({it['oneway']})" if it.get('oneway') else ''), 'value': _stop_text(it['served'], meta), 'inline': False})
    if it.get('also'):
        fields.append({'name': '❗ Fährt dort auch lang', 'value': _line_text(it['also'], meta) + '\nSteht nicht in der Meldung, könnte aber auch betroffen sein.', 'inline': False})
    if it.get('oneway'):
        fields.append({'name': 'Betroffen', 'value': f"nur {it['oneway']}" if not it['oneway'].startswith('nur') else it['oneway'], 'inline': True})
    if it.get('skipped'):
        lost = 'Halte entfallen voraussichtlich' if it.get('derived') else 'Halte entfallen'
        fields.append({'name': f"🔴 {lost}" + (f" ({it['oneway']})" if it.get('oneway') else ''), 'value': _stop_text(it['skipped'], meta, it.get('derived') or ()), 'inline': False})
    emb = {'title': _clip(head + title, 256), 'description': _clip(it.get('desc') or '', 1800) or None,
           'color': BLUE if kind == 'update' else (RED if crit else AMBER), 'fields': fields,
           'image': {'url': f'attachment://{image_name}'}, 'footer': footer, 'timestamp': ts}
    if url:
        emb['url'] = url
    emb = {k: v for k, v in emb.items() if v is not None}
    if not has_map:
        emb.pop('image', None)
    content = '' if kind == 'update' else '📅 **Angekündigt – gilt noch nicht!**' if starts else ('🚨 **Neue MVB-Störung!**' if crit else '💥 **Neue MVB-Meldung!**')
    return {'content': content, 'embed': emb, 'image': has_map}


def send_webhook(url, msg, png=None, image_name='stoerung.png', post=None):
    """Post one message to a Discord webhook (multipart with the picture). Returns True when it went out."""
    import requests
    post = post or requests.post
    payload = {'content': msg.get('content') or '', 'embeds': [msg['embed']],
               'username': 'MVB-Störungen (inoffiziell)', 'allowed_mentions': {'parse': []}}
    if not png:
        payload['embeds'][0].pop('image', None)
        r = post(url, json=payload, timeout=15)
    else:
        r = post(url, data={'payload_json': json.dumps(payload, ensure_ascii=False)},
                 files={'files[0]': (image_name, png, 'image/png')}, timeout=20)
    ok = 200 <= getattr(r, 'status_code', 0) < 300
    if not ok:
        print(f"[WARN] Discord-Webhook: HTTP {getattr(r, 'status_code', '?')} {str(getattr(r, 'text', ''))[:200]}")
    return ok
