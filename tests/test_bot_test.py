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

    def hook(self, url, answer=None, key='k'):
        b._webhook_test['ts'] = 0
        with mock.patch.dict(b.os.environ, {'MVB_BOT_KEY': 'k', 'DISCORD_WEBHOOK_URL': url}), mock.patch.object(b.requests, 'post', side_effect=answer) as post:
            r = b.app.test_client().post('/api/bot/webhook-test', headers={'X-Bot-Key': key})
        return r, post

    def test_webhook_test(self):
        url = 'https://discord.com/api/webhooks/123/geheim'
        good = mock.Mock(status_code=200, text='', json=lambda: {'channel_id': '77'})
        r, post = self.hook(url, [good])
        self.assertEqual(r.get_json(), {'ok': True, 'reason': None, 'status': 200, 'channel': '77'})
        self.assertEqual(post.call_args.kwargs['files']['files[0]'][1][:4], b'\x89PNG')
        self.assertEqual(self.hook(url, [good], key='falsch')[0].status_code, 404)
        self.assertEqual(self.hook('')[0].get_json()['reason'], 'missing')
        self.assertEqual(self.hook('https://example.org/x')[0].get_json()['reason'], 'format')
        gone = mock.Mock(status_code=404, text='', json=lambda: {'message': 'Unknown Webhook'})
        self.assertEqual(self.hook(url, [gone])[0].get_json()['status'], 404)
        r, _ = self.hook(url, OSError(url))
        self.assertEqual(r.get_json()['reason'], 'network')
        self.assertNotIn('geheim', r.get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
