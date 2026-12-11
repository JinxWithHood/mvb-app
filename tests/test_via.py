"""Via ("über") in der Verbindungssuche: native Parameter + Prüfung jeder Verbindung."""
import datetime
import unittest
from unittest import mock

import helpers  # noqa: F401
import backend as b
import dbweb
import transitous

T0 = datetime.datetime(2026, 12, 11, 10, 0)


def t(m):
    return T0 + datetime.timedelta(minutes=m)


def leg(line, a, z, m0, m1, stops=(), a_full=None, z_full=None, a_id='', z_id='', typ='tram', mvb=True):
    return {'kind': 'transit', 'src': 'nasa', 'journeyId': 'j', 'line': line, 'label': line, 'type': typ, 'color': '#336699',
            'textColor': '#fff', 'operator': 'MVB', 'mvb': mvb, 'direction': z,
            'from': b._point(t(m0), None, a), 'to': b._point(t(m1), None, z),
            'fromFull': a_full or a, 'toFull': z_full or z, 'fromId': a_id, 'toId': z_id,
            'stops': [{'name': n, 'full': f, 'sid': sid, 'planned': b._hm(t(m0 + i + 1)), 'rt': None, 'delay': None, 'cancelled': False}
                      for i, (n, f, sid) in enumerate(stops)],
            'durationMin': m1 - m0, 'notes': [], 'attrs': [], 'cancelled': False, 'md': True}


def conn(*legs):
    return b._finish_connection({'id': 'x', 'source': 'nasa', 'legs': list(legs), 'price': None, 'durationMin': 0})


def via(name, stay=0, ids=()):
    return {'id': '', 'name': name, 'stay': stay, 'ids': list(ids)}


# Hasselbachplatz -(Str 9)-> Hauptbahnhof (24 Min Umstieg) -(IC)-> Leipzig Hbf, IC passes Köthen and Halle
def sample():
    return conn(
        leg('9', 'Hasselbachplatz', 'Hauptbahnhof/Willy-Brandt-Platz', 0, 6,
            stops=[('Leiterstraße', 'Magdeburg, Leiterstraße', '7001')],
            a_full='Magdeburg, Hasselbachplatz', z_full='Magdeburg, Hauptbahnhof/Willy-Brandt-Platz', a_id='7393', z_id='7401'),
        leg('IC 2445', 'Magdeburg Hbf', 'Leipzig Hbf', 30, 102,
            stops=[('Köthen', 'Köthen', '8010195'), ('Halle(Saale)Hbf', 'Halle(Saale)Hbf', '8010159')],
            a_id='8010224', z_id='8010205', typ='express', mvb=False),
    )


class ViaMatchTests(unittest.TestCase):
    def test_through_intermediate_stop(self):
        c = b._apply_vias([sample()], [via('Halle (Saale) Hbf')])
        self.assertEqual(len(c), 1)
        v = c[0]['via'][0]
        self.assertTrue(v['through'])
        self.assertEqual((v['name'], v['at']), ('Halle (Saale) Hbf', 'Halle(Saale)Hbf'))
        ic = [l for l in c[0]['legs'] if l['kind'] == 'transit'][1]
        self.assertEqual([s.get('via') for s in ic['stops']], [None, 1])

    def test_transfer_with_stay(self):
        c = b._apply_vias([sample()], [via('Magdeburg Hbf', stay=15)])
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]['via'][0]['stayMin'], 24)
        self.assertFalse(c[0]['via'][0]['through'])
        self.assertEqual((c[0]['via'][0]['arr'], c[0]['via'][0]['dep']), ('10:06', '10:30'))

    def test_stay_too_short_or_only_passing(self):
        self.assertEqual(b._apply_vias([sample()], [via('Magdeburg Hbf', stay=30)]), [])
        self.assertEqual(b._apply_vias([sample()], [via('Köthen', stay=5)]), [])     # train only stops briefly

    def test_two_vias_in_order(self):
        ok = b._apply_vias([sample()], [via('Leiterstraße'), via('Köthen')])
        self.assertEqual([v['at'] for v in ok[0]['via']], ['Leiterstraße', 'Köthen'])
        self.assertEqual(b._apply_vias([sample()], [via('Köthen'), via('Leiterstraße')]), [])

    def test_missing_via_is_dropped(self):
        self.assertEqual(b._apply_vias([sample()], [via('Magdeburg-Neustadt')]), [])
        self.assertEqual(b._apply_vias([sample()], [via('Dessau Hbf')]), [])

    def test_match_by_id_even_with_other_name(self):
        ok = b._apply_vias([sample()], [via('Leipzig/Halle Flughafen', ids=['8010159'])])
        self.assertEqual(len(ok), 1)

    def test_name_variants(self):
        k = b._via_keys
        self.assertTrue(b._via_name_match(k('Magdeburg Hbf'), k('Magdeburg, Hauptbahnhof/Willy-Brandt-Platz')))
        self.assertTrue(b._via_name_match(k('Magdeburg, Hasselbachplatz'), k('Hasselbachplatz')))
        self.assertTrue(b._via_name_match(k('Halle (Saale) Hbf'), k('Halle(Saale)Hbf')))
        self.assertTrue(b._via_name_match(k('Magdeburg-Sudenburg'), k('Magdeburg, Sudenburg')))
        self.assertFalse(b._via_name_match(k('Magdeburg Hbf'), k('Magdeburg-Neustadt')))
        self.assertFalse(b._via_name_match(k('Magdeburg Hbf'), k('Halle (Saale) Hbf')))
        self.assertFalse(b._via_name_match(k('Alter Markt'), k('Alte Neustadt')))
        self.assertTrue(b._via_id_match(['de:15003:7393'], 'de:15003:7393:0:1'))      # platform of the via stop
        self.assertFalse(b._via_id_match(['7393'], '73930'))

    def test_parse_vias(self):
        from werkzeug.datastructures import MultiDict
        v = b._parse_vias(MultiDict([('via', '1'), ('viaName', 'A'), ('viaStay', '15'), ('via', '2'), ('viaName', 'B'),
                                     ('viaStay', 'x'), ('via', '3'), ('viaName', 'C')]))
        self.assertEqual([(x['id'], x['name'], x['stay']) for x in v], [('1', 'A', 15), ('2', 'B', 0)])


class ViaRequestTests(unittest.TestCase):
    def test_transitous_params(self):
        with mock.patch.object(transitous, '_get', return_value={}) as g:
            transitous.plan('a', 'b', T0, via=['de:1', 'de:2'], via_stay=[0, 15])
        params = g.call_args[0][1]
        self.assertEqual((params['via'], params['viaMinimumStay']), ('de:1,de:2', '0,15'))

    def test_bahn_de_body(self):
        with mock.patch.object(dbweb, '_request', return_value={}) as r:
            dbweb.journeys_raw('A=1@L=1@', 'A=1@L=2@', T0, via=[{'lid': 'A=1@L=3@', 'stay': 10}])
        self.assertEqual(r.call_args.kwargs['body']['zwischenhalte'], [{'id': 'A=1@L=3@', 'aufenthaltsdauer': 10}])

    def test_nasa_body_has_via_and_stay(self):
        from pyhafas.profile import NASAProfile
        from pyhafas.types.fptf import Station
        p = NASAProfile()
        b._VIA_STAY_TL.stays = [0, 20]
        try:
            body = p.format_journeys_request(Station('1'), Station('2'), [Station('3'), Station('4')], T0, 5, 3, {}, 6)
        finally:
            b._VIA_STAY_TL.stays = None
        vl = body['req']['viaLocL']
        self.assertEqual([x['loc']['lid'] for x in vl], ['A=1@L=3@', 'A=1@L=4@'])
        self.assertEqual([x.get('min') for x in vl], [None, 20])

    def test_endpoint_filters_and_explains(self):
        c = b.app.test_client()

        def _routes_nasa(ctx):
            return {'source': 'nasa', 'connections': b._apply_vias([sample()], [dict(v, ids=[]) for v in ctx['vias']]),
                    'earlier': None, 'later': None, 'from': {}, 'to': {}}

        def _routes_transitous(ctx):
            return {'source': 'tr', 'connections': []}

        with mock.patch.object(b, '_routes_nasa', new=_routes_nasa), \
             mock.patch.object(b, '_routes_transitous', new=_routes_transitous), \
             mock.patch.object(b, '_both_in_nasa_area', return_value=True), \
             mock.patch.object(b.dbweb, 'journeys_raw', side_effect=b.dbweb.DbWebBlocked('blocked')), \
             mock.patch.object(b, '_db_lid_for', return_value=('A=1@L=1@', 'X')):
            r = c.get('/api/routes?from=1&fromName=Hasselbachplatz&to=2&toName=Leipzig%20Hbf&via=&viaName=Halle%20(Saale)%20Hbf&viaStay=0')
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.get_json()['connections'][0]['via'][0]['at'], 'Halle(Saale)Hbf')
            r = c.get('/api/routes?from=1&fromName=Hasselbachplatz&to=2&toName=Leipzig%20Hbf&viaName=Dessau%20Hbf')
            j = r.get_json()
            self.assertEqual((r.status_code, j['connections'], j['viaNone']), (200, [], ['Dessau Hbf']))

if __name__ == '__main__':
    unittest.main()
