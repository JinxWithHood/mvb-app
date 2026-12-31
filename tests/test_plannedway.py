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

    def test_new_end_in_a_loop_beside_the_line(self):
        loop = [[52.12, 11.610], [52.1204, 11.6103], [52.1204, 11.6107]]
        g = rs.tram_graph({'tracks': [N, loop], 'generated': 'loop'})
        runs, cut = plannedway.new_end(g, [N], loop[2], [[52.12, 11.620]])
        self.assertEqual(runs, [])
        self.assertLess(rs.dist(cut[0][0], [52.12, 11.610]), 20)            # it leaves at the switch

    def test_unknown_place_gives_nothing(self):
        self.assertEqual(plannedway.plan(self.g, [N], [[52.2, 11.7]], []), [])
        self.assertEqual(plannedway.plan(None, [N], [[52.117, 11.606]], []), [])

    def test_no_turning_on_the_spot(self):
        # the short way joins the normal way against the direction of travel: not possible for a tram
        g = self.g
        w = rs.path_around(g, [52.12, 11.601], [52.12, 11.619], {(u, v) for u, v in g.segs if g.pts[u][0] == g.pts[v][0] == 52.12 and 11.605 <= min(g.pts[u][1], g.pts[v][1]) and max(g.pts[u][1], g.pts[v][1]) <= 11.615}, 8000)
        self.assertIsNone(w)                           # right angles only: nothing to go round

    def test_the_platform_in_the_right_branch(self):
        # the first platform lies in a dead end beside the way: no running in and straight back out
        stub = [[52.117, 11.610], [52.1155, 11.610]]
        g = rs.tram_graph({'tracks': [N, S, stub], 'generated': 'stub'})
        wrong, right = [52.1158, 11.610], [52.117, 11.6095]
        a, c = [52.117, 11.606], [52.117, 11.614]
        self.assertGreater(min(p[0] for r in plannedway.plan(g, [N], [a, wrong, c], []) for p in r), 52.1168)      # never in and straight back out
        runs = plannedway.plan(g, [N], [a, [wrong, right], c], [])
        self.assertGreater(min(p[0] for r in runs for p in r), 52.1168)

    def test_stop_with_two_platforms(self):
        runs = plannedway.plan(self.g, [N], [[52.117, 11.606], [52.117, 11.614]], [])
        got = plannedway.along(runs, [N], {'Platz': [[52.13, 11.61], [52.117, 11.610]], 'Oben': [[52.12, 11.61], [52.117, 11.612]]})
        self.assertEqual([x[0] for x in got], ['Platz'])


class Depot(unittest.TestCase):
    def test_depot_run_is_not_the_way(self):
        import usualway
        depot = [52.05621, 11.67834]
        fork = [52.10, 11.63]
        a, b = [depot, fork, [52.12, 11.60]], [depot, fork, [52.13, 11.66]]
        got = usualway.usual('tram:6', [a, b])
        self.assertEqual(len(got), 1)
        self.assertTrue(all(rs.dist(p, depot) > 4000 for p in got[0]))
        self.assertEqual(usualway.usual('tram:2', [a, b]), [a, b])          # really ends there


if __name__ == '__main__':
    unittest.main()
