import unittest

import plannedway
import routesnap as rs

# a small track net: normal way west-east through the closed street, a way round in the south
N = [[52.12, 11.600], [52.12, 11.605], [52.12, 11.610], [52.12, 11.615], [52.12, 11.620]]
S = [[52.12, 11.605], [52.117, 11.605], [52.117, 11.610], [52.117, 11.615], [52.12, 11.615]]


class Planned(unittest.TestCase):
    def setUp(self):
        self.g = rs.tram_graph({'tracks': [N, S], 'generated': 'test'})

    def test_way_over_the_named_stops(self):
        closed = [[[52.12, 11.607], [52.12, 11.613]]]
        runs = plannedway.plan(self.g, [N], [[52.117, 11.606], [52.117, 11.614]], closed)
        self.assertEqual(len(runs), 1)
        self.assertLess(rs.dist(runs[0][0], [52.12, 11.605]), 40)
        self.assertLess(rs.dist(runs[0][-1], [52.12, 11.615]), 40)
        self.assertTrue(all(p[0] < 52.1201 for p in runs[0]))

    def test_left_out_stops(self):
        runs = plannedway.plan(self.g, [N], [[52.117, 11.606], [52.117, 11.614]], [])
        got = plannedway.bypassed([N], runs, {'Mitte': [52.12, 11.610], 'Davor': [52.12, 11.601], 'Unten': [52.117, 11.610]})
        self.assertEqual([x[0] for x in got], ['Mitte'])

    def test_new_end(self):
        # other branch: leaves at 11.605, the problem is in the east
        runs, cut = plannedway.new_end(self.g, [N], [52.117, 11.610], [[52.12, 11.620]])
        self.assertLess(rs.dist(runs[0][0], [52.12, 11.605]), 40)
        self.assertLess(rs.dist(runs[0][-1], [52.117, 11.610]), 30)
        self.assertLess(rs.dist(cut[0][-1], [52.12, 11.620]), 30)
        # short turn on the normal way: nothing new, only the rest is left out
        runs, cut = plannedway.new_end(self.g, [N], [52.12, 11.610], [[52.12, 11.620]])
        self.assertEqual(runs, [])
        self.assertLess(rs.dist(cut[0][0], [52.12, 11.610]), 20)
        self.assertEqual(plannedway.new_end(self.g, [N], [52.12, 11.610], []), ([], []))   # side unknown: no guess

    def test_unknown_place_gives_nothing(self):
        self.assertEqual(plannedway.plan(self.g, [N], [[52.2, 11.7]], []), [])
        self.assertEqual(plannedway.plan(None, [N], [[52.117, 11.606]], []), [])


if __name__ == '__main__':
    unittest.main()
