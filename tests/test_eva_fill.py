"""Wagenreihung: Halte im INSA-Gebiet bekommen ihre DB-Nummer über den Namen."""
import unittest
from unittest import mock

import helpers  # noqa: F401
import backend


class Loc:
    def __init__(self, id_, name):
        self.id, self.name = id_, name


class FillTests(unittest.TestCase):
    def test_known_and_looked_up(self):
        fake = mock.Mock()
        fake.locations.return_value = [Loc('7391', 'Gerwisch, Bahnhof'), Loc('8010999', 'Gerwisch')]
        with mock.patch.object(backend, 'nasa_client', fake):
            stops = [{'name': 'Magdeburg Hbf', 'eva': None}, {'name': 'Gerwisch', 'eva': None},
                     {'name': 'Königsborn', 'eva': '8012066'}]
            backend._fill_missing_eva(stops)
        self.assertEqual(stops[0]['eva'], '8010224')
        self.assertEqual(stops[1]['eva'], '8010999')
        self.assertEqual(stops[2]['eva'], '8012066')

    def test_no_wrong_match(self):
        fake = mock.Mock()
        fake.locations.return_value = [Loc('8010998', 'Irgendwo Hbf')]
        with mock.patch.object(backend, 'nasa_client', fake):
            stops = [{'name': 'Irgendwo', 'eva': None}]
            backend._fill_missing_eva(stops)
        self.assertIsNone(stops[0]['eva'])


if __name__ == '__main__':
    unittest.main()
