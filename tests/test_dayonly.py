import unittest

import discord_feed as df


class DayOnly(unittest.TestCase):
    def test_night_lines_are_left_out(self):
        it = {'title': 'Linien 3, 9, 10, N3, N4, N5 und SEV 40: Umleitung wegen Bauarbeiten',
              'lines': ['tram:3', 'tram:9', 'tram:10', 'bus:N3', 'bus:N4', 'bus:N5', 'line:40'],
              'desc': 'Linien 3, 9, 10, N3, N4, N5 und SEV 40: Vom 11.01. finden Arbeiten statt.\nLinie 9: Verkehrt über Buckau.\n'
                      'Linien N3, N4 und N5: Verkehren über Sternstraße.\nNicht bediente Haltestellen: Nachtstop.\nSchienenersatzverkehr (SEV 40): Verkehrt.'}
        d = df.day_item(it)
        self.assertEqual(d['title'], 'Linien 3, 9, 10 und SEV 40: Umleitung wegen Bauarbeiten')
        self.assertEqual(d['lines'], ['tram:3', 'tram:9', 'tram:10', 'line:40'])
        self.assertEqual(d['desc'], 'Linien 3, 9, 10 und SEV 40: Vom 11.01. finden Arbeiten statt.\nLinie 9: Verkehrt über Buckau.\nSchienenersatzverkehr (SEV 40): Verkehrt.')
        self.assertNotIn('N3', str(df.message({'kind': 'new', 'item': it})))
        self.assertIn('N3', it['title'])               # the app itself keeps everything

    def test_other_titles(self):
        self.assertEqual(df.day_item({'title': 'Linien 72 und N9: Umleitung', 'lines': ['bus:72', 'bus:N9']})['title'], 'Linie 72: Umleitung')
        self.assertIsNone(df.day_item({'title': 'Linie N7: Umleitung', 'lines': ['bus:N7']}))
        same = {'title': 'Linie 2: Unfall', 'lines': ['tram:2'], 'desc': 'x'}
        self.assertIs(df.day_item(same), same)

    def test_no_map_without_a_place(self):
        m = df.message({'kind': 'new', 'item': {'title': 'MVB-App gestört', 'lines': [], 'desc': 'x'}})
        self.assertFalse(m['image'])
        self.assertNotIn('image', m['embed'])


if __name__ == '__main__':
    unittest.main()
