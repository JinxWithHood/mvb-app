"""Liniennetz als Bild."""
import unittest
from unittest import mock

import helpers  # noqa: F401
import backend
import netimage

LINES = [{'short': '2', 'type': 'tram', 'color': '#5566A4', 'shapes': [[[52.13, 11.60], [52.12, 11.63], [52.10, 11.65]]],
          'stops': [['Magdeburg, Alter Markt', 52.12, 11.63]]},
         {'short': '52', 'type': 'bus', 'color': '#7B4A9C', 'shapes': [[[52.14, 11.61], [52.11, 11.62]]], 'stops': []}]


class NetImageTests(unittest.TestCase):
    def test_png(self):
        for kind in ('all', 'bus', 'tram'):
            png = netimage.render(LINES, kind=kind)
            self.assertTrue(png.startswith(b'\x89PNG'))
        self.assertTrue(netimage.render([], kind='all').startswith(b'\x89PNG'))     # nothing loaded yet

    def test_endpoint(self):
        backend._netimg_cache.clear()
        resp = mock.Mock(); resp.get_json.return_value = {'lines': LINES}
        with mock.patch.object(backend, 'get_line_shapes', return_value=resp):
            r = backend.app.test_client().get('/api/liniennetz.png?nur=bus&dunkel=1')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, 'image/png')


if __name__ == '__main__':
    unittest.main()
