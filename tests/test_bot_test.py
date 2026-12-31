import base64
import unittest
from unittest import mock

import backend as b


class BotTest(unittest.TestCase):
    def post(self, body, key='k'):
        with mock.patch.dict(b.os.environ, {'MVB_BOT_KEY': 'k'}), mock.patch.object(b, '_street_geometry', return_value=[]), \
                mock.patch.object(b._disruption_geometry, '__defaults__', (lambda s: [], ())), \
                mock.patch.object(b, '_snap_network', return_value={}), mock.patch.object(b, '_Tiles', return_value=None):
            return b.app.test_client().post('/api/bot/test', json=body, headers={'X-Bot-Key': key})

    def test_nothing_leaks_into_the_app(self):
        before = dict(b._disr_map_cache)
        with mock.patch.object(b._discord, 'observe') as seen:
            r = self.post({'title': 'Linie 4: Falschparker in Cracau', 'desc': 'Wir fahren zum Messegelände.'})
        j = r.get_json()
        self.assertEqual((r.status_code, j['posted'], j['understood']['Linien'], j['understood']['Art']), (200, True, '4', 'Falschparker'))
        self.assertEqual(base64.b64decode(j['png'])[:4], b'\x89PNG')
        self.assertEqual(b._disr_map_cache, before)
        seen.assert_not_called()

    def test_key_title_and_night(self):
        self.assertEqual(self.post({'title': 'x'}, key='falsch').status_code, 404)
        self.assertEqual(self.post({'title': ' '}).status_code, 400)
        self.assertFalse(self.post({'title': 'Linie N7: Umleitung'}).get_json()['posted'])


if __name__ == '__main__':
    unittest.main()
