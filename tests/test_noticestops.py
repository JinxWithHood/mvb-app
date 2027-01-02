import unittest

import noticestops as ns

DESC = """Linien 3, 9, 10, N3, N4, N5 und SEV 40:Vom 11.01. bis 07.02.2027 finden in der Hallischen Straße Arbeiten zum Neubau der DB-Brücke statt. Es gilt folgende Linienführung:
Linie 3:Verkehrt über Europaring, Südring und Halberstädter Straße zur Leipziger Chaussee.
Nicht bediente Haltestellen:Friesenstraße, Haeckelstraße / Museum und Hasselbachplatz.
Zusätzlich bediente Haltestellen:Westringbrücke, Jordanstraße sowie Halberstädter Straße / Leipziger Straße (in Fahrtrichtung Olvenstedt auf der Halberstädter Straße).
Linie 9:Verkehrt über Schönebecker Straße und Warschauer Straße.
Nicht bediente Haltestellen:Leipziger Straße und Am Fuchsberg.
Schienenersatzverkehr (SEV 40):Verkehrt zwischen Sudenburg und Hauptbahnhof / Willy-Brandt-Platz."""
MSG = {'id': 'h', 'title': 'Linien 3, 9, 10, N3, N4, N5 und SEV 40: Umleitung wegen Bauarbeiten', 'desc': DESC, 'time': '30.12.2026, 15:35 Uhr', 'lines': []}


class NoticeStops(unittest.TestCase):
    def test_lists_per_line(self):
        import backend as b
        got = ns.parse(MSG, b._line_nums)
        self.assertEqual(got['3']['skipped'], ['Friesenstraße', 'Haeckelstraße/Museum', 'Hasselbachplatz'])
        self.assertEqual(got['3']['served'], ['Westringbrücke', 'Jordanstraße', 'Halberstädter Straße/Leipziger Straße'])
        self.assertEqual(got['9'], {'served': [], 'skipped': ['Leipziger Straße', 'Am Fuchsberg']})
        self.assertNotIn('40', got)
        ten = ns.parse({'title': 'Linie 10', 'desc': 'Zusätzlich bediente Haltestellen:AMO / Steubenallee, Planckstraße sowie zeitweise City Carré und Hauptbahnhof.'}, b._line_nums)['10']
        self.assertEqual(ten['served'], ['AMO/Steubenallee', 'Planckstraße', 'City Carré', 'Hauptbahnhof'])
        self.assertEqual(ten['sometimes'], ['City Carré', 'Hauptbahnhof'])
        stops = {'Haeckelstr./Museum': (1, 2), 'Hasselbachplatz (Tram/Bus)': (3, 4), 'Leipziger Str./Halberstädter Str.': (5, 6)}
        self.assertEqual(ns.locate(['Haeckelstraße / Museum', 'Hasselbachplatz', 'Halberstädter Straße/Leipziger Straße', 'Leipziger Straße', 'Neu'], stops),
                         [['Haeckelstr./Museum', 1, 2], ['Hasselbachplatz (Tram/Bus)', 3, 4], ['Leipziger Str./Halberstädter Str.', 5, 6], ['Neu', None, None]])

    def test_way_round_from_the_text(self):
        import backend as b
        for text in ('Die Bahnen werden über die Listemannstr. und Agnetenstr. umgeleitet und fahren danach weiter planmäßig.',
                     'Linien 1, 9 und 10 werden über die Listemannstr. und Agnetenstr. umgeleitet und danach weiter planmäßig.',
                     'Die Umleitung erfolgt über Listemannstr. und Agnetenstr. Bitte plant mehr Zeit ein.',
                     'Umleitung über Listemannstr. und Agnetenstr.'):
            got = ns.via({'title': 'Linien 1, 9 und 10: Unfall', 'desc': text}, b._line_nums)
            self.assertEqual({k: [ns.norm(x) for x in v] for k, v in got.items()}, {n: ['listemannstr', 'agnetenstr'] for n in ('1', '9', '10')}, text)
        self.assertEqual(ns.via({'title': 'Linie 2: Unfall', 'desc': 'Die Bahnen verkehren nur bis Buckau.'}, b._line_nums), {})

    def test_new_end_of_the_line(self):
        import backend as b
        f = lambda t, d: ns.new_end({'title': t, 'desc': d}, b._line_nums)
        self.assertEqual(f('Linie 4: Falschparker in Cracau', 'Linie 4: Falschparker in Cracau. Wir fahren zum Messegelände.'), {'4': ['Messegelände']})
        self.assertEqual(f('Linie 2: Unfall', 'Die Bahnen verkehren nur bis Buckau (Wasserwerk). SEV wird geprüft.'), {'2': ['Buckau (Wasserwerk)']})
        self.assertEqual(f('Linie 2: Unfall', 'Wir fahren wieder in normaler Linienführung.'), {})
        self.assertEqual(ns.new_end(MSG, b._line_nums), {})
        stops = {'Cracau, Pechauer Platz': (52.1, 11.6), 'Alter Markt': (52.2, 11.6)}
        self.assertEqual(ns.district({'title': 'Falschparker in Cracau'}, stops), ('Cracau', [[52.1, 11.6]]))
        self.assertEqual(ns.district({'title': 'Unfall in der Zinckestraße'}, stops), ('', []))

    def test_the_way_people_write(self):
        import backend as b
        P = lambda d, t='': {'title': t, 'desc': d}
        m = P('Die Linie 1 verkehrt nach Herrenkrug\nDie Linie 9 verkehrt über Nordbrückenzug und Strombrückenzug\nDie Linie 10 verkehrt nach Alte Neustadt', 'Breiter Weg Nordabschnitt gesperrt')
        self.assertEqual(ns.new_end(m, b._line_nums), {'1': ['Herrenkrug'], '10': ['Alte Neustadt']})
        self.assertEqual(ns.via(m, b._line_nums), {'9': ['Askanischer Platz', 'Gartenstr.', 'Turmschanzenstr./Friedensbrücke', 'Jerichower Platz', 'Heumarkt', 'Zollbrücke', 'Allee-Center']})
        self.assertEqual([x[0] for x in ns.sections(m)], ['Breiter Weg Nord'])
        m = P('Ab Alter Markt folgende Linienführung\nLinie 2: City Carre, Otto-von-Guericke Str.\nLinie 5: City Carre, Hbf/Willy-Brandt-Platz, Otto-von-Guericke Str.\n'
              'Linie 10: Gleiche Linienführung wie Linie 1', 'Breiter Weg Südabschnitt gesperrt')
        self.assertEqual({k: len(v) for k, v in ns.via(m, b._line_nums).items()}, {'2': 3, '5': 4})     # the street counts as its two stops
        self.assertEqual(ns.same_as(m, b._line_nums), {'10': '1'})
        self.assertEqual(b._disr_line_keys(m, {f'tram:{n}' for n in range(1, 11)}), ['tram:2', 'tram:5', 'tram:10'])
        m = P('Aber es ist Hallische Str. gesperrt.\nLinie 9 verkehrt ab City Carre über Adelheidring, Große Diesdorfer Str., Südring, Wiener Str und danach wieder normale Linienführung\n'
              'Linie 10 verkehrt abwechselnd zum Hauptbahnhof und Buckau.', 'PKW im Gleis S-Bahnhof Buckau')
        self.assertEqual(ns.new_end(m, b._line_nums), {'10': ['Hauptbahnhof', 'Buckau']})
        self.assertEqual([ns.norm(x) for x in ns.via(m, b._line_nums)['9']], ['adelheidring', 'große diesdorfer str', 'südring', 'wiener str'])
        self.assertEqual([s for s, r in b._streets_in(m) if r == 'closed'], ['Hallische Straße'])
        self.assertEqual(b._disruption_kind(m), 'blocked')
        stops = {'City Carré': (1, 1), 'Hauptbahnhof/Kölner Platz': (2, 2), 'Hauptbahnhof/Willy-Brandt-Platz': (3, 3), 'Alte Neustadt, Lostauer Str.': (4, 4),
                 'Herrenkrug (Tram)': (5, 5), 'Buckau (Wasserwerk)': (6, 6)}
        self.assertEqual([x[1] for x in ns.locate(['City Carre', 'Hauptbahnhof', 'Hbf/Willy-Brandt-Platz', 'Alte Neustadt', 'Herrenkrug', 'Buckau'], stops)], [1, 3, 4, 5, 6])     # both spellings of the station are one stop

    def test_delays_in_the_whole_net(self):
        import backend as b
        import discord_feed as df
        m = {'title': 'Alle Linien im Stadtgebiet', 'desc': 'Aktuell kommt es zu Verzögerungen auf der Otto-von-Guericke-Str.'}
        self.assertEqual(b._disruption_kind(m), 'delay')
        self.assertTrue(ns.WHOLE_NET.search(m['title']))
        self.assertFalse(ns.WHOLE_NET.search('Alle Linien fahren über die Otto-von-Guericke Str.'))
        self.assertEqual([s for s, _ in b._streets_in(m)], ['Otto-von-Guericke-Straße'])
        self.assertEqual(b._disruption_kind({'title': 'Linie 1: Unfall', 'desc': 'Es kommt zu Verspätungen.'}), 'accident')
        msg = df.message({'kind': 'new', 'item': dict(m, id='x', kind='delay', net=True, lines=['tram:9'], slow={'Otto-von-Guericke-Straße': []})})
        f = {x['name']: x['value'] for x in msg['embed']['fields']}
        self.assertIn('Alle Linien', f['Linien'])
        self.assertEqual(f['Wo'], 'Otto-von-Guericke-Straße')
        self.assertIn('closedAt', df._slim({'closedAt': ['Hauptbahnhof']}))

    def test_other_lines_only_when_they_run_today(self):
        import time
        import backend as b
        old, radar = b._line_shapes['lines'], b._radar_cache.get('data')
        try:
            b._line_shapes['lines'] = {'tram:9': {'shapes': {'a': {'ts': time.time(), 'pts': []}}}}
            b._radar_cache['data'] = {'vehicles': [{'type': 'tram', 'short': '5'}]}
            self.assertEqual([b._runs_today(f'tram:{n}') for n in (9, 5, 3)], [True, True, False])
            b._radar_cache['data'] = None
            self.assertTrue(b._runs_today('tram:3'))
        finally:
            b._line_shapes['lines'], b._radar_cache['data'] = old, radar

    def test_sloppy_typing(self):
        import backend as b
        for t in ('Linie 1: Unfall Pablo Picasso Str,', 'Unfall Pablo-Picasso-Straße', 'Unfall Pablo Picasso', 'unfall pablo picasso strasse!'):
            self.assertTrue(ns.mentioned('Pablo-Picasso-Str.', ns.flat(t)), t)
        self.assertFalse(ns.mentioned('Pablo-Picasso-Str.', ns.flat('Unfall in der Picassostraße')))
        self.assertFalse(ns.mentioned('Planckstr.', ns.flat('Unfall am Planck-Institut')))
        self.assertEqual(ns.locate(['Pablo Picasso Straße'], {'Pablo-Picasso-Str.': (1, 2)}), [['Pablo-Picasso-Str.', 1, 2]])
        for d in ('Linie 1 wird zum Neustädter See umgeleitet.', 'Umleitung zum Neustädter See', 'Wir fahren zum Neustädter See.'):
            self.assertEqual(ns.new_end({'title': 'Linie 1: Unfall', 'desc': d}, b._line_nums), {'1': ['Neustädter See']}, d)
        self.assertEqual(ns.new_end({'title': 'Linie 1: Unfall', 'desc': 'Linie 1 wird über Listemannstr. umgeleitet.'}, b._line_nums), {})

    def test_building_work_without_closure(self):
        f = lambda d: ns.only_slow({'title': 'Linie 5 & 6: Gleisbauarbeiten', 'desc': d})
        self.assertTrue(f('Am Jerichower Platz finden Gleisbauarbeiten statt, deshalb kann es zu Verzögerungen kommen.'))
        self.assertFalse(f('Der Jerichower Platz ist gesperrt, es kommt zu Verzögerungen.'))
        self.assertFalse(f('Die Haltestelle entfällt, es kommt zu Verspätungen.'))
        self.assertFalse(f('Am Jerichower Platz finden Gleisbauarbeiten statt.'))

    def test_bus_52_ramp(self):
        import backend as b
        m = {'title': 'Linie 52:Havarie (SWM) in der Auffahrt Sudenburger Wuhne auf die Westringbrücke',
             'desc': 'Wir leiten um: In Richtung Kastanienstraße ab Helmstedter Straße weiter über Sudenburger Wuhne, Halberstädter Straße, Magdeburger Ring, '
                     'Abfahrt Liebknechtstraße zum Schlachthof und ab da planmäßig. Nicht bediente Haltestellenin Richtung Kastanienstraße sind Westringbrücke und Hermann-Gieseler-Halle'}
        self.assertEqual(ns.ramp(m), ('Auffahrt', 'Sudenburger Wuhne', 'Westringbrücke'))
        self.assertEqual(ns.parse(m, b._line_nums)['52']['skipped'], ['Westringbrücke', 'Hermann-Gieseler-Halle'])
        self.assertEqual(ns.one_way(m), 'Richtung Kastanienstraße')
        self.assertIn('Sudenburger Wuhne', [s for s, _ in b._streets_in(m)])
        lines = {'bus:52': {'shapes': {'a': {'ts': 1, 'pts': [[52.118, 11.606], [52.122, 11.606]]}}, 'stops': {}}}
        geo = {'Sudenburger Wuhne': [[[52.117, 11.600], [52.118, 11.6059]]], 'Westringbrücke': [[[52.117, 11.6061], [52.121, 11.6061]]]}
        _, _, closed, _, pins = b._disruption_geometry(m, lines, {}, {'Westringbrücke': (52.1185, 11.6068)}, geocode=lambda st: geo.get(st, []))
        self.assertEqual(closed, {})
        self.assertEqual(pins[0]['label'], 'Auffahrt Sudenburger Wuhne')
        self.assertAlmostEqual(pins[0]['lat'], 52.118, 3)
        for t in ('Die Haltestellen Arndtstr. und Westring entfallen.', 'Die Haltestellen Arndtstr. und Westring können leider nicht bedient werden.',
                  'Die Haltestellen Arndtstr. und Westring können in Fahrtrichtung Olvenstedter Platz nicht bedient werden.'):
            self.assertEqual(ns.parse({'title': 'Linie 1: Unfall', 'desc': t}, b._line_nums)['1']['skipped'], ['Arndtstr', 'Westring'], t)

    def test_line_72_verb_first(self):
        import backend as b
        d = ('Daher können die Haltestellen Schule Nordwest, Juliusstraße, Lorenzweg, Ostrowskistraße und Boquet-Graseweg in Fahrtrichtung Olvenstedter Platz '
             'nicht bedient werden.\nWir leiten um: Die Busse fahren stattdessen über den Boquet-Graseweg. Die Gegenrichtung ist nicht betroffen.')
        got = ns.parse({'title': 'Linien 72 und N9: Umleitung wegen Bauarbeiten', 'desc': d}, b._line_nums)
        self.assertEqual(got['72']['skipped'], ['Schule Nordwest', 'Juliusstraße', 'Lorenzweg', 'Ostrowskistraße', 'Boquet-Graseweg'])

    def test_no_text_freezes_the_reader(self):
        import time
        import backend as b
        stops = {'Alter Markt': (1, 1)}
        for piece in ('VOLLSPERRUNG HASSELBACHPLATZ ALLE LINIEN ', 'Otto-von-Guericke-Str-', 'A/B/C/', 'Die Haltestellen Alter Markt ', 'AbCdEfGh', 'S-Bahnhof Buckau/Puppentheater, ',
                      'zwischen Alter Markt und ', 'Nord: Alter Markt - Zoo ', 'Linie 1, 2 und 3 ', 'und mit der Linie 9 nach Alter Markt ', 'ab Alter Markt über ', 'Richtung Alter Markt ', 'fahren bis Alter Markt (Tram) / '):
            for n in (3, 12, 200):
                m = {'title': 'Linie 1: ' + piece * min(n, 6), 'desc': (piece * n)[:3000], 'id': 'x'}
                t = time.time()
                ns.closed_stops(m, stops), ns.via(m, b._line_nums), ns.new_end(m, b._line_nums), ns.parse(m, b._line_nums), ns.way_ends(m, b._line_nums)
                ns.only_between(m, b._line_nums), ns.parts(m, b._line_nums), ns.far_end(m, b._line_nums), ns.from_to(m, b._line_nums), ns.one_way(m), ns.stretch(m), ns.ramp(m), ns.sections(m), ns.district(m, stops), b._streets_in(m), b._disruption_kind(m)
                self.assertLess(time.time() - t, 1, piece)

    def test_line_cut_in_two(self):
        import backend as b
        P = lambda d, t='Linie 1: Unfall Kastanienstr.': ns.parts({'title': t, 'desc': d}, b._line_nums)
        want = {'1': [('Nord', ['Kannenstieg', 'Neustädter See']), ('Süd', ['Sudenburg', 'Zoo'])]}
        for d in ('Linie 1\nNord: Kannenstieg - Neustädter See\nSüd: Sudenburg - Zoo', 'Linie 1:\nNord: Kannenstieg – Neustädter See\nSüd: Sudenburg <-> Zoo',
                  'Linie 1 Nord: Kannenstieg bis Neustädter See\nLinie 1 Süd: fährt zwischen Sudenburg und Zoo', 'Nordast: von Kannenstieg nach Neustädter See\nSüdast: von Sudenburg nach Zoo'):
            self.assertEqual(P(d), want, d)
        self.assertEqual(P('Nord: bis Klosterwuhne\nSüd: bis Nicolaiplatz'), {'1': [('Nord', ['Klosterwuhne']), ('Süd', ['Nicolaiplatz'])]})
        self.assertEqual(P('Unfall in Magdeburg Nord. Wir fahren zum Zoo.'), {})

    def test_two_lines_in_one_sentence(self):
        import backend as b
        m = {'title': 'Linien 1, 9: PKW im gleis an der Klosterwuhne', 'desc': 'Wir fahren mit der Linie 1 bis Zoo/Pettenkoferstr. und mit der Linie 9 nach Rothensee'}
        self.assertEqual(ns.new_end(m, b._line_nums), {'1': ['Zoo/Pettenkoferstr'], '9': ['Rothensee']})
        stops = {'Zoo': (52.1639, 11.6473), 'Neue Neustadt, Pettenkoferstr.': (52.1645, 11.6515)}
        self.assertEqual(ns.locate(['Zoo/Pettenkoferstr.'], stops)[0][0], 'Neue Neustadt, Pettenkoferstr.')

    def test_closed_stop(self):
        import backend as b
        stops = {'Hauptbahnhof/Kölner Platz': (1, 1), 'Hauptbahnhof/Willy-Brandt-Platz': (2, 2), 'S-Bahnhof Neustadt (Tram)': (3, 3), 'Alter Markt': (4, 4)}
        m = {'title': 'Hauptbahnhof gesperrt', 'desc': 'Alle Linien fahren über die Otto-von-Guericke Str.'}
        self.assertEqual(ns.closed_stops(m, stops), [('Hauptbahnhof', [[1, 1], [2, 2]])])
        self.assertEqual(ns.via(m, b._line_nums, ['4']), {'4': ['Verkehrsbetriebe', 'Haeckelstr./Museum']})
        self.assertTrue(ns.ALL_LINES.search(m['desc']))
        self.assertEqual(ns.closed_stops({'title': 'Hauptbahnhof/Kölner Platz gesperrt', 'desc': ''}, stops), [('Hauptbahnhof/Kölner Platz', [[1, 1]])])
        self.assertEqual(ns.closed_stops({'title': 'Haltestelle Alter Markt gesperrt', 'desc': ''}, stops), [('Alter Markt', [[4, 4]])])
        self.assertEqual(ns.closed_stops({'title': 'Unfall am Hauptbahnhof', 'desc': 'Die Hallische Straße ist gesperrt.'}, stops), [])

    def test_parts_of_town(self):
        stops = {'Arndtstr.': (1, 1), 'Neustädter See': (2, 2), 'Mariannenstr.': (3, 3), 'Sudenburg, Kroatenweg': (4, 4), 'Sudenburg, Braunlager Str.': (5, 5), 'Budenbergstr.': (6, 6)}
        for text, want in (('Unfall in Stadtfeld Ost', 'Stadtfeld Ost'), ('Störung im Bereich Neustädter See', 'Neustädter See'), ('PKW im Gleis in Fermersleben', 'Fermersleben')):
            self.assertEqual(ns.district({'title': text}, stops)[0], want)
        self.assertEqual(ns.district({'title': 'Linie 2 verkehrt nur bis Buckau'}, stops), ('', []))
        self.assertEqual(ns.locate(['Sudenburg'], stops)[0][1], 4)
        eu = {'Harsdorfer Str.': (7, 7), 'Alexander-Puschkin-Str.': (8, 8)}
        self.assertEqual(ns.district({'title': 'Linie 5: Oberleitungsschaden Europaring'}, eu), ('Europaring', [[7, 7], [8, 8]]))
        self.assertEqual(ns.district({'title': 'Umleitung über Europaring'}, eu), ('', []))

    def test_other_line_at_the_same_place(self):
        import time
        import backend as b
        from unittest import mock
        mk = lambda n, lon: {'short': n, 'type': 'tram', 'color': '#111111', 'stops': {'AOK': [52.12, 11.62]}, 'shapes': {'A': {'ts': time.time(), 'pts': [[52.10, lon], [52.14, lon]]}}}
        with mock.patch.object(b, '_known_lines', return_value={'tram:9': mk('9', 11.62), 'tram:5': mk('5', 11.62), 'tram:2': mk('2', 11.63), 'tram:N8': mk('N8', 11.62)}), \
                mock.patch.object(b, '_snap_network', return_value={}), mock.patch.object(b, '_nways_state', return_value={}):
            it = b._build_disruption_map([{'id': 'x', 'title': 'Linie 9: PKW im Gleis an der Haltestelle AOK', 'desc': 'Bitte Geduld.', 'lines': []}], keep=False)['items'][0]
        self.assertEqual(it['also'], ['tram:5'])

    def test_one_direction(self):
        self.assertEqual(ns.one_way({'desc': 'Unfall an der AOK stadtauswärts. Die Gegenrichtung ist nicht betroffen.'}), 'stadtauswärts')
        self.assertEqual(ns.one_way({'desc': 'Gesperrt in Fahrtrichtung Neustadt. Die Gegenrichtung ist nicht betroffen.'}), 'Richtung Neustadt')
        self.assertEqual(ns.one_way({'desc': 'Unfall. Beide Richtungen sind betroffen, auch stadtauswärts.'}), '')
        self.assertEqual(ns.one_way(MSG), '')

    def test_short_stop_name(self):
        import backend as b
        stops = {'AOK': (52.14371, 11.63992), 'Listemannstr.': (52.1377, 11.6442)}
        m = {'title': 'Linie 9: Unfall', 'desc': 'Unfall an der Haltestelle AOK. Umleitung über Listemannstr.'}
        pins = b._disruption_geometry(m, {}, {}, stops, geocode=lambda s: [])[4]
        self.assertEqual(pins[0]['label'], 'AOK')
        self.assertEqual(b._disruption_geometry(dict(m, desc='Aokiweg gesperrt'), {}, {}, stops, geocode=lambda s: [])[4], [])

    def test_renamed_stop(self):
        stops = {'Landgericht': (52.11732, 11.61969), 'Langenweddingen, Halberstädter Str.': (52.03, 11.52)}
        self.assertEqual(ns.locate(['Halberstädter Straße', 'Leipziger Straße'], stops), [['Landgericht', 52.11732, 11.61969]])
        self.assertEqual(ns.locate(['Halberstädter Straße/Leipziger Straße'], stops)[0][0], 'Landgericht')

    def test_real_message_is_understood(self):
        import datetime
        import backend as b
        import normalways as nw
        self.assertEqual([s for s, r in b._streets_in(MSG) if r == 'closed'], ['Hallische Straße'])
        self.assertEqual(b._disr_line_keys(MSG, {'tram:3', 'tram:9', 'tram:10'})[:3], ['tram:3', 'tram:9', 'tram:10'])
        old = {'title': 'Linien 72 und N9', 'time': '05.06.2026, 09:13 Uhr', 'desc': 'Linien 72 und N9:Ab Montag, den 8. Juni, kommt es zu einer Umleitung.'}
        self.assertEqual(nw.start_date(old, datetime.date(2026, 12, 30)), datetime.date(2026, 6, 8))   # not next year

    def test_spacing_change_is_no_update(self):
        import discord_feed as df
        self.assertEqual(df._norm_desc('SEV 40:Vom 11.01.'), df._norm_desc('SEV 40: Vom 11.01.'))


if __name__ == '__main__':
    unittest.main()
