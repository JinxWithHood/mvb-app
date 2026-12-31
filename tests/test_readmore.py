import unittest
from unittest import mock

import backend as b
import discord_feed as df
import news_api

FULL = ('<p><strong>Linien 3, 9 und 10:</strong>Vom 11.01. bis 07.02.2027 finden in der Hallischen Straße Arbeiten statt. Es gilt folgende Linienführung:</p>'
        '<p><strong>Linie 9:</strong>Verkehrt über Schönebecker Straße.</p><p>Nicht bediente Haltestellen:Am Fuchsberg.</p>')
HOME = ('<article><h2 class="entry-title"><a href="https://mvb-verkehrsmelder.de/2026/12/30/x/">Linien 3, 9 und 10: Umleitung</a></h2>'
        '<span class="kt-post-date">30.12.2026, 15:35 Uhr</span><div class="entry-content">'
        '<p><strong>Linien 3, 9 und 10:</strong>Vom 11.01. bis 07.02.2027 finden in der Hallischen Straße Arbeiten statt. Es gilt folgende Linienführung: '
        '<a class="more-link" href="%s">Weiterlesen</a></p></div></article>')


class R:
    encoding = ''

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


class ReadMore(unittest.TestCase):
    def setUp(self):
        news_api._full_cache.clear()

    def load(self, link='https://mvb-verkehrsmelder.de/2026/12/30/x/#more-1', broken=False):
        asked = []

        def get(url, **k):
            asked.append(url)
            if url.endswith('/x/'):
                if broken:
                    raise OSError('weg')
                return R('<article><div class="entry-content">' + FULL + '</div></article>')
            return R(HOME % link)
        with mock.patch.object(news_api.requests, 'get', get), b.app.test_request_context('/api/disruptions'):
            return news_api.get_disruptions().get_json()[0]['desc'], asked

    def test_follows_the_link(self):
        desc, asked = self.load()
        self.assertIn('Nicht bediente Haltestellen: Am Fuchsberg.', desc)
        self.assertEqual(len(asked), 2)
        self.assertEqual(len(self.load()[1]), 1)       # then from the cache

    def test_page_gone_or_foreign(self):
        self.assertTrue(self.load(broken=True)[0].endswith('Linienführung:'))
        desc, asked = self.load(link='https://evil.example/x/')
        self.assertEqual(len(asked), 1)
        self.assertNotIn('Weiterlesen', desc)

    def test_cut_text_is_no_update(self):
        full = 'Es gilt folgende Linienführung: Linie 9: über Buckau.'
        for a, c in ((full, 'Es gilt folgende Linienführung: Weiterlesen'), ('Es gilt folgende Linienführung: Weiterlesen', full), (full, 'Es gilt folgende Linienführung:')):
            self.assertFalse(df._changed(a, c), (a, c))
        self.assertTrue(df._changed(full, 'Aktualisierung: ' + full))
        self.assertTrue(df._changed(full, full + ' Neu: Linie 3.'))


if __name__ == '__main__':
    unittest.main()
