"""Verbindungssuche – Fahrpreise und Zwischenhalte ("über").

Aus backend.py ausgelagert, damit die Verbindungslogik nicht im Riesen-Backend untergeht:
  * Fahrpreise: Preisstufe Magdeburg (010), INSA-Tarifauskunft, was das Deutschlandticket nicht abdeckt
  * Zwischenhalte: Eingaben lesen, Haltestellennamen vergleichen, jede Verbindung prüfen und markieren
backend.py importiert alles von hier; die Namen bleiben dort verfügbar (Tests, alte Aufrufe).
"""
import datetime
import re

import dbweb


def _parse_iso(s):
    try:
        return datetime.datetime.strptime(s[:16], '%Y-%m-%dT%H:%M') if s else None
    except ValueError:
        return None


def _short_stop(name):
    n = (name or '').replace('Magdeburg, ', '')
    return n[:-len(', Magdeburg')] if n.endswith(', Magdeburg') else n


# ---- Fahrpreis im Stadtgebiet: Preisstufe Magdeburg (010) des marego-Tarifs (wie im Tickets-Tab) ----
MD_TARIFF = {
    'kurz': {'ticket': 'Kurzstrecke', 'amount': 2.00, 'app': 1.80, 'child': None, 'valid': 30},
    'einzel': {'ticket': 'Einzelkarte', 'amount': 3.30, 'app': 3.00, 'child': 2.50, 'valid': 60},
}
_MD_RX = re.compile(r'\bmagdeburg\b', re.I)


def _md_leg(names, mvb):
    """Is this leg inside Magdeburg? Every stop name says so – or an MVB line whose stops carry no other town."""
    names = [n for n in names if n]
    near = re.compile(r'\(\s*b(?:ei|\.)?\s+magdeburg\s*\)|\bbei\s+magdeburg\b', re.I)   # "Burg (b Magdeburg)" is another town
    inside = lambda n: bool(_MD_RX.search(n)) and not near.search(n)
    if names and all(inside(n) for n in names):
        return True
    return bool(mvb) and not any((',' in n or near.search(n)) and not inside(n) for n in names)


def _md_price(transit, duration_min):
    if not transit or not all(l.get('md') for l in transit) or any(l['type'] == 'express' for l in transit):
        return None
    after_boarding = sum(len(l.get('stops') or []) + 1 for l in transit)     # the stop you board at doesn't count
    kurz = all(l.get('mvb') for l in transit) and after_boarding <= 3 and (duration_min or 0) <= 30
    t = MD_TARIFF['kurz' if kurz else 'einzel']
    return dict(t, currency='EUR', tariff='Preisstufe Magdeburg (010)', source='tarif', partial=False,
                tooLong=(duration_min or 0) > t['valid'])


_PERIOD_RX = re.compile(r'monat|woche|abo|jahres|7-tage|tages|tageskarte|24|48|72|semester|schüler|azubi|zeitkarte|\d+er[- ]?karte|mehrfahrten|fahrrad|zuschlag|gruppe|hund|1\. ?klasse|bahncard', re.I)
_CHILD_RX = re.compile(r'kind|ermäßig|6\s*-\s*14', re.I)


def _clean_fare_text(t):
    parts = [re.sub(r'\s+', ' ', p).strip() for p in str(t or '').split('|')]
    return ' · '.join(p for p in parts if p)[:120]


def _fare_cents(o):
    """Price of a HAFAS fare/ticket in cents – the field moved around between HAFAS versions."""
    if not isinstance(o, dict):
        return None
    for key in ('prc', 'price', 'prcS', 'totalPrice'):
        v = o.get(key)
        if isinstance(v, dict):
            v = v.get('amount', v.get('AMT'))
        if isinstance(v, (int, float)) and v > 0:
            return v
        if isinstance(v, str):
            m = re.search(r'(\d+)[,.](\d{2})', v)
            if m:
                return int(m.group(1)) * 100 + int(m.group(2))
    return None


def _hafas_fares(tariff):
    """Fare info from a HAFAS TripSearch (trfRes + ovwTrfRefL) -> app price object, or None."""
    if not tariff:
        return None
    trf, ovw = tariff.get('trfRes') or {}, tariff.get('ovw') or []
    if trf.get('statusCode') not in (None, 'OK'):
        return None
    fares, by_ref = [], {}
    for si, fs in enumerate(trf.get('fareSetL') or []):
        for fi, f in enumerate(fs.get('fareL') or []):
            tickets = f.get('ticketL') or [None]
            for ti, t in enumerate(tickets):
                src = t or f
                prc = _fare_cents(src) or (_fare_cents(f) if t else None)
                if not prc:
                    continue
                name = (src.get('name') or f.get('name') or '').strip()
                if t and f.get('name') and f.get('name') not in name:
                    name = f"{f.get('name')} – {name}" if name else f.get('name')
                item = {'name': name or 'Fahrkarte', 'amount': round(prc / 100, 2),
                        'desc': _clean_fare_text(src.get('desc') or f.get('desc')), 'set': _clean_fare_text(fs.get('desc'))}
                fares.append(item)
                by_ref[(si, fi, ti if t else None)] = item
                by_ref.setdefault((si, fi, None), item)
    total = trf.get('totalPrice') or {}
    if not fares:
        # INSA: the fare list has no single prices, only the "from" price of the whole trip
        cents = _fare_cents({'price': total})
        if not cents:
            return None
        names = [f.get('name') for fs in (trf.get('fareSetL') or []) for f in (fs.get('fareL') or []) if f.get('name')]
        ref = (ovw or [{}])[0]
        try:
            first = (trf['fareSetL'][ref.get('fareSetX', 0)]['fareL'][ref.get('fareX', 0)] or {}).get('name')
        except (KeyError, IndexError, TypeError):
            first = names[0] if names else None
        return {'amount': round(cents / 100, 2), 'currency': 'EUR', 'ticket': first or 'Fahrkarte', 'tariff': 'Tarifauskunft INSA',
                'desc': '', 'child': None, 'app': None, 'source': 'insa', 'partial': len(names) > 1, 'fromPrice': True,
                'options': [{'name': n, 'amount': None, 'desc': ''} for n in names if n != first][:10]}
    single = [f for f in fares if not _PERIOD_RX.search(f['name'] + ' ' + f['desc']) and not _CHILD_RX.search(f['name'] + ' ' + f['desc'])]
    main = None
    for r in ovw:
        main = by_ref.get((r.get('fareSetX', 0), r.get('fareX', 0), r.get('ticketX'))) or by_ref.get((r.get('fareSetX', 0), r.get('fareX', 0), None))
        if main:
            break
    if not main or main not in single:
        main = min(single, key=lambda f: f['amount']) if single else main
    if not main:
        return None
    child = next((f for f in fares if _CHILD_RX.search(f['name'] + ' ' + f['desc'])
                  and not _PERIOD_RX.search(f['name']) and f['set'] == main['set']), None)
    options, seen = [], set()
    for f in sorted(fares, key=lambda f: (f is not main, f not in single, f['amount'])):
        key = (f['name'], f['amount'])
        if key in seen:
            continue
        seen.add(key)
        options.append({'name': f['name'], 'amount': f['amount'], 'desc': f['desc']})
    return {'amount': main['amount'], 'currency': 'EUR', 'ticket': main['name'], 'tariff': main['set'] or 'Tarifauskunft INSA',
            'desc': main['desc'], 'child': child['amount'] if child else None, 'app': None, 'source': 'insa',
            'partial': (total.get('prefix') or '').lower() == 'ab' and len(single) > 1, 'options': options[:10]}


_FULL_FARE_RX = re.compile(r'^\s*(ICE|ICD|IC|EC|ECE|RJX?|TGV|THA|ES|FR|NJ|EN|FLX|WB)\s*\d*\b', re.I)


def _needs_full_fare(leg):
    """Not covered by the Deutschlandticket: long-distance trains (also FlixTrain, Nightjet, WESTbahn …)."""
    if leg.get('type') == 'express':
        return True
    return any(_FULL_FARE_RX.match(str(leg.get(k) or '')) for k in ('label', 'line')) and leg.get('type') not in ('tram', 'sbahn', 'ubahn')


# ---------------------------------------------------------------------------
# Via ("über"): up to two stops the journey has to pass – asked from every source natively,
# then checked again on every single connection, so nothing comes back that skips a via.
# ---------------------------------------------------------------------------
VIA_MAX = 2
VIA_STAYS = (0, 5, 10, 15, 20, 30, 45, 60, 90, 120)


def _db_eva(h):
    h = h or {}
    if h.get('extId'):
        return str(h['extId'])
    m = re.search(r'@L=(\d+)@', h.get('id') or '')
    return m.group(1) if m else ''


def _parse_vias(args):
    ids, names, stays = args.getlist('via'), args.getlist('viaName'), args.getlist('viaStay')
    out = []
    for i in range(min(VIA_MAX, max(len(ids), len(names)))):
        vid = (ids[i] if i < len(ids) else '').strip()
        name = (names[i] if i < len(names) else '').strip()
        if not (vid or name):
            continue
        try:
            stay = int(stays[i]) if i < len(stays) else 0
        except ValueError:
            stay = 0
        stay = max(0, min(240, stay))
        out.append({'id': vid, 'name': name or vid, 'stay': stay})
    return out


def _via_keys(name):
    """Comparable spellings of a stop name: 'Magdeburg, Hauptbahnhof/Willy-Brandt-Platz' ~ 'Magdeburg Hbf'."""
    raw = (name or '').lower()
    variants = [raw]
    if ',' in raw:
        variants.append(raw.split(',', 1)[1])
    keys = set()
    for v in variants:
        v = re.sub(r'\([^)]*\)', '', v)
        v = v.replace('hauptbahnhof', 'hbf').replace('straße', 'str').replace('strasse', 'str').replace('bahnhof', 'bf')
        v = re.sub(r'[^a-z0-9äöüß]', '', v)
        if v:
            keys.add(v)
            if v.startswith('magdeburg') and len(v) > 9:
                keys.add(v[9:])
    return keys


def _via_name_match(a_keys, b_keys):
    for a in a_keys:
        for b in b_keys:
            if a == b:
                return True
            short, long_ = (a, b) if len(a) <= len(b) else (b, a)
            if len(short) >= 3 and long_.startswith(short) and not long_[len(short)].isdigit():
                return True
            if len(short) >= 7 and short in long_:
                return True
    return False


def _via_id_match(via_ids, sid):
    sid = str(sid or '')
    if not sid:
        return False
    for v in via_ids:
        v = str(v or '')
        if v and (sid == v or sid.startswith(v + ':') or v.startswith(sid + ':')):
            return True
    return False


def _conn_places(c):
    """Every place of a connection in travel order: (point dict | stop dict, name, id, kind, leg index)."""
    out = []
    for li, lg in enumerate(c.get('legs') or []):
        if lg.get('kind') not in ('transit', 'walk'):
            continue
        out.append((lg['from'], lg.get('fromFull') or lg['from'].get('name'), lg.get('fromId'), 'dep', li))
        for st in (lg.get('stops') or []) if lg['kind'] == 'transit' else []:
            out.append((st, st.get('full') or st.get('name'), st.get('sid'), 'pass', li))
        out.append((lg['to'], lg.get('toFull') or lg['to'].get('name'), lg.get('toId'), 'arr', li))
    return out


def _apply_vias(conns, vias):
    """Keep only connections passing all vias in order (with the wanted stay) and mark the via places."""
    if not vias:
        return conns
    keys = [_via_keys(v['name']) for v in vias]
    ok = []
    for c in conns:
        places = _conn_places(c)
        pos, found = 0, []
        for vi, v in enumerate(vias):
            hit = None
            for k in range(pos, len(places)):
                obj, name, sid, kind, li = places[k]
                if not (_via_id_match(v.get('ids') or [], sid) or _via_name_match(keys[vi], _via_keys(name))):
                    continue
                # arrival there + departure onwards (next 'dep' place right after, same stop or a short walk)
                arr_pt = obj if kind in ('arr', 'pass') else None
                dep_pt, dep_k = (obj, k) if kind in ('dep', 'pass') else (None, k)
                if kind == 'arr':
                    for k2 in range(k + 1, min(k + 4, len(places))):
                        if places[k2][3] == 'dep':
                            dep_pt, dep_k = places[k2][0], k2
                            break
                if kind == 'dep' and k > 0 and places[k - 1][3] == 'arr':
                    arr_pt = places[k - 1][0]
                a_iso = arr_pt and (arr_pt.get('iso') or arr_pt.get('plannedIso'))
                d_iso = dep_pt and (dep_pt.get('iso') or dep_pt.get('plannedIso'))
                stay = None
                if kind != 'pass' and a_iso and d_iso:
                    a_dt, d_dt = _parse_iso(a_iso), _parse_iso(d_iso)
                    stay = dbweb.minutes_between(a_dt, d_dt) if a_dt and d_dt else None
                elif kind == 'pass':
                    stay = 0
                if v['stay'] and (stay is None or stay < v['stay'] - 1):
                    continue                         # passes, but not with the wanted time there
                hit = {'k': max(k, dep_k), 'obj': obj, 'name': _short_stop(name), 'kind': kind, 'stay': stay,
                       'arr': (arr_pt or {}).get('rt') or (arr_pt or {}).get('planned') if arr_pt else None,
                       'dep': (dep_pt or {}).get('rt') or (dep_pt or {}).get('planned') if dep_pt else None,
                       'leg': li}
                break
            if not hit:
                break
            found.append(hit)
            pos = hit['k'] + 1
        if len(found) != len(vias):
            continue
        for n, h in enumerate(found, 1):
            h['obj']['via'] = n
        c['via'] = [{'n': n, 'name': vias[n - 1]['name'], 'at': h['name'], 'through': h['kind'] == 'pass', 'stayMin': h['stay'],
                     'arr': h['arr'], 'dep': h['dep'], 'leg': h['leg']} for n, h in enumerate(found, 1)]
        ok.append(c)
    return ok
