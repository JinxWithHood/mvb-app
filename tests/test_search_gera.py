"""Suche: Gera Hbf / Gera Süd (knapp südlich vom alten NASA-Gebiet) dürfen nicht verschwinden."""
import unittest
from unittest import mock

import helpers  # noqa: F401
import backend as b
import transitous


class Loc:
    def __init__(self, i, n, lat, lon):
        self.id, self.name, self.latitude, self.longitude = i, n, lat, lon


class GeraSearchTests(unittest.TestCase):
    def run_search(self, q, nasa, tr):
        fake = mock.Mock()
        fake.locations.return_value = nasa
        with mock.patch.object(b, 'nasa_client', fake), \
             mock.patch.object(b.dbweb, 'is_blocked', return_value=True), \
             mock.patch.object(transitous, 'geocode', side_effect=lambda text, limit=10: tr(text)) as geo:
            r = b.app.test_client().get('/api/search', query_string={'q': q})
        return [x['name'] for x in r.get_json()], geo

    def test_gera_hbf_kept_and_transitous_asked_with_full_word(self):
        names, geo = self.run_search('Gera Hbf', [Loc('8010125', 'Gera Hbf', 50.8826, 12.0870)],
                                     lambda text: [{'id': 'tr:de-DELFI_x', 'name': 'Gera, Heinrichstraße', 'lat': 50.88, 'lon': 12.08}])
        self.assertIn('Gera Hbf', names)
        self.assertEqual(geo.call_args[0][0], 'Gera Hauptbahnhof')

    def test_gera_sued_kept_even_far_south(self):
        names, _ = self.run_search('Gera Süd', [Loc('8011583', 'Gera Süd', 50.8636, 12.0790)],
                                   lambda text: [{'id': 'tr:de-DELFI_y', 'name': 'Gera, Südbahnhof', 'lat': 50.86, 'lon': 12.08}])
        self.assertIn('Gera Süd', names)

    def test_nasa_id_for_transitous_ids(self):
        fake = mock.Mock()
        fake.locations.return_value = [Loc('8010125', 'Gera Hbf', 50.88, 12.08)]
        with mock.patch.object(b, 'nasa_client', fake):
            self.assertEqual(b._nasa_id_for('tr:de-DELFI_x', 'Gera Hauptbahnhof'), '8010125')
        self.assertEqual(fake.locations.call_args[0][0], 'Gera Hbf')
        self.assertTrue(b._in_nasa_area((50.88, 12.08)))


if __name__ == '__main__':
    unittest.main()
