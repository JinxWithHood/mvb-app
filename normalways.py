"""Welchen Weg fährt eine Straßenbahn normalerweise? Gelernt aus den Tagen vor einer Störung.

OpenStreetMap hinkt dem Liniennetz oft hinterher. Darum merkt sich der Server von den letzten Tagen,
wie die Linien wirklich gefahren sind. Beginnt eine Meldung, wird der Stand davor für sie eingefroren
und mit dem aktuellen Weg verglichen.

Zustand: {'days': {'2026-12-30': {'tram:9': {'pts': [[…]], 'st': [[name, lat, lon]]}}}, 'msg': {id: {…}}}
"""
import datetime
import re

KEEP_DAYS = 4          # days with data that are remembered
GONE_DAYS = 3          # a message that vanished is forgotten after this
_MONTHS = ('januar', 'februar', 'märz', 'april', 'mai', 'juni', 'juli', 'august', 'september', 'oktober', 'november', 'dezember')
_DATE = r'(\d{1,2})\.\s?(?:(\d{1,2})\.\s?(\d{4}|\d{2}(?!\d))?|(' + '|'.join(_MONTHS) + r')(?:\s(\d{4}))?)'
_WD = r'(?:(?:mo|diens|donners|frei|sams|sonn)n?tag|mittwoch|sonnabend)'
_START = re.compile(r'(?<!\w)(?:ab|vom|seit|von)\s+(?:dem\s+)?(?:' + _WD + r',?\s+)?(?:(?:den|dem)\s+)?' + _DATE, re.I)


_END = re.compile(r'(?<!\w)bis\s+(?:(?:voraussichtlich|einschließlich|zum|mindestens)\s+)*(?:' + _WD + r',?\s+)?(?:(?:den|dem|zum)\s+)?' + _DATE, re.I)
_BACK = re.compile(r'\bwieder\b|aufgehoben|\bendet\b|\bbeendet\b|abgeschlossen', re.I)     # "Ab 5. Januar fährt sie wieder …"


def _date(m, today):
    month = int(m.group(2)) if m.group(2) else _MONTHS.index(m.group(4).lower()) + 1
    year = m.group(3) or m.group(5)
    try:
        if year:
            return datetime.date(int(year) + (2000 if len(year) == 2 else 0), month, int(m.group(1)))
        cand = [datetime.date(y, month, int(m.group(1))) for y in (today.year - 1, today.year, today.year + 1)]
    except ValueError:
        return None
    return min(cand, key=lambda d: abs((d - today).days))


def _sentences(text):
    """Sentences, without cutting at the dots of a date ("11.01. bis", "9. Juli")."""
    return re.split(r'(?<=[^\d\s][.!?])\s+|\n+', text or '')


def end_date(item, today):
    """Last day of a message ("bis 07.02.2027", "bis voraussichtlich 12. März 2027") or None."""
    for text in (item.get('title'), item.get('desc')):
        for sent in _sentences(text):
            m = _END.search(sent)
            d = _date(m, _ref(item, today)) if m else None
            if d:
                return d
    return None


def _ref(item, today):
    """Dates without a year are meant from the day the message was written ("05.06.2026, 09:13 Uhr")."""
    m = re.match(r'\s*(\d{1,2})\.(\d{1,2})\.(\d{4})', str(item.get('time') or ''))
    try:
        return datetime.date(int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else today
    except ValueError:
        return today


def start_date(item, today):
    """First day a message is about ("ab Montag, 11. Januar", "vom 11.01. bis 05.02.") or None."""
    for text in (item.get('title'), item.get('desc')):
        for sent in _sentences(text):
            m = _START.search(sent)
            if not m or (_BACK.search(sent) and not re.search(r'gesperrt|sperrung', sent, re.I)):
                continue
            d = _date(m, _ref(item, today))
            if d:
                return d
    return None


def record(state, lines, today):
    """Remember today's ways: lines = {key: [shape, …]} with shape = {'pts', 'st'}. True when something changed."""
    days = state.setdefault('days', {})
    day = days.setdefault(today.isoformat(), {})
    changed = False
    for key, shapes in lines.items():
        pts = [s['pts'] for s in shapes if len(s.get('pts') or []) > 1]
        if not pts:
            continue
        st = {x[0]: [x[0], x[1], x[2]] for s in shapes for x in s.get('st') or [] if not x[3]}
        new = {'pts': pts, 'st': list(st.values())}
        if len(pts) >= len((day.get(key) or {}).get('pts') or []) and day.get(key) != new:
            day[key] = new
            changed = True
    if not day:
        days.pop(today.isoformat())
    for d in sorted(days)[:-KEEP_DAYS]:
        del days[d]
        changed = True
    return changed


def follow(state, items, today, similar=lambda a, b: False):
    """Freeze the normal ways for every message on the day it begins. True when something changed."""
    msgs = state.setdefault('msg', {})
    iso, changed = today.isoformat(), False
    ids = {it.get('id') for it in items}
    for it in items:
        i = it.get('id')
        rec = msgs.get(i)
        if rec is None:                                # an edited title gets a new id: keep what we know
            twin = next((o for o, r in msgs.items() if o not in ids and similar(r.get('title'), it.get('title'))), None)
            rec = msgs[i] = msgs.pop(twin) if twin else {'first': iso}
            changed = True
        begin = start_date(it, today)
        begin = begin.isoformat() if begin else rec['first']
        if rec.get('seen') != iso or rec.get('title') != it.get('title'):
            rec.update(seen=iso, title=it.get('title'))
            changed = True
        if begin <= iso and 'base' not in rec:
            base = {}
            for d in sorted(state.get('days') or {}):  # the newest day before the start wins
                if d < begin:
                    base.update(state['days'][d])
            rec['base'] = base
            changed = True
    limit = (today - datetime.timedelta(days=GONE_DAYS)).isoformat()
    for i in [i for i, r in msgs.items() if r.get('seen', iso) < limit]:
        del msgs[i]
        changed = True
    return changed


def base(state, item_id):
    return ((state.get('msg') or {}).get(item_id) or {}).get('base') or {}
