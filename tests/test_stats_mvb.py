import datetime
import unittest
import zoneinfo

import stats


class MvbOnly(unittest.TestCase):
    def test_mvb_line_heuristic(self):
        self.assertTrue(stats.mvb_line('tram:4', '4'))
        self.assertTrue(stats.mvb_line('tram:N7', 'N7'))
        self.assertTrue(stats.mvb_line('bus:73', '73'))
        self.assertTrue(stats.mvb_line('bus:N9', 'N9'))
        self.assertTrue(stats.mvb_line('bus:SEV 4', 'SEV 4'))
        self.assertFalse(stats.mvb_line('bus:613', '613'))
        self.assertFalse(stats.mvb_line('bus:720', '720'))
        self.assertFalse(stats.mvb_line('bus:RUF 12', 'RUF 12'))

    def _run(self, vehicles_a, vehicles_b):
        tz = zoneinfo.ZoneInfo('Europe/Berlin')
        st = stats.Stats(tz)
        t = datetime.datetime(2026, 12, 15, 12, 0, tzinfo=tz).timestamp()
        st.observe(vehicles_a, t)
        st.observe(vehicles_b, t + 60)
        d = datetime.date(2026, 12, 15)
        return {l['short'] for l in st.summary(d, d)['lines']}

    def test_only_mvb_vehicles_count(self):
        a = [{'id': '1', 'type': 'tram', 'short': '9', 'nextStop': 'A', 'delay': 1, 'mvb': True},
             {'id': '2', 'type': 'bus', 'short': '613', 'nextStop': 'A', 'delay': 2, 'mvb': False},
             {'id': '3', 'type': 'bus', 'short': '12', 'nextStop': 'A', 'delay': 0, 'mvb': False},   # 2 digits but other operator
             {'id': '4', 'type': 'bus', 'short': '73', 'nextStop': 'A', 'delay': 0, 'mvb': True},
             {'id': '5', 'type': 'bus', 'short': '720', 'nextStop': 'A', 'delay': 0}]                # no flag: heuristic
        b = [dict(v, nextStop='B') for v in a]
        self.assertEqual(self._run(a, b), {'9', '73'})

    def test_old_data_is_filtered_in_summary(self):
        tz = zoneinfo.ZoneInfo('Europe/Berlin')
        st = stats.Stats(tz)
        t = datetime.datetime(2026, 12, 15, 12, 0, tzinfo=tz).timestamp()
        st._record('bus:613', {'short': '613', 'type': 'bus'}, 3, t)
        st._record('tram:1', {'short': '1', 'type': 'tram'}, 0, t)
        d = datetime.date(2026, 12, 15)
        out = st.summary(d, d)
        self.assertEqual([l['short'] for l in out['lines']], ['1'])
        self.assertEqual(out['total']['n'], 1)


if __name__ == '__main__':
    unittest.main()
