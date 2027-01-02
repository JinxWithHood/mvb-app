"""Echte Meldungen (Statistik der App, Nov./Dez. 2026) auf dem echten Gleisnetz: Ort, Weg, Endstation, Richtung."""
import gzip
import json
import os
import time
import unittest
from unittest import mock

import backend as b
import routesnap as rs

HERE = os.path.join(os.path.dirname(__file__), 'fixtures')

# id: (Richtung, {Linie: {Enden des Wegs}}, {Linie, deren Ende entfällt: ein Halt dort}, Ort oder None)
WANT = {
    'zincke': ('', {}, {'2': 'Westerhüsen (Betriebshof)'}, None),
    'hannov': ('', {'6': {'ZOB/Adelheidring', 'Westring'}}, {'6': 'Diesdorf'}, 'zwischen Westring und Diesdorf'),
    'strecke6': ('', {'6': {'ZOB/Adelheidring', 'Westring'}}, {'6': 'Diesdorf'}, 'zwischen Westring und Diesdorf'),
    'milch': ('', {'1': {'Klosterwuhne', 'Neustädter See'}}, {'1': 'Kannenstieg'}, 'zwischen Milchweg und Klosterwuhne'),
    'picasso': ('', {'1': {'Klosterwuhne', 'Neustädter See'}}, {'1': 'Kannenstieg'}, 'Pablo-Picasso-Str.'),
    'wilh': ('stadtauswärts', {'4': {'ZOB/Adelheidring', 'Albert-Vater-Str.'}}, {}, 'Wilhelmstädter Platz'),
    'olvpl': ('Richtung Stadt', {'4': {'ZOB/Adelheidring', 'Albert-Vater-Str.'}}, {}, 'Olvenstedter Platz'),
    'ambros': ('', {'1': {'Allee-Center', 'Südring'}, '10': {'Allee-Center', 'Südring'}}, {'1': 'Ambrosiusplatz', '10': 'Ambrosiusplatz'}, 'Ambrosiusplatz'),
    'sudbg': ('', {'1': {'Allee-Center', 'Südring'}, '10': {'Allee-Center', 'Südring'}}, {'1': 'Ambrosiusplatz', '10': 'Ambrosiusplatz'}, 'Sudenburg'),
    'altneu': ('', {'2': {'Opernhaus', 'Agnetenstr.'}}, {}, None),
    'aokst': ('Richtung Stadt', {k: {'S-Bahnhof Neustadt (Tram)', 'Opernhaus'} for k in ('1', '9', '10')}, {}, 'AOK'),
    'bebel': ('', {}, {'10': 'Rothensee'}, None),
    'bw': ('Richtung Alter Markt', {k: {'Hasselbachplatz (Tram/Bus)', 'Allee-Center'} for k in ('2', '5', '10')}, {}, 'zwischen Hasselbachplatz und Alter Markt'),
    'bwsued': ('', {k: {'Hasselbachplatz (Tram/Bus)', 'Allee-Center'} for k in ('2', '5', '10')}, {}, 'Breiter Weg Süd'),
    'uniplatz': ('', {k: {'S-Bahnhof Neustadt (Tram)', 'Opernhaus'} for k in ('1', '9', '10')}, {}, 'Universität'),
    'suedost': ('', {}, {}, 'zwischen S-Bahnhof Südost und Westerhüsen'),
    'kroaten': ('', {}, {}, 'Südring – Sudenburg, Kroatenweg'),
    'mittag': ('', {}, {}, 'Mittagstr.'),
    'wasserw': ('', {}, {}, 'Buckau (Wasserwerk)'),
}


class RealMessages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with gzip.open(os.path.join(HERE, 'netz.json.gz'), 'rt') as f:
            t = json.load(f)
        cls.net = dict(t['net'], generated='fixture')
        cls.lines = {l['key']: {'key': l['key'], 'short': l['short'], 'type': 'tram', 'color': l['color'], 'stops': {s[0]: s[1:3] for s in l['stops']},
                                'shapes': {str(i): {'ts': time.time(), 'pts': p, 'st': []} for i, p in enumerate(l['shapes'])}} for l in t['trams']}
        cls.stops = {}
        for l in t['trams']:
            for s in l['stops']:
                cls.stops.setdefault(s[0], s[1:3])
        with open(os.path.join(HERE, 'meldungen.json')) as f:
            cls.messages = {m['id']: m for m in json.load(f)}

    def build(self, mid):
        own = lambda i, net=None: ({k[5:]: [s['pts'] for s in e['shapes'].values()] for k, e in b._known_lines().items()}, set(self.lines))
        g = b._disruption_geometry
        g_ = lambda *a, **k: g(*a, **dict(k, geocode=self.street))
        with mock.patch.dict(b._line_shapes, {'lines': self.lines, 'loaded': True}), mock.patch.object(b, '_snap_network', return_value=self.net), \
                mock.patch.object(b, '_normal_lines', own), mock.patch.object(b, '_street_geometry', self.street), \
                mock.patch.object(b, '_disruption_geometry', g_), mock.patch.dict(b._nways, {'state': {}}):
            return b._build_disruption_map([dict(self.messages[mid], time='x', lines=[], critical=False)], keep=False)['items'][0]

    def street(self, name):
        way = {'Agnetenstraße': ('AOK', 'Agnetenstr.', 'Am Nordpark'), 'Listemannstraße': ('Opernhaus', 'Listemannstr.', 'Universitätsbibliothek'),
               'Große Diesdorfer Straße': ('Westring', 'Eisnerstr.', 'Westfriedhof'), 'August-Bebel-Damm': ('Betriebshof Nord/AMROC', 'Rothensee')}.get(name)
        out = []
        for x, y in zip(way or (), (way or ())[1:]):
            out += [list(p) for p in rs.tram_graph(self.net).path(self.stops[x], self.stops[y]) or []]
        return [out] if out else []

    def test_all(self):
        near = lambda p: min(self.stops, key=lambda n: rs.dist(self.stops[n], p))
        for mid, (way, planned, lost, place) in WANT.items():
            with self.subTest(mid):
                it = self.build(mid)
                self.assertEqual(it['oneway'], way)
                for n, ends in planned.items():
                    runs = it['planned'].get('tram:' + n) or []
                    self.assertEqual(len(runs), 1, (n, runs))
                    self.assertEqual({near(runs[0][0]), near(runs[0][-1])}, ends)
                for n, stop in lost.items():
                    self.assertIn('tram:' + n, it['cut'])
                    self.assertIn(stop, [x[0] for x in it['skipped']['tram:' + n]])
                if not lost:
                    self.assertEqual(it['cut'], {})
                if place:
                    self.assertEqual(it['pins'][0]['label'], place)

    def test_arrow_points_the_way_the_tram_runs(self):
        it = self.build('bw')
        run = it['planned']['tram:2'][0]
        self.assertLess(rs.dist(run[0], self.stops['Hasselbachplatz (Tram/Bus)']), 250)          # towards Alter Markt

    def test_line_cut_in_two(self):
        self.messages['teil'] = {'id': 'teil', 'title': 'Linie 1: Unfall Kastanienstr.', 'desc': 'Linie 1\nNord: Kannenstieg - Neustädter See\nSüd: Sudenburg - Alte Neustadt'}
        it = self.build('teil')
        self.assertEqual([x[0] for x in it['split']['tram:1']], ['Nord', 'Süd'])
        self.assertEqual(it['ends']['tram:1'], ['Neustädter See', 'Alte Neustadt, Lostauer Str.'])
        gone = [x[0] for x in it['skipped']['tram:1']]
        self.assertIn('Kastanienstr.', gone)
        self.assertNotIn('Kannenstieg', gone)            # the northern half still runs there
        self.assertNotIn('Alter Markt', gone)

    def test_chains_and_loops(self):
        self.messages['kette'] = {'id': 'kette', 'title': 'Linien 1, 9 und 10: Störung an der Kastanienstr.', 'desc':
                                  'Wir fahren so:\nLinie 1\nNord: Kannenstieg -> Bebertaler Str.-> Pettenkoferstr.\nSüd: Sudenburg -> Listemannstr. -> Agenetenstr. -> AOK -> Sudenburg\n\n'
                                  'Linie 9\nNord: Neustädter See -> Bebertaler Str. -> Rothensee\nSüd: Reform -> S-Bahnhof Neustadt -> Agenetenstr. -> Listemannstr. -> Reform\n\n'
                                  'Linie 10\nNord: Barleber See -> Neustädter See\nSüd: Sudenburg -> Listemannstr. -> Agenetenstr. -> Alte Neustadt'}
        it = self.build('kette')
        self.assertEqual(it['ends'], {'tram:1': ['Neue Neustadt, Pettenkoferstr.'], 'tram:9': ['Rothensee'], 'tram:10': ['Neustädter See', 'Alte Neustadt, Lostauer Str.']})
        self.assertEqual(it['split']['tram:1'][1][3], ['Sudenburg', 'Listemannstr.', 'Agnetenstr.', 'AOK', 'Sudenburg'])       # the slip is put right
        self.assertEqual([len(it['planned'][k]) for k in ('tram:1', 'tram:9', 'tram:10')], [2, 2, 2])
        self.assertIn('Kastanienstr.', [x[0] for x in it['skipped']['tram:9']])
        self.assertNotIn('AOK', [x[0] for x in it['skipped']['tram:1']])
        self.assertEqual(it['pins'][0]['label'], 'Kastanienstr.')
        self.assertEqual(it['closed'], {})

    def test_new_end_on_a_foreign_way(self):
        self.messages['weg'] = {'id': 'weg', 'title': 'Störung in Westerhüsen', 'desc': 'SEV wird geprüft\nLinie 2 fährt ab Benediktiner Str./Gesellschaftshaus über S-Bahnhof Buckau nach Leipziger Chaussee'}
        it = self.build('weg')
        self.assertEqual(it['ends'], {'tram:2': ['Leipziger Chaussee (Quittenweg)']})
        self.assertIn('Raiffeisenstr.', [x[0] for x in it['served']['tram:2']])
        gone = [x[0] for x in it['skipped']['tram:2']]
        self.assertIn('Westerhüsen (Betriebshof)', gone)
        self.assertNotIn('Hasselbachplatz (Tram/Bus)', gone)
        self.assertEqual(it['pins'][0]['label'], 'Westerhüsen')

    def test_loops_through_the_city(self):
        self.messages['nico'] = {'id': 'nico', 'title': 'Linien 1, 8, 9 und 10: Unfall Nicolaiplatz', 'desc':
                                 'Wir fahren gefolgt:\n\nLinie 1:\nNord: Kannenstieg -> Zoo/Pettenkoferstr.\nSüd: Sudenburg -> AOK -> S-Bahnhof Neustadt -> Agenetenstr. -> Sudenburg\n\n'
                                 'Linie 8:\nWesterhüsen -> Hauptbahnhof/Willy-Brandt-Platz -> Verkehrsbetriebe -> Westerhüsen\n\n'
                                 'Linie 9:\nNord: Neustädter See -> Rothensee\nSüd: Reform -> Listemannstr. -> S-Bahnhof Neustadt -> AOK -> Reform\n\n'
                                 'Linie 10:\nNord: Barleber See -> Neustädter See\nSüd: Sudenburg -> Leiterstr. -> City Carre -> Hauptbahnhof/Kölner Platz -> Große Diesdorfer Str. -> Sudenburg'}
        it = self.build('nico')
        self.assertEqual(it['lines'], ['tram:1', 'tram:8', 'tram:9', 'tram:10'])      # the 8 is a tram, also on a day without it
        served = {k: [x[0] for x in v] for k, v in it['served'].items()}
        for k in ('tram:1', 'tram:9'):                 # round by Listemannstr. and Agnetenstr., no turning on the spot
            self.assertTrue({'Listemannstr.', 'Am Nordpark', 'Agnetenstr.'} <= set(served[k]), k)
        self.assertIn('Leiterstr.', served['tram:8'])
        self.assertTrue({'City Carré', 'Arndtstr.', 'Westring', 'Liebknechtstr.'} <= set(served['tram:10']))
        self.assertEqual([len(it['split'][k]) for k in ('tram:1', 'tram:8', 'tram:9', 'tram:10')], [2, 1, 2, 2])
        self.assertNotIn('Diesdorf', [n['name'] for n in it['stops']])

    def test_turning_at_the_end_of_another_line(self):
        self.messages['planck'] = {'id': 'planck', 'title': 'Linie 2 und 5: Störung an der Planckstr.', 'desc':
                                   'Wir fahren gefolgt:\nLinie 2: Ab Hasselbachplatz über Landgericht, Am Fuchsberg, Raifeisenstr., Leipziger Chaussee, S-Bahnhof Buckau nach Westerhüsen\n'
                                   'Linie 5: Ab Hasselbachplatz über Landgericht, Am Fuchsberg, Wiener Str. nach Klinikum Olvenstedt'}
        it = self.build('planck')
        served = [x[0] for x in it['served']['tram:2']]
        for x in ('Landgericht', 'Am Fuchsberg', 'Raiffeisenstr.', 'Leipziger Chaussee (Quittenweg)', 'Dodendorfer Str.'):
            self.assertIn(x, served)
        self.assertNotIn('Leipziger Chaussee', served)
        self.assertEqual(it['ends'], {})               # it goes on to Westerhüsen
        self.assertIn('Planckstr.', [x[0] for x in it['skipped']['tram:2']])

    def test_new_end_without_a_place_of_the_trouble(self):
        self.messages['fest'] = {'id': 'fest', 'title': 'Linien 5 und 6: Umleitung wegen Veranstaltung', 'desc':
                                 'Linie 5 fährt ab Listemannstr. nach Alte Neustadt\nLinie 6 fährt ab Heumarkt nach Cracau'}
        it = self.build('fest')
        self.assertEqual(it['ends'], {'tram:5': ['Alte Neustadt, Lostauer Str.'], 'tram:6': ['Cracau, Pechauer Platz']})
        self.assertIn('Askanischer Platz', [x[0] for x in it['skipped']['tram:5']])
        self.assertIn('Hochschule Magdeburg-Stendal', [x[0] for x in it['skipped']['tram:6']])
        self.assertEqual(it['pins'], [])               # where the trouble is, the message does not say

    def test_round_trips_back_home(self):
        self.messages['eis'] = {'id': 'eis', 'title': 'Linien 1 und 10: Umleitung wegen Unfalls', 'desc':
                                'Linien 1 und 10: Unfall am Eiskellerplatz – Sperrung Südring ↔ Sudenburg. Wir leiten um:\n'
                                'Linie 1: – vom Kannenstieg über Südring, Jordanstraße und Verkehrsbetriebe zurück zum Kannenstieg\n'
                                'Linie 10: – vom Barleber See/Rothensee über Südring, Westringbrücke und Arndtstraße zurück zum Barleber See/Rothensee\n'
                                'Linien 57 und 58 werden zum Südring verlängert.'}
        it = self.build('eis')
        self.assertEqual(list(it['closed']), ['Südring – Sudenburg'])          # the stop Südring itself is open
        self.assertEqual(it['pins'][0]['label'], 'Eiskellerplatz')
        names = lambda w, k: [x[0] for x in it[w][k]]
        for k in ('tram:1', 'tram:10'):
            self.assertIn('Ambrosiusplatz', names('skipped', k))
            self.assertLess(len(it['skipped'][k]), 7, names('skipped', k))      # only Südring – Sudenburg is left out
            self.assertEqual(it['ends'].get(k), [])
        self.assertTrue({'Jordanstr.', 'Landgericht', 'Hasselbachplatz', 'Verkehrsbetriebe'} <= set(names('served', 'tram:1')))
        self.assertTrue({'Westringbrücke', 'Westring', 'Arndtstr.'} <= set(names('served', 'tram:10')))

    def test_unclear_way_is_not_drawn(self):
        self.assertNotIn('tram:10', self.build('eiskel')['planned'])
