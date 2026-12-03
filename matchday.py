"""Letztes Spielergebnis des 1. FC Magdeburg (für das Blau-Weiß-Design).

Quelle: OpenLigaDB (frei, ohne Schlüssel). `getmatchesbyteam/<Filter>/<Wochen zurück>/<Wochen voraus>`
liefert die Spiele über alle dort gepflegten Wettbewerbe (Liga, Pokal).
"""
import datetime
import threading
import time

URL = 'https://api.openligadb.de/getmatchesbyteam/Magdeburg/{past}/{future}'
CLUB = '1. fc magdeburg'
NOT_US = ('frauen', 'damen', ' ii', 'u23', 'u21', 'u19', 'u17', 'jugend')
TTL = 600            # normally 10 minutes
TTL_LIVE = 90        # while a match is running
LIVE_WINDOW = 3 * 3600


def _is_us(team):
    name = ((team or {}).get('teamName') or '').lower()
    return CLUB in name and not any(w in name for w in NOT_US)


def _ts(m):
    raw = m.get('matchDateTimeUTC') or ''
    try:
        return datetime.datetime.fromisoformat(raw.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def _score(m):
    """(home, away, label) from the last result stage (Endergebnis, n. V., i. E.)."""
    res = [r for r in (m.get('matchResults') or []) if r.get('pointsTeam1') is not None]
    if not res:
        return None
    r = max(res, key=lambda r: (r.get('resultOrderID') or 0, r.get('resultTypeID') or 0))
    name = (r.get('resultName') or '').lower()
    label = 'i. E.' if 'elfmeter' in name else ('n. V.' if 'verlängerung' in name else '')
    return int(r['pointsTeam1']), int(r['pointsTeam2']), label


def _team(t):
    return {'name': t.get('teamName') or '', 'short': t.get('shortName') or t.get('teamName') or ''}


# OpenLigaDB also holds fan-made copies of the schedule (e.g. "bl2h", club leagues like "dsc") with
# placeholder kick-off times that are never updated. Only leagues that are actually kept up to date count:
# the official ones, plus any league in which our matches really got results.
OFFICIAL = {'bl1', 'bl2', 'bl3', 'dfb', 'dfbpokal', 'pokal'}


def _trusted(matches):
    good = set(OFFICIAL)
    for m in matches or []:
        if isinstance(m, dict) and m.get('matchIsFinished') and _score(m) and (_is_us(m.get('team1')) or _is_us(m.get('team2'))):
            good.add((m.get('leagueShortcut') or '').lower())
    return [m for m in matches or [] if isinstance(m, dict) and (m.get('leagueShortcut') or '').lower() in good]


def pick(matches, now=None):
    """The latest finished match of the club – or the one running right now."""
    now = now or time.time()
    ours = []
    for m in _trusted(matches):
        if not (_is_us(m.get('team1')) or _is_us(m.get('team2'))):
            continue
        ts = _ts(m)
        if ts is None or ts > now:
            continue
        live = not m.get('matchIsFinished') and now - ts < LIVE_WINDOW
        if not m.get('matchIsFinished') and not live:
            continue
        sc = _score(m)
        if sc is None and not live:
            continue
        ours.append((ts, m, sc, live))
    if not ours:
        return None
    ts, m, sc, live = max(ours, key=lambda x: x[0])
    home = _is_us(m.get('team1'))
    h, a, label = sc if sc else (0, 0, '')
    us, them = (h, a) if home else (a, h)
    outcome = None if live else ('win' if us > them else 'loss' if us < them else 'draw')
    if label == 'i. E.' and not live:      # a shoot-out decides it even when the goals are level
        outcome = 'win' if us > them else 'loss'
    return {
        'home': _team(m.get('team1') or {}), 'away': _team(m.get('team2') or {}),
        'goalsHome': h, 'goalsAway': a, 'extra': label, 'weAreHome': home,
        'outcome': outcome, 'live': live, 'kickoff': int(ts),
        'competition': (m.get('leagueName') or '').strip(), 'round': ((m.get('group') or {}).get('groupName') or '').strip(),
    }


def pick_next(matches, now=None):
    """The club's next match that has not started yet."""
    now = now or time.time()
    best = None
    for m in _trusted(matches):
        if m.get('matchIsFinished'):
            continue
        if not (_is_us(m.get('team1')) or _is_us(m.get('team2'))):
            continue
        ts = _ts(m)
        if ts is None or ts <= now:
            continue
        if best is None or ts < best[0]:
            best = (ts, m)
    if not best:
        return None
    ts, m = best
    return {
        'home': _team(m.get('team1') or {}), 'away': _team(m.get('team2') or {}),
        'weAreHome': _is_us(m.get('team1')), 'kickoff': int(ts),
        'competition': (m.get('leagueName') or '').strip(), 'round': ((m.get('group') or {}).get('groupName') or '').strip(),
    }


class LastMatch:
    def __init__(self, http_get, load=None, save=None):
        self.http_get, self.load, self.save = http_get, load, save
        self.lock = threading.Lock()
        self.value, self.until = None, 0

    def get(self):
        """{'match': last result (or running match), 'next': next fixture} – either may be None."""
        now = time.time()
        with self.lock:
            if now < self.until:
                return self.value
        last = nxt = None
        for past, future in ((6, 8), (16, 12)):     # summer / winter breaks: look further if needed
            try:
                data = self.http_get(URL.format(past=past, future=future))
            except Exception:
                data = None
            last = last or pick(data, now)
            nxt = nxt or pick_next(data, now)
            if last and nxt:
                break
        value = {'match': last, 'next': nxt} if (last or nxt) else None
        if value and self.save and value != self.value:
            try:
                self.save(value)
            except Exception:
                pass
        if not value and self.load:              # API down: keep showing what we knew
            try:
                old = self.load() or None
                if old and 'match' not in old:   # stored by the older version: just the last match
                    old = {'match': old, 'next': None}
                if old and old.get('next') and old['next'].get('kickoff', 0) <= now:
                    old = dict(old, next=None)
                value = old
            except Exception:
                value = None
        live = bool(value and value.get('match') and value['match'].get('live'))
        soon = bool(value and value.get('next') and value['next']['kickoff'] - now < TTL)
        with self.lock:
            self.value = value
            self.until = now + (TTL_LIVE if live or soon else TTL if value else 120)
        return value
