import datetime
import json
import math
import os
import unittest
from unittest import mock

import normalways as nw

D = datetime.date


def dense(pl):
    out = []
    for a, b in zip(pl, pl[1:]):
        n = max(1, int(math.dist(a, b) / 0.0003))
        out += [[a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n] for i in range(n)]
    return out + [pl[-1]]


NORMAL = dense([[52.095, 11.6208], [52.109, 11.6200], [52.117, 11.6197], [52.1195, 11.6235], [52.1213, 11.6275], [52.131, 11.629]])
BUCKAU = dense([[52.095, 11.6208], [52.109, 11.6200], [52.1085, 11.627], [52.111, 11.633], [52.117, 11.628], [52.1213, 11.6275], [52.131, 11.629]])
STREET = [[52.1177, 11.6205], [52.1195, 11.6235], [52.1207, 11.626]]


class WaysTest(unittest.TestCase):
    def test_dates(self):
        t = D(2026, 12, 30)
        for text in ('Ab Montag, 11. Januar, ist gesperrt', 'Sperrung vom 11.01. bis 05.02.', 'ab dem 11.01.2027', 'Ab Montag, dem 11. Januar 2027'):
            self.assertEqual(nw.start_date({'title': text}, t), D(2027, 1, 11), text)
        self.assertIsNone(nw.start_date({'title': 'Unfall', 'desc': 'ab 11 Uhr, bis 05.02.'}, t))

    def test_real_message(self):
        import backend as b
        t = D(2026, 12, 30)
        m = {'title': 'Linien 3, 9, 10, N3, N4, N5 und SEV 40: Umleitung wegen Bauarbeiten', 'lines': [],
             'desc': 'Vom 11.01. bis 07.02.2027 ist die Hallische Straße wegen des Neubaus der DB-Brücke gesperrt.\n'
                     'Linie 9: über Schönebecker Straße und Warschauer Straße.'}
        self.assertEqual((nw.start_date(m, t), nw.end_date(m, t)), (D(2027, 1, 11), D(2027, 2, 7)))
        self.assertEqual([s for s, r in b._streets_in(m) if r == 'closed'], ['Hallische Straße'])
        self.assertEqual(b._disr_line_keys(m, {'tram:3', 'tram:9', 'tram:10'})[:3], ['tram:3', 'tram:9', 'tram:10'])
        self.assertEqual(nw.end_date({'desc': 'Die Änderung gilt bis voraussichtlich 12. März 2027.'}, t), D(2027, 3, 12))
        self.assertIsNone(nw.start_date({'desc': 'Umleitung wegen Bauarbeiten. Ab 5. Januar fährt die Linie wieder normal.'}, t))

    def test_line_not_seen_since_restart(self):
        import backend as b
        old = b._line_shapes['lines'], b._line_shapes['loaded'], b._nways['state']
        self.addCleanup(lambda: (b._line_shapes.update(lines=old[0], loaded=old[1]), b._nways.update(state=old[2])))
        b._line_shapes.update(loaded=True, lines={'tram:9': {'short': '9', 'stops': {}, 'shapes': {'A': {'ts': 5, 'pts': [[1, 1], [2, 2]]}}}})
        b._nways['state'] = {'days': {'2026-12-30': {k: {'pts': [[[7, 7], [8, 8]]], 'st': [['Südring', 7, 7]]} for k in ('tram:3', 'tram:9')}}}
        got = b._known_lines()
        self.assertEqual(got['tram:3']['shapes']['0']['pts'], [[7, 7], [8, 8]])
        self.assertEqual((got['tram:3']['short'], got['tram:3']['stops']), ('3', {'Südring': [7, 7]}))
        self.assertEqual(got['tram:9']['shapes']['A']['pts'], [[1, 1], [2, 2]])
        self.assertNotIn('tram:3', b._line_shapes['lines'])

    def test_base_is_from_before_the_start(self):
        st = {}
        way = lambda x: {'tram:9': [{'pts': [[x, 1], [x, 2]], 'st': [['A', x, 1, 0]]}]}
        msg = [{'id': 'm', 'title': 'Sperrung ab 11.01.'}]
        nw.record(st, way(1), D(2027, 1, 9)); nw.follow(st, msg, D(2027, 1, 9))
        self.assertEqual(nw.base(st, 'm'), {})
        nw.record(st, way(2), D(2027, 1, 11)); nw.follow(st, msg, D(2027, 1, 11))
        self.assertEqual(nw.base(st, 'm')['tram:9']['pts'][0][0][0], 1)
        for d in range(12, 25):                       # weeks later still the same comparison
            nw.record(st, way(2), D(2027, 1, d)); nw.follow(st, msg, D(2027, 1, d))
        self.assertEqual(nw.base(st, 'm')['tram:9']['pts'][0][0][0], 1)
        nw.follow(st, [{'id': 'n', 'title': 'Sperrung ab 11.01. verlängert'}], D(2027, 1, 25), lambda a, b: True)
        self.assertEqual(nw.base(st, 'n')['tram:9']['pts'][0][0][0], 1)

    def test_hallische_strasse_from_announcement_to_diversion(self):
        import backend as b
        import discord_feed as df
        old = b._line_shapes['lines'], b._line_shapes['loaded'], b._nways['state']
        self.addCleanup(lambda: (b._line_shapes.update(lines=old[0], loaded=old[1]), b._nways.update(state=old[2])))
        b._nways['state'] = {}
        msg = {'id': 'h', 'title': 'Hallische Straße ab 11. Januar gesperrt', 'lines': [], 'critical': True,
               'desc': 'Wegen Bauarbeiten an der Eisenbahnbrücke ist die Unterführung in der Hallischen Straße voll gesperrt. Die Linien 3, 9 und 10 fahren anders.'}
        asked = []

        def geo(street):
            asked.append(street)
            return [STREET]

        def day(when, pts, st):
            ts = b.local_tz.localize(when).timestamp()
            b._line_shapes.update(loaded=True, lines={'tram:9': {'short': '9', 'type': 'tram', 'color': '#006651', 'stops': {},
                                  'shapes': {'Reform': {'ts': ts, 'pts': pts, 'st': st}}}})

            class Now(datetime.datetime):
                @classmethod
                def now(cls, tz=None):
                    return b.local_tz.localize(when)
            with mock.patch.object(b.datetime, 'datetime', Now), mock.patch.object(b, '_kv_set'), \
                    mock.patch.object(b._disruption_geometry, '__defaults__', (geo, ())), \
                    mock.patch.object(b, '_snap_network', return_value={'lines': [{'ref': '9', 'segs': [BUCKAU]}]}):   # OSM is out of date
                b._learn_normal_ways([msg])
                return b._build_disruption_map([msg])['items'][0]
        jord = ['Leipziger Str./Halberstädter Str.', 52.1195, 11.6235, 0]
        amo = ['AMO/Steubenallee', 52.1148, 11.6297, 0]
        before = day(datetime.datetime(2027, 1, 8, 12), NORMAL, [jord])
        self.assertEqual((before['starts'], before['detour']), ('2027-01-11', {}))
        self.assertEqual(before['lines'][:1], ['tram:3'])
        self.assertIn('Angekündigt', df.message({'kind': 'new', 'item': before})['content'])
        now = day(datetime.datetime(2027, 1, 11, 12), BUCKAU, [amo])
        self.assertEqual(set(asked), {'Hallische Straße'})
        self.assertIsNone(now['starts'])
        self.assertIn('tram:9', now['detour'])
        self.assertEqual([x[0] for x in now['served']['tram:9']], ['AMO/Steubenallee'])
        self.assertEqual([x[0] for x in now['skipped']['tram:9']], ['Leipziger Str./Halberstädter Str.'])
        with mock.patch.object(b, '_Tiles', return_value=None):
            png = b._disruption_png(now)
        self.assertEqual(png[:4], b'\x89PNG')
        if os.environ.get('SHOT'):
            open(os.environ['SHOT'], 'wb').write(png)


if __name__ == '__main__':
    unittest.main()
