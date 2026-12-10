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


if __name__ == '__main__':
    unittest.main()
