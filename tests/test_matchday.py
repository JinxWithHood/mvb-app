"""Letztes Spielergebnis (Blau-Weiß-Design)."""
import unittest

import helpers  # noqa: F401
import matchday

NOW = 1764500000  # 2025-11-30


def m(t1, t2, utc, res=None, done=True, league='2. Fußball-Bundesliga 2025/2026', group='14. Spieltag', short='bl2'):
    return {'leagueShortcut': short, 'team1': {'teamName': t1, 'shortName': t1.split()[-1]}, 'team2': {'teamName': t2, 'shortName': t2.split()[-1]},
            'matchDateTimeUTC': utc, 'matchIsFinished': done, 'leagueName': league, 'group': {'groupName': group},
            'matchResults': res or []}


END = lambda a, b: [{'resultName': 'Halbzeit', 'pointsTeam1': 0, 'pointsTeam2': 0, 'resultOrderID': 1, 'resultTypeID': 1},
                    {'resultName': 'Endergebnis', 'pointsTeam1': a, 'pointsTeam2': b, 'resultOrderID': 2, 'resultTypeID': 2}]


class NextTests(unittest.TestCase):
    def test_next_fixture(self):
        data = [
            m('SC Paderborn 07', '1. FC Magdeburg', '2025-11-29T12:00:00Z', END(1, 3)),
            m('1. FC Magdeburg', 'Karlsruher SC', '2025-12-13T12:30:00Z', done=False, group='16. Spieltag'),
            m('Hertha BSC', '1. FC Magdeburg', '2025-12-06T12:00:00Z', done=False, group='15. Spieltag'),
        ]
        nxt = matchday.pick_next(data, NOW)
        self.assertEqual(nxt['home']['name'], 'Hertha BSC')
        self.assertFalse(nxt['weAreHome'])
        self.assertEqual(nxt['round'], '15. Spieltag')

    def test_get_returns_both(self):
        data = [m('SC Paderborn 07', '1. FC Magdeburg', '2025-11-29T12:00:00Z', END(1, 3)),
                m('Hertha BSC', '1. FC Magdeburg', '2099-12-06T12:00:00Z', done=False)]
        out = matchday.LastMatch(lambda url: data).get()
        self.assertEqual(out['match']['outcome'], 'win')
        self.assertEqual(out['next']['home']['name'], 'Hertha BSC')


class FanCopyTests(unittest.TestCase):
    # real case: a fan copy "bl2h" had Wolfsburg–Magdeburg on Saturday 15:30, the real one is Sunday 13:30
    def test_placeholder_schedule_ignored(self):
        data = [
            m('1. FC Magdeburg', 'Energie Cottbus', '2025-11-29T12:30:00Z', END(2, 1)),
            m('1. FC Magdeburg', 'Energie Cottbus', '2025-11-30T09:30:00Z', done=False, short='bl2h'),   # would look "live"
            m('VfL Wolfsburg', '1. FC Magdeburg', '2025-12-05T14:30:00Z', done=False, short='bl2h'),
            m('VfL Wolfsburg', '1. FC Magdeburg', '2025-12-06T12:30:00Z', done=False, short='bl2'),
            m('VfL Wolfsburg', '1. FC Magdeburg', '2025-12-01T12:00:00Z', done=False, short='dsc'),
        ]
        last, nxt = matchday.pick(data, NOW), matchday.pick_next(data, NOW)
        self.assertFalse(last['live'])
        self.assertEqual(last['outcome'], 'win')
        self.assertEqual(nxt['kickoff'], 1765024200)        # 2025-12-06 12:30 UTC

    def test_cup_league_with_results_counts(self):
        data = [m('1. FC Magdeburg', 'X', '2025-11-29T12:30:00Z', END(1, 0), short='dfbp26'),
                m('Y', '1. FC Magdeburg', '2099-01-01T12:00:00Z', done=False, short='dfbp26')]
        self.assertIsNotNone(matchday.pick_next(data, NOW))


class PickTests(unittest.TestCase):
    def test_latest_finished_away_win(self):
        out = matchday.pick([
            m('1. FC Magdeburg', 'Hertha BSC', '2025-11-22T12:00:00Z', END(1, 1)),
            m('SC Paderborn 07', '1. FC Magdeburg', '2025-11-29T12:00:00Z', END(1, 3)),
            m('1. FC Magdeburg', 'Karlsruher SC', '2025-12-06T12:00:00Z', done=False),     # future
        ], NOW)
        self.assertEqual((out['goalsHome'], out['goalsAway']), (1, 3))
        self.assertFalse(out['weAreHome'])
        self.assertEqual(out['outcome'], 'win')
        self.assertEqual(out['round'], '14. Spieltag')

    def test_other_teams_ignored(self):
        self.assertIsNone(matchday.pick([m('1. FC Magdeburg Frauen', 'X', '2025-11-29T12:00:00Z', END(2, 0))], NOW))

    def test_penalties(self):
        res = END(1, 1) + [{'resultName': 'nach Elfmeterschießen', 'pointsTeam1': 4, 'pointsTeam2': 5, 'resultOrderID': 4, 'resultTypeID': 4}]
        out = matchday.pick([m('1. FC Magdeburg', 'FC Bayern München', '2025-11-29T12:00:00Z', res, league='DFB-Pokal')], NOW)
        self.assertEqual(out['extra'], 'i. E.')
        self.assertEqual(out['outcome'], 'loss')

    def test_live(self):
        out = matchday.pick([m('1. FC Magdeburg', 'Hertha BSC', '2025-11-30T10:00:00Z', END(1, 0), done=False)], NOW)
        self.assertTrue(out['live'])
        self.assertIsNone(out['outcome'])

    def test_cache_and_fallback(self):
        calls = []
        def get(url):
            calls.append(url)
            raise RuntimeError('down')
        lm = matchday.LastMatch(get, load=lambda: {'goalsHome': 2})          # stored by the old version
        self.assertEqual(lm.get(), {'match': {'goalsHome': 2}, 'next': None})
        n = len(calls)
        lm.get()
        self.assertEqual(len(calls), n)          # cached


if __name__ == '__main__':
    unittest.main()
