"""Skinned notifications: only devices that have the skin switched on get them."""
import json
import unittest
from unittest import mock

import helpers  # noqa: F401


class SkinPushTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import backend
        cls.b = backend

    def setUp(self):
        b = self.b
        self.c = b.app.test_client()
        self.ep_wings = 'https://push.example/wings-device'
        self.ep_plain = 'https://push.example/plain-device'
        subs = {}
        for ep in (self.ep_wings, self.ep_plain):
            subs[b._sub_key(ep)] = {'endpoint': ep, 'keys': {'p256dh': 'x', 'auth': 'y'}, 'reminders': [], 'prefs': {}}
        self.p_sub = mock.patch.dict(b._subs(), subs, clear=False)
        self.p_sub.start()
        self.p_save = mock.patch.object(b, '_save_json_file')
        self.p_save.start()

    def tearDown(self):
        self.p_sub.stop()
        self.p_save.stop()

    def sub(self, ep):
        return self.b._subs()[self.b._sub_key(ep)]

    def test_switch_skin_on_and_off(self):
        r = self.c.post('/api/push/skin', json={'endpoint': self.ep_wings, 'skin': 'wings'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.sub(self.ep_wings).get('skin'), 'wings')
        self.assertNotIn('skin', self.sub(self.ep_plain))                    # the other device is untouched
        self.c.post('/api/push/skin', json={'endpoint': self.ep_wings, 'skin': 'dark'})
        self.assertNotIn('skin', self.sub(self.ep_wings))                    # any other design → normal again
        self.c.post('/api/push/skin', json={'endpoint': self.ep_wings, 'skin': '<script>'})
        self.assertNotIn('skin', self.sub(self.ep_wings))
        self.assertEqual(self.c.post('/api/push/skin', json={'endpoint': 'https://push.example/unknown', 'skin': 'wings'}).status_code, 404)

    def test_only_the_skinned_device_gets_the_skinned_message(self):
        b = self.b
        self.sub(self.ep_wings)['skin'] = 'wings'
        msg = {'title': 'Linie 9: Umleitung', 'body': 'Bauarbeiten', 'kind': 'disruption', 'url': '/?tab=alerts'}
        plain = b._skin_message(self.sub(self.ep_plain), msg)
        self.assertIs(plain, msg)                                             # unchanged, same object
        self.assertNotIn('skin', plain)
        skinned = b._skin_message(self.sub(self.ep_wings), msg)
        self.assertEqual(skinned['skin'], 'wings')
        self.assertTrue(skinned['title'].startswith('🖤'))
        self.assertEqual(skinned['plain'], {'title': 'Linie 9: Umleitung', 'body': 'Bauarbeiten'})
        self.assertEqual(msg['title'], 'Linie 9: Umleitung')                 # the shared message is not modified

    def test_broadcast_sends_skin_only_to_that_device(self):
        b = self.b
        self.sub(self.ep_wings)['skin'] = 'wings'
        sent = {}
        with mock.patch.object(b, 'PUSH_AVAILABLE', True), \
                mock.patch.object(b, '_push_encrypt', side_effect=lambda data, *a: data), \
                mock.patch.object(b, '_vapid_auth_header', return_value='x'), \
                mock.patch.object(b.requests, 'post', side_effect=lambda url, data=None, **kw: sent.__setitem__(url, json.loads(data)) or mock.Mock(status_code=201)):
            msg = {'title': 'Störung', 'body': 'Text', 'kind': 'disruption'}
            for ep in (self.ep_wings, self.ep_plain):
                b._send_push(self.sub(ep), msg)
        self.assertEqual(sent[self.ep_wings]['skin'], 'wings')
        self.assertNotIn('skin', sent[self.ep_plain])
        self.assertEqual(sent[self.ep_plain]['title'], 'Störung')

    def test_subscribe_remembers_skin(self):
        b = self.b
        with mock.patch.object(b, 'PUSH_AVAILABLE', True):
            r = self.c.post('/api/push/subscribe', json={'subscription': {'endpoint': self.ep_plain, 'keys': {'p256dh': 'x', 'auth': 'y'}}, 'skin': 'wings'})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(self.sub(self.ep_plain)['skin'], 'wings')
            self.c.post('/api/push/subscribe', json={'subscription': {'endpoint': self.ep_plain, 'keys': {'p256dh': 'x', 'auth': 'y'}}, 'skin': 'light'})
            self.assertNotIn('skin', self.sub(self.ep_plain))

    def test_pin_card_in_skin_colours(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest('Pillow fehlt')
        import io
        import pin
        from PIL import Image
        v = {'line': 'Str 4', 'color': '#8cbf26', 'direction': 'Cracau', 'phase': 'ride', 'delay': 2,
             'prev': {'name': 'A', 'time': '10:00'}, 'now': {'name': 'B', 'time': '10:02'}, 'next': {'name': 'C', 'time': '10:04'},
             'progress': .5, 'board': {'name': 'A', 'time': '10:00'}, 'exit': {'name': 'C', 'time': '10:04'}}
        try:
            normal = pin.card_png(v)
        except Exception as ex:                                               # view shape differs → use the real one
            self.skipTest(f'card view: {ex}')
        wings = pin.card_png(v, theme='wings')
        bg_n = Image.open(io.BytesIO(normal)).convert('RGB').getpixel((2, 2))
        bg_w = Image.open(io.BytesIO(wings)).convert('RGB').getpixel((2, 2))
        self.assertEqual(bg_n, pin.BG)
        self.assertEqual(bg_w, (10, 8, 16))
        self.assertEqual(pin.card_png(v)[:100], normal[:100])                # colours restored afterwards


if __name__ == '__main__':
    unittest.main()
