import json
import unittest

import discord_feed as df


def it(i, title, desc='x', done=False, **k):
    return dict({'id': i, 'title': title, 'desc': desc, 'done': done, 'lines': ['tram:9'], 'kind': 'construction',
                 'detour': {}, 'closed': {}, 'stops': [], 'pins': []}, **k)


class FeedTest(unittest.TestCase):
    def setUp(self):
        self.store = {}
        self.f = df.Feed(lambda: self.store.get('s'), lambda s: self.store.update(s=json.loads(json.dumps(s))))
        self.a = it('a', 'Linie 9 Bauarbeiten Leipziger Straße')
        self.f.observe([self.a], 1000)

    def kinds(self):
        return [e['kind'] for e in self.f.state['events']]

    def test_start_is_silent_then_new_and_done(self):
        self.assertEqual(self.kinds(), [])
        b = it('b', 'Unfall am Damaschkeplatz')
        self.f.observe([self.a, b], 1100)
        self.assertEqual(self.kinds(), ['new'])
        self.f.observe([self.a], 1200)
        self.assertEqual(self.kinds(), ['new'])              # one missing look is not the end
        self.f.observe([self.a], 1300)
        self.assertEqual(self.kinds(), ['new', 'done'])

    def test_edited_title(self):
        self.f.observe([it('a2', 'Linie 9 Bauarbeiten in der Leipziger Straße')], 1100)
        self.assertEqual(self.kinds(), [])
        self.f.observe([it('a3', 'ERLEDIGT: Linie 9 Bauarbeiten Leipziger Straße', done=True)], 1200)
        self.assertEqual(self.kinds(), ['done'])

    def test_detour_appears_once(self):
        way = dict(self.a, detour={'tram:9': [[[52.1, 11.6], [52.2, 11.6]]]})
        self.f.observe([way], 1100)
        self.f.observe([self.a], 1200)
        self.f.observe([way], 1300)
        self.assertEqual(self.kinds(), ['update'])
        self.assertIn('Neuer Linienweg', df.message(self.f.pending(1301)[0])['embed']['title'])

    def test_bot_first_webhook_only_when_late(self):
        self.f.observe([self.a, it('b', 'Unfall Damaschkeplatz')], 1100)
        self.assertEqual(self.f.overdue(1100 + 60), [])
        self.assertEqual(len(self.f.overdue(1100 + df.GRACE)), 1)
        ev = self.f.pending(1100 + df.GRACE)
        self.assertEqual(self.f.overdue(1100 + df.GRACE + 5), [])   # the bot is at it
        self.f.ack([ev[0]['seq']], now=1300)
        self.assertEqual(self.f.overdue(9999), [])
        self.assertEqual(self.f.pending(9999), [])

    def test_restart_keeps_state(self):
        self.f.observe([self.a, it('b', 'Unfall Damaschkeplatz')], 1100)
        g = df.Feed(lambda: self.store['s'], None)
        self.assertEqual(len(g.pending(1110)), 1)
        g.observe([self.a, it('b', 'Unfall Damaschkeplatz')], 1120)
        self.assertEqual(len(g.state['events']), 1)

    def test_webhook_payload(self):
        got = {}

        class R:
            status_code = 200

        def post(url, **k):
            got.update(k)
            return R()
        msg = df.message({'kind': 'new', 'item': self.a, 'ts': 1}, {}, 'https://x')
        self.assertTrue(df.send_webhook('u', msg, b'png', post=post))
        p = json.loads(got['data']['payload_json'])
        self.assertEqual(p['embeds'][0]['image']['url'], 'attachment://stoerung.png')
        self.assertEqual(got['files']['files[0]'][0], 'stoerung.png')
        self.assertEqual(p['allowed_mentions'], {'parse': []})


class SignTest(unittest.TestCase):
    def test_sign(self):
        import discord_feed as f
        for kind, title, want in (('police', 'Umleitung wegen eines Feuerwehreinsatzes', 'fire'), ('police', 'Polizeieinsatz am Hbf', 'police'), ('police', 'Notarzteinsatz', 'medical'),
                                  ('accident', 'Unfall', 'accident'), ('defect', 'Störung an der Oberleitung', 'power'), ('defect', 'Fahrzeugstörung', 'defect'), ('other', 'Störung', 'other')):
            self.assertEqual(f.sign({'kind': kind, 'title': title, 'desc': ''})[0], want, title)
        self.assertEqual(f.sign({'kind': 'accident', 'title': 'Unfall', 'desc': 'Die Feuerwehr ist vor Ort.'})[0], 'accident')

    def test_sev(self):
        import discord_feed as f
        for text, want in (('Wir leiten um zum Neustädter See. SEV aktuell nicht möglich.', 'no'), ('Ein Bus fährt SEV zwischen Diesdorf und Westring.', 'yes'),
                           ('Die Einrichtung eines Schienenersatzverkehrs (SEV) wird geprüft.', 'check'), ('Es gibt keinen Ersatzverkehr.', 'no'), ('Wir leiten um.', None),
                           ('Aktualisierung, 7.50 Uhr:Ein Bus kann nun SEV fahren. Wir bitten um Geduld.\nSEV wird geprüft.', 'yes'), ('SEV kann leider nicht gefahren werden', 'no'),
                           ('Linien 3, 9 und SEV 40: Vom 11.01. bis 07.02.', 'yes')):
            self.assertEqual(f.sev({'title': '', 'desc': text}), want, text)

    def test_every_sign_can_be_drawn(self):
        import disrimage
        from PIL import Image, ImageDraw
        import discord_feed as f
        for name in {s[1] for s in f._SIGNS} | set(f.KIND_LABEL):
            im = Image.new('RGBA', (80, 80))
            disrimage._sign(ImageDraw.Draw(im), name, 40, 40, 34, disrimage.RED)
            self.assertGreater(sum(1 for p in im.getdata() if p == (255, 255, 255, 255)), 150, name)
        for state in ('yes', 'no', 'check'):
            self.assertEqual(disrimage._sev_sign(58, state).size, (58, 58))


class ImageTest(unittest.TestCase):
    def test_renders_even_without_geometry(self):
        import disrimage
        ln = {'tram:9': {'short': '9', 'type': 'tram', 'color': '#006651', 'shapes': [[[52.10, 11.62], [52.13, 11.62], [52.17, 11.63]]], 'stops': []}}
        for item in (it('a', 'x'), it('b', 'y', lines=[]), it('c', 'z', closed={'S': [[[52.12, 11.62], [52.125, 11.62]]]},
                     detour={'tram:9': [[[52.12, 11.62], [52.0, 11.9], [52.13, 11.62]]]})):
            self.assertEqual(disrimage.render(item, ln, {'tram:9': ln['tram:9']['shapes']})[:4], b'\x89PNG')

    def test_no_brand_bar_but_sources(self):
        import io
        import disrimage
        from PIL import Image
        ln = {'tram:9': {'short': '9', 'type': 'tram', 'color': '#006651', 'shapes': [[[52.10, 11.62], [52.17, 11.63]]], 'stops': []}}
        item = it('a', 'Linien 1, 2, 3, 4, 5, 6, 8, 9 und 10: ' + 'Sehr langer Titel einer Meldung ' * 6, lines=['tram:9'] * 12, also=['tram:9'] * 6, pins=[{'lat': 52.12, 'lon': 11.62, 'label': 'Hier'}])
        im = Image.open(io.BytesIO(disrimage.render(item, ln, sample=True))).convert('RGB')
        self.assertEqual(im.size, (1280, 720))
        self.assertGreater(min(im.getpixel((640, 716))), 225)                  # a light strip, not the dark bar
        self.assertLess(min(min(im.getpixel((x, 704))) for x in range(1040, 1270)), 170)      # the sources stand there
        self.assertEqual(im.getpixel((1000, 60)), (238, 240, 242))             # the head stays small

    def test_no_bus_through_the_closed_street(self):
        import io
        import disrimage
        from PIL import Image
        way = [[52.10, 11.62], [52.14, 11.62]]
        bus = {'short': 'N3', 'type': 'bus', 'color': '#cc1f2f', 'shapes': [way], 'stops': []}
        tram = {'short': '9', 'type': 'tram', 'color': '#006651', 'shapes': [[[52.10, 11.63], [52.14, 11.63]]], 'stops': []}
        shut = {'S': [[[52.119, 11.62], [52.121, 11.62]]]}

        def count(lines):
            item = it('a', 'x', lines=list(lines), closed=shut)
            im = Image.open(io.BytesIO(disrimage.render(item, lines))).crop((310, 130, 1270, 660))
            return sum(1 for p in im.getdata() if p == (204, 31, 47))
        self.assertEqual(count({'tram:9': tram, 'bus:N3': bus}), 0)
        self.assertGreater(count({'bus:N3': bus}), 100)       # a message about buses only still shows them

    def test_unused_part_is_red(self):
        import io
        import disrimage
        from PIL import Image
        normal = [[[52.10, 11.62], [52.14, 11.62]]]
        way = [[52.115, 11.62], [52.115, 11.626], [52.125, 11.626], [52.125, 11.62]]
        ln = {'tram:9': {'short': '9', 'type': 'tram', 'color': '#006651', 'stops': [],
                         'shapes': [[[52.10, 11.62]] + way + [[52.14, 11.62]]]}}
        item = it('a', 'x', detour={'tram:9': [way]}, pins=[{'lat': 52.12, 'lon': 11.621, 'label': ''}])

        def reds(reg):
            im = Image.open(io.BytesIO(disrimage.render(item, ln, reg))).crop((400, 110, 900, 500))
            return sum(1 for p in im.getdata() if p == disrimage.RED)
        self.assertGreater(reds({'tram:9': normal}), 500)
        self.assertLess(reds({}), 50)


class StopsTest(unittest.TestCase):
    def test_served_and_skipped(self):
        import backend as b
        way = [[52.115, 11.62], [52.115, 11.63], [52.125, 11.63], [52.125, 11.62]]
        reg = [[[52.10, 11.62], [52.14, 11.62]]]
        e = {'stops': {'Alt': [52.12, 11.62], 'Vorher': [52.105, 11.62], 'Neu': [52.12, 11.63]},
             'shapes': {'X': {'ts': 9e9, 'pts': [[52.10, 11.62]] + way + [[52.14, 11.62]],
                              'st': [['Vorher', 52.105, 11.62, 0], ['Neu', 52.12, 11.63, 0], ['Aus', 52.128, 11.62, 1]]},
                        'alt': {'ts': 8e9, 'pts': reg[0], 'st': [['Alt', 52.12, 11.62, 0]]}}}
        served, skipped = b._diversion_stops(e, [way[1:3]], reg, [])
        self.assertEqual([x[0] for x in served], ['Neu'])
        self.assertEqual({x[0] for x in skipped}, {'Alt', 'Aus'})
        self.assertEqual(b._diversion_stops({'shapes': {}}, [way], reg, []), ([], []))
        m = df.message({'kind': 'new', 'item': it('a', 't', served={'tram:9': served}, skipped={'tram:9': skipped})})
        self.assertIn('Neu', str(m['embed']['fields']))

    def test_active_lines_are_looked_at_again(self):
        import backend as b
        from unittest import mock
        with mock.patch.object(b, 'get_line_shapes') as g:
            b._refresh_disrupted_lines([it('a', 't')], 5000)
            self.assertEqual(b._shape_min_ts['tram:9'], 5000)
            b._refresh_disrupted_lines([it('a', 't')], 9000)
            self.assertEqual(b._shape_min_ts['tram:9'], 7800)
            b._refresh_disrupted_lines([], 9100)
            self.assertNotIn('tram:9', b._shape_min_ts)
            self.assertEqual(g.call_count, 3)


if __name__ == '__main__':
    unittest.main()
