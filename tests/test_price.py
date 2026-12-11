"""Fahrpreis in der Verbindungssuche: Preisstufe Magdeburg (010)."""
import unittest

import helpers  # noqa: F401
import backend as b


def leg(n_stops, mvb=True, md=True, typ='tram'):
    return {'kind': 'transit', 'type': typ, 'mvb': mvb, 'md': md, 'stops': [{}] * n_stops}


class PriceTests(unittest.TestCase):
    def test_md_leg(self):
        self.assertTrue(b._md_leg(['Magdeburg, Hasselbachplatz', 'Magdeburg, Alter Markt'], True))
        self.assertTrue(b._md_leg(['Magdeburg Hbf', 'Magdeburg-Neustadt'], False))        # S-Bahn in the city
        self.assertTrue(b._md_leg(['Hasselbachplatz', 'Alter Markt'], True))                # MVB without town names
        self.assertFalse(b._md_leg(['Magdeburg Hbf', 'Biederitz'], False))
        self.assertFalse(b._md_leg(['Magdeburg, ZOB', 'Barleben, Breiteweg'], True))
        self.assertFalse(b._md_leg(['Magdeburgerforth'], False))
        self.assertFalse(b._md_leg(['Magdeburg Hbf', 'Burg (b Magdeburg)'], False))
        self.assertFalse(b._md_leg(['Lübs (b. Magdeburg)'], False))

    def test_short_trip_is_kurzstrecke(self):
        p = b._md_price([leg(2)], 6)                  # 3 stops after boarding
        self.assertEqual((p['ticket'], p['amount'], p['app']), ('Kurzstrecke', 2.0, 1.8))

    def test_longer_or_with_train_is_einzelkarte(self):
        self.assertEqual(b._md_price([leg(3)], 8)['ticket'], 'Einzelkarte')
        self.assertEqual(b._md_price([leg(0), leg(1)], 9)['ticket'], 'Kurzstrecke')          # 1 + 2 stops, change in between
        self.assertEqual(b._md_price([leg(1, mvb=False, typ='sbahn')], 5)['ticket'], 'Einzelkarte')   # Kurzstrecke is MVB only

    def test_outside_or_long_distance_no_city_price(self):
        self.assertIsNone(b._md_price([leg(4, md=False)], 20))
        self.assertIsNone(b._md_price([leg(2, mvb=False, typ='express')], 20))
        self.assertIsNone(b._md_price([], 5))


# real answer shape of a HAFAS TripSearch with getTariff (taken from the pyhafas test data, VSN)
VSN = {'trfRes': {'statusCode': 'OK', 'fareSetL': [{'desc': 'Verbund: VSN |  2 |  Startzone 200 |  Zielzone 281', 'fareL': [
    {'name': 'Einzelfahrschein', 'desc': 'Gültig für Einzelpersonen', 'prc': 330, 'cur': 'EUR'},
    {'name': 'Einzelfahrschein Kinder', 'desc': '6 - 14 Jahre', 'prc': 220, 'cur': 'EUR'},
    {'name': '4er Karte', 'prc': 1150, 'cur': 'EUR'},
    {'name': 'Tageskarte', 'prc': 700, 'cur': 'EUR'},
    {'name': 'Monatskarte', 'prc': 7500, 'cur': 'EUR'}]}], 'totalPrice': {'amount': 330, 'currency': 'EUR', 'prefix': 'ab'}},
    'ovw': [{'type': 'F', 'fareSetX': 0, 'fareX': 0}]}
# newer shape with tickets per fare (DB long-distance)
IC = {'trfRes': {'statusCode': 'OK', 'fareSetL': [{'desc': 'DB Fernverkehr', 'fareL': [
    {'name': 'Flexpreis', 'ticketL': [{'name': 'Erwachsener', 'prc': 4290, 'desc': 'voll flexibel'}]},
    {'name': 'Sparpreis', 'ticketL': [{'name': 'Erwachsener', 'prc': 2199}]}]}]},
    'ovw': [{'type': 'T', 'fareSetX': 0, 'fareX': 0, 'ticketX': 0}]}


class HafasFareTests(unittest.TestCase):
    def test_verbund_fares(self):
        p = b._hafas_fares(VSN)
        self.assertEqual((p['ticket'], p['amount'], p['child']), ('Einzelfahrschein', 3.3, 2.2))
        self.assertEqual(p['tariff'], 'Verbund: VSN · 2 · Startzone 200 · Zielzone 281')
        self.assertEqual(p['options'][0]['name'], 'Einzelfahrschein')
        self.assertIn('Tageskarte', [o['name'] for o in p['options']])

    def test_long_distance_tickets(self):
        p = b._hafas_fares(IC)
        self.assertEqual((p['ticket'], p['amount']), ('Flexpreis – Erwachsener', 42.9))
        self.assertEqual(len(p['options']), 2)

    def test_insa_only_total_price(self):
        # what INSA really answers (10.12.2026, Magdeburg Hbf -> Leipzig Hbf): fare names without prices + totalPrice
        insa = {'trfRes': {'statusCode': 'OK', 'fareSetL': [{'desc': None, 'fareL': [
            {'name': 'Super Sparpreis 2. Klasse', 'prc': None}, {'name': 'Sparpreis 2. Klasse', 'prc': None},
            {'name': 'Flexpreis 2. Klasse', 'prc': None}]}], 'totalPrice': {'amount': 3599, 'currency': 'EUR'}},
            'ovw': [{'fareSetX': 0, 'fareX': 0, 'type': 'F'}]}
        p = b._hafas_fares(insa)
        self.assertEqual((p['amount'], p['ticket'], p['fromPrice']), (35.99, 'Super Sparpreis 2. Klasse', True))
        self.assertEqual([o['name'] for o in p['options']], ['Sparpreis 2. Klasse', 'Flexpreis 2. Klasse'])
        self.assertIsNone(b._hafas_fares({'trfRes': {'statusCode': 'OK', 'msgL': []}}))

    def test_price_in_other_fields(self):
        self.assertEqual(b._fare_cents({'price': {'amount': 4290}}), 4290)
        self.assertEqual(b._fare_cents({'prcS': '42,90 €'}), 4290)
        self.assertIsNone(b._fare_cents({'prc': None}))

    def test_nothing_usable(self):
        self.assertIsNone(b._hafas_fares(None))
        self.assertIsNone(b._hafas_fares({'trfRes': {'statusCode': 'NO_FARES'}}))
        self.assertIsNone(b._hafas_fares({'trfRes': {'fareSetL': [{'fareL': [{'name': 'x', 'prc': 0}]}]}}))

    def test_finish_connection_uses_fares_for_express(self):
        leg_ = {'kind': 'transit', 'line': 'IC 2037', 'type': 'express', 'mvb': False, 'md': False, 'stops': [], 'durationMin': 50,
                'from': b._point(None, None, 'Magdeburg Hbf'), 'to': b._point(None, None, 'Leipzig Hbf')}
        c = b._finish_connection({'id': 'x', 'source': 'nasa', 'legs': [leg_], 'price': None, 'durationMin': 50,
                                  'fares': b._hafas_fares(IC)})
        self.assertEqual(c['price']['amount'], 42.9)
        self.assertNotIn('fares', c)

    def test_city_trip_keeps_mvb_price_but_gets_options(self):
        c = b._finish_connection({'id': 'y', 'source': 'nasa', 'legs': [dict(leg(2), line='Str 2', durationMin=9,
                                  **{'from': b._point(None, None, 'A'), 'to': b._point(None, None, 'B')})],
                                  'price': None, 'durationMin': 9, 'fares': b._hafas_fares(VSN)})
        self.assertEqual(c['price']['source'], 'tarif')
        self.assertTrue(c['price']['options'])


if __name__ == '__main__':
    unittest.main()


class DTicketTests(unittest.TestCase):
    def test_full_fare_trains(self):
        for line, typ in (('ICE 1234', 'express'), ('FLX 1802', 'bus'), ('NJ 40470', 'bus'), ('EN 50', 'bus'), ('IC 2445', 'regional')):
            self.assertTrue(b._needs_full_fare({'line': line, 'label': line, 'type': typ}), line)
        for line, typ in (('RE 1', 'regional'), ('S3', 'sbahn'), ('Str 9', 'tram'), ('Bus 73', 'bus'), ('D', 'tram')):
            self.assertFalse(b._needs_full_fare({'line': line, 'label': line, 'type': typ}), line)

    def test_endpoint_drops_ice_with_dticket(self):
        from unittest import mock
        import test_via
        ice = test_via.conn(test_via.leg('ICE 1', 'Magdeburg Hbf', 'Leipzig Hbf', 0, 60, typ='express', mvb=False))
        re_ = test_via.conn(test_via.leg('RE 30', 'Magdeburg Hbf', 'Leipzig Hbf', 5, 95, typ='regional', mvb=False))
        seen = {}

        def _routes_nasa(ctx):
            seen['modes'] = ctx['modes']
            return {'source': 'nasa', 'connections': [ice, re_], 'earlier': None, 'later': None, 'from': {}, 'to': {}}

        def _routes_transitous(ctx):
            return {'source': 'tr', 'connections': []}

        with mock.patch.object(b, '_routes_nasa', new=_routes_nasa), mock.patch.object(b, '_routes_transitous', new=_routes_transitous), \
             mock.patch.object(b, '_both_in_nasa_area', return_value=True), \
             mock.patch.object(b.dbweb, 'journeys_raw', side_effect=b.dbweb.DbWebBlocked('blocked')), \
             mock.patch.object(b, '_db_lid_for', return_value=('A=1@L=1@', 'X')):
            j = b.app.test_client().get('/api/routes?from=1&fromName=A&to=2&toName=B&dticket=1').get_json()
        self.assertEqual([c['legs'][0]['line'] for c in j['connections']], ['RE 30'])
        self.assertNotIn('express', seen['modes'])
