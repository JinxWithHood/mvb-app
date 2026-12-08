"""Nächste Haltestelle: /api/nearby sortiert nach Entfernung und schätzt den Fußweg."""
import unittest
from unittest import mock

import helpers  # noqa: F401
import backend


class St:
    def __init__(self, id_, name, lat, lon):
        self.id, self.name, self.latitude, self.longitude = id_, name, lat, lon


class NearbyTests(unittest.TestCase):
    def setUp(self):
        backend._nearby_cache.clear()
        self.client = backend.app.test_client()

    def test_sorted_with_walk(self):
        fake = mock.Mock()
        fake.nearby.return_value = [St('2', 'Magdeburg, Leiterstraße', 52.1250, 11.6330),
                                    St('1', 'Magdeburg, Hasselbachplatz', 52.1238, 11.6300),
                                    St('1', 'Magdeburg, Hasselbachplatz', 52.1238, 11.6300)]
        with mock.patch.object(backend, 'nasa_client', fake):
            r = self.client.get('/api/nearby?lat=52.1236&lon=11.6297&n=5')
        stops = r.get_json()['stops']
        self.assertEqual([s['id'] for s in stops], ['1', '2'])            # nearest first, no duplicates
        self.assertLess(stops[0]['dist'], 60)
        self.assertGreaterEqual(stops[0]['walk'], 1)

    def test_bad_input(self):
        self.assertEqual(self.client.get('/api/nearby?lat=x&lon=1').status_code, 400)
        self.assertEqual(self.client.get('/api/nearby?lat=95&lon=1').status_code, 400)


if __name__ == '__main__':
    unittest.main()
