"""Hand-computed examples for offline research, never using private records."""

import unittest
import importlib.util
import math

from scripts.racing_lab import podium, snapshot
from test_predictions import group


class PodiumTests(unittest.TestCase):
    def test_private_sheet_ranks_programs_and_omits_internal_identifiers(self):
        from scripts.racing_lab import sheet

        wins = {k: [0.1, 0.9] for k in sheet.MODELS}
        wins['ready-expanded'] = [0.6, 0.4]
        card = dict(
            key=('2026-01-03', '<city>', '1'),
            programs=['<note>', '7'],
            signature='private-signature',
            scheduled=1770000000,
            win=wins,
        )
        record = dict(
            captured=1760000000,
            issued=1760000100,
            through='2026-01-02',
            models={k: 'private-id' for k in wins},
            races=[card],
        )
        page = sheet.render(record)
        self.assertIn('3/4', page)
        self.assertIn('90,0', page)
        self.assertIn('&lt;note&gt;', page)
        self.assertIn('&lt;city&gt;', page)
        self.assertLess(page.index('scope="row">7'), page.index('scope="row">&lt;note&gt;'))
        self.assertNotIn('<note>', page)
        self.assertNotIn('private-signature', page)
        self.assertNotIn('private-id', page)
        self.assertNotIn('<script', page)

    def test_prospective_scoring_respects_changed_missing_late_and_unsettled_fields(self):
        from hippos_analyst.prediction_features import scheduled_at
        from scripts.racing_lab.prospective import validate, evaluate

        groups = [group(number=str(i)) for i in range(6)]
        start = scheduled_at(groups[0]['race'])
        cards = [
            dict(
                key=g['key'],
                signature=g['signature'],
                scheduled=start,
                programs=['1', '2'],
                win=dict(net=[0.7, 0.3], tree=[0.2, 0.8]),
            )
            for g in groups
        ]
        record = dict(
            captured=start - 1800,
            issued=start - 900,
            through='2026-07-31',
            models=dict(net='x', tree='y'),
            races=cards,
        )
        groups[0]['entries'].reverse()
        groups[1]['signature'] = 'another lineup'
        groups[2]['race']['actualTime'] = '17:48'
        groups[3]['race']['status'] = '0'
        groups[4]['entries'][1].pop('winOdds')
        r = evaluate(record, groups[:-1])
        self.assertEqual(
            r['counts'],
            dict(
                evaluated=2, priced=1, changed=1, missing=1, too_late=1, unsettled_status=1, scheduled_only=2
            ),
        )
        self.assertEqual(r['metrics']['all/net/win']['hits'], 1)
        self.assertEqual(r['metrics']['all/tree/win']['hits'], 0)
        self.assertEqual(r['metrics']['priced/market/win']['n'], 1)
        self.assertNotIn('all/market/win', r['metrics'])
        with self.assertRaisesRegex(ValueError, 'Duplicate result'):
            evaluate(record, groups + [groups[0]])
        with self.assertRaisesRegex(ValueError, 'time'):
            validate(dict(record, issued=start - 1801))
        with self.assertRaisesRegex(ValueError, 'cutoff'):
            validate(dict(record, issued=start - 300))
        with self.assertRaisesRegex(ValueError, 'cutoff'):
            validate(dict(record, races=cards + [cards[0]]))
        cards[0]['win']['net'] = [0.8, 0.4]
        with self.assertRaisesRegex(ValueError, 'probabilities'):
            validate(record)

    def test_strict_real_podium(self):
        rows = [{'placing': p} for p in ('4', '1', '3', '2', '0')]
        self.assertEqual(podium.finish(rows), (1, 3, 2))
        rows[3]['placing'] = '2='
        self.assertIsNone(podium.finish(rows))
        rows[3]['placing'] = '2'
        rows[0]['placing'] = '3'
        self.assertIsNone(podium.finish(rows))
        rows[0]['disqualifiedCode'] = 'hlo'
        self.assertEqual(podium.finish(rows), (1, 3, 2))
        rows[1]['absent'] = True
        self.assertIsNone(podium.finish(rows))

    def test_order_and_set_and_reverse_question(self):
        # Tip 0 finishes third, the winner 3 was not tipped among the top three.
        m = podium.measure([0.4, 0.3, 0.2, 0.1], (3, 1, 0))
        self.assertEqual(m['pick_places'], 1)
        self.assertEqual(m['winner_covered'], 0)
        self.assertEqual(m['overlap'], 2)
        self.assertEqual(m['set'], 0)
        self.assertEqual(m['order'], 0)
        m = podium.measure([0.4, 0.3, 0.2, 0.1], (1, 2, 0))
        self.assertEqual((m['set'], m['order'], m['overlap']), (1, 0, 3))

    def test_tied_prices_get_fractional_credit_including_boundary(self):
        m = podium.measure([0.35, 0.35, 0.15, 0.15], (0, 1, 3))
        self.assertEqual((m['win'], m['set'], m['order'], m['overlap']), (0.5, 0.5, 0.25, 2.5))
        m = podium.measure([0.25] * 4, (1, 0, 2))
        self.assertEqual(m['pick_places'], 0.75)
        self.assertEqual(m['set'], 0.25)
        self.assertAlmostEqual(m['order'], 1 / 24)
        self.assertAlmostEqual(m['overlap'], 2.25)


class MinimizeTests(unittest.TestCase):
    def test_numeric_split_and_exact_program_only(self):
        runners = [
            {'horseName': 'Test Name', 'programNumber': '5'},
            {'horseName': 'Test', 'programNumber': '1'},
        ]
        self.assertEqual(
            snapshot.split_marks('13,5/Test Name 15,0 16,0/Test 16,5', runners),
            [[73.5, '5'], [75, None], [76, '1'], [76.5, None]],
        )
        self.assertEqual(snapshot.split_marks('16,0/Test Name* 16,5', runners), [[76, None], [76.5, None]])
        runners[1]['absent'] = True
        self.assertEqual(snapshot.split_marks('16,0/Test 16,5', runners), [[76, None], [76.5, None]])
        self.assertEqual(snapshot.split_marks('15,2/Test 40 m 16,0', runners)[0][1], None)
        self.assertEqual(snapshot.split_marks('15,0 secret 16,0', runners), [])


@unittest.skipUnless(importlib.util.find_spec('numpy'), 'Optional local ML environment required')
class FeatureTests(unittest.TestCase):
    def test_expired_price_observations_cannot_leave_false_signal(self):
        from scripts.racing_lab.connections import Recent

        window = Recent(days=7)
        for day, p in enumerate((0.1, 0.2, 0.3), 1):
            window.add((day, 0, 0, p, 0, 0, 0, p))
        window.add((4, 1, 1, 1.0, 0, 0, 0, None))
        record = window.trim(11)
        self.assertEqual((record.n, record.books), (1, 0))
        self.assertEqual(record.surprise, 0.0)
        self.assertEqual(record.rates()[-1], 0.0)
        self.assertEqual(window.trim(12).strength, 0.0)
        window.add((12, 0, 0, 0.2, 0, 0, 0, 0.4))
        self.assertEqual(window.stats.rates()[-1], -0.4 / 11)

    def test_meeting_adjustment_needs_only_previous_hippos_reports(self):
        import numpy as np
        from types import SimpleNamespace
        from scripts.racing_lab.track_speed import estimate, meeting_weather

        rows = [
            dict(race=dict(temperature="-7", trackCondition="RASKAS_TALVIRATA")),
            dict(race=dict(temperature=8, trackCondition="HYVA")),
            dict(race=dict(temperature=19, trackCondition="HYVA"), unlabelled=True),
        ]
        days = ['2025-01-02', '2025-02-14', '2025-04-04']
        data = SimpleNamespace(
            aligned=lambda source: rows,
            days=days,
            races=[dict(key=(d, 'A', 1)) for d in days],
            base=np.zeros((6, 44)),
            starts=np.arange(0, 7, 2),
            ids=np.repeat(np.arange(3), 2),
            load=lambda k: np.full((6, 8), 85.0),
            label=lambda k: np.zeros(6),
        )
        data.base[:, 16:18] = (81.0, 3.0)
        reports = meeting_weather(data, None)
        np.testing.assert_equal(reports['track_t'], [-7.0, 8.0, np.nan])
        np.testing.assert_equal(reports['heavy'], [1, 0, np.nan])
        np.testing.assert_equal(reports['winter'], [1, 0, np.nan])
        external = {
            p + '_' + k: np.arange(3.0)
            for p in ('measured', 'forecast')
            for k in ('t', 'r', 'w', '6h', 'thaw', 'km')
        }
        km, options = estimate(data, dict(reports, **external))
        simple, chosen = estimate(data, reports, meeting_only=True)
        np.testing.assert_equal(km, simple)
        self.assertEqual(list(dict(chosen)), ['meeting'])
        np.testing.assert_equal(dict(chosen)['meeting'], dict(options)['meeting'])

    def test_blind_card_retains_declarations_and_excludes_all_result_channels(self):
        from scripts.racing_lab.asof import open_race
        from scripts.racing_lab.dataset import preview

        original = self.race()
        original['race'].update(temperature=15, trackCondition='HYVA', actualTime='18:02', ceiling=15000)
        race, entries = open_race(original)
        self.assertTrue(preview(dict(original, race=race, entries=entries), race['date'], 1))
        self.assertEqual(race['ceiling'], 15000)
        self.assertEqual(race['marks'], [])
        self.assertFalse({'actualTime', 'trackCondition', 'temperature'}.intersection(race))
        self.assertEqual(entries[1]['driverId'], original['entries'][1]['driverId'])
        self.assertFalse(
            {'winOdds', 'kilometerTime', 'price', 'placing', 'gallop', 'shoesFront', 'born'}.intersection(
                entries[1]
            )
        )
        self.assertEqual(original['race']['status'], '2')

    def test_weather_rebuild_refuses_to_reuse_a_stale_feature_table(self):
        import numpy as np
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from scripts.racing_lab.track_speed import run, TIMES

        n = 4
        parts = dict(sequence=np.zeros((n, 20)), history=np.full((n, 12), -1, dtype=int))
        w = {k: np.zeros(2) for k in ('heavy', 'winter', 'track_t', 'measured_km')}
        w.update(
            {
                p + '_' + k: np.zeros(2)
                for p in ('measured', 'forecast')
                for k in ('t', 'r', 'w', '6h', 'thaw')
            }
        )
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            parts['time_raw'] = np.full((n, len(TIMES)), 999.0)
            (path / 'time_raw.npy').touch()
            data = SimpleNamespace(
                races=[{'key': ('2021-01-01', 'A', '1')}, {'key': ('2021-01-02', 'A', '1')}],
                days=['2021-01-01', '2021-01-02'],
                starts=np.array([0, 2, 4]),
                ids=np.repeat([0, 1], 2),
                base=np.ones((n, 44)),
                load=parts.__getitem__,
                label=lambda k: np.zeros(n),
                folder=path,
            )
            with self.assertRaisesRegex(ValueError, 'Stale time_raw'):
                run(data, w, data)

    def test_feature_batches_preserve_missing_values_and_publish_only_complete_blocks(self):
        import numpy as np
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from scripts.racing_lab.blocks import Blocks

        with TemporaryDirectory() as tmp:
            data = SimpleNamespace(folder=Path(tmp), ids=[0, 0, 1], info={'source': 1})
            sink = Blocks(data, {'a': ['t', 'v']}, bounded=True)
            sink.append('a', [1, 2])
            sink.flush('a')
            sink.append('a', [np.nan, 3])
            with self.assertRaises(ValueError):
                sink.save()
            self.assertFalse((data.folder / 'a.columns.json').exists())
            sink.append('a', [4, -999])
            sink.save()
            self.assertTrue((data.folder / 'a.columns.json').exists())
            np.testing.assert_equal(
                np.load(data.folder / 'a.npy', allow_pickle=False), [[1, 2], [np.nan, 3], [4, -999]]
            )
            with self.assertRaises(FileExistsError):
                Blocks(data, {'a': ['first']}, bounded=True)
            del sink
            damaged = Blocks(data, {'b': ['t']}, bounded=True)
            damaged.append('b', [2])
            damaged.flush('b')
            with (data.folder / 'b.npy').open('ab') as out:
                out.write(b'bad')
            damaged.append('b', [4])
            with self.assertRaisesRegex(ValueError, 'size changed'):
                damaged.flush('b')
            self.assertFalse((data.folder / 'b.columns.json').exists())

    @unittest.skipUnless(importlib.util.find_spec('lightgbm'), 'Optional local tree experiments')
    def test_bounded_tree_training_preserves_columns_order_and_grouped_scores(self):
        import numpy as np
        from scripts.racing_lab.models import TrainingColumns, fit

        rng = np.random.default_rng(42)
        matrix = rng.normal(size=(2020, 64)).astype('f')
        matrix[::5, 1] = np.nan
        selected = np.flatnonzero(np.arange(2000) % 5 != 0)

        def inputs():
            return [matrix[:, :2], matrix[:, 2:]]

        batch = TrainingColumns(inputs, selected)
        x = matrix[selected]
        y = 1 + np.argsort(np.argsort(x[:, -1].reshape(-1, 4), axis=1), axis=1).ravel()

        def train(x_train, test):
            return fit(x_train, y, np.arange(len(y)) // 4, test, 'lgb_pl', 5, 4, 42, 'CPU', 0.1, 4)

        dense = train(x, matrix[-20:])
        self.assertGreater(float(np.std(dense)), 0.0)
        np.testing.assert_allclose(
            train(batch, TrainingColumns(inputs, np.arange(2000, 2020))), dense, atol=1.0e-7
        )

    def test_selected_columns_cannot_be_used_before_selection_or_after_missing_labels(self):
        from types import SimpleNamespace
        from scripts.racing_lab.models import check_origin

        data = SimpleNamespace(cut={'2022': 10, '2026': 20}.get, info={'captured': 123, 'before': '2026'})
        check_origin(data, ['base'], 9)
        check_origin(data, ['base', 'essential'], 10)
        check_origin(data, ['additional'], 20)
        for blocks, start in [(['essential'], 9), (['additional'], 1), (['base'], 21), (['base', 'base'], 5)]:
            with self.assertRaises(ValueError):
                check_origin(data, blocks, start)

    def test_refresh_waits_for_a_complete_day_and_counts_only_new_results(self):
        from scripts.racing_lab.cadence import milestones

        self.assertEqual(list(milestones(['a', 'a', 'a', 'b', 'c', 'd', 'd'], 2)), ['b', 'd'])
        self.assertEqual(list(milestones(['a', 'a', 'a'], 2)), [])
        with self.assertRaises(ValueError):
            list(milestones(['b', 'a'], 2))

    def test_supplementary_history_keeps_other_codes_in_separate_channels(self):
        from scripts.racing_lab.experience import sources

        self.assertEqual(
            sources(('SUOMENHEVOSET', False)), [('KYLMAVERISET', False), ('SUOMENHEVOSET', True)]
        )
        self.assertEqual(sources(('LAMMINVERISET', True)), [None, ('LAMMINVERISET', False)])
        self.assertEqual(sources(('A_PONIT', False)), [None, ('A_PONIT', True)])
        self.assertNotIn(('A_PONIT', False), sources(('B_PONIT', False)))

    def test_connections_only_learn_after_a_complete_day(self):
        import numpy as np
        from scripts.racing_lab.ratings import Ratings

        # Same two horses twice with the same driver on horse 1.
        ids = np.array([[1, 1, 0], [2, 2, 1]] * 2)
        state = Ratings(ids.max(axis=0))
        day = np.full(4, 1)
        first = state.daily(
            day,
            ids,
            np.array([0, 2]),
            np.zeros(4),
            np.zeros(4),
            np.array([[1.0, 1.0], [-1.0, -1.0], [1.0, 1.0], [-1.0, -1.0]]),
        )
        np.testing.assert_equal(first[0], first[2])
        second = state.daily(
            day + 1, ids, np.array([0, 2]), np.zeros(4), np.zeros(4), np.full((4, 2), np.nan)
        )
        self.assertGreater(second[0, 0], second[1, 0])
        self.assertGreater(second[0, 1], second[1, 1])
        self.assertEqual(second[0, 2], 0.0)  # unknown trainer
        with self.assertRaises(ValueError):
            state.daily(day, ids, np.array([0, 2]), np.zeros(4), np.zeros(4), np.ones((4, 2)))

    def test_field_margin_ignores_missing_and_splits_rank_ties(self):
        import numpy as np
        from scripts.racing_lab.matchups import relative

        a = relative([[[2.0, np.nan], [2.0, 4.0], [0.0, np.nan]]])
        np.testing.assert_allclose(a[0, :, 0, 0], [0.75, 0.75, 0])
        np.testing.assert_allclose(a[0, :, 0, 2], [0, 0, -2])
        self.assertTrue(np.isnan(a[0, :, 1, :]).all())

    @staticmethod
    def race():
        import numpy as np

        sample = group()
        sample['race'].update(
            firstPrice=1500, latitude=61, longitude=25, marks=[[74, '1'], [75, None], [76, None]]
        )
        sample['starters'] = sample['entries']
        sample['x'] = np.zeros((2, 44))
        for e in sample['starters']:
            e.update(born=2020, sire=45, dam=78, female=0, shoesFront='K', totalTime='2.44.0')
        return sample

    def test_ranking_cohort_softmax_and_clean_target(self):
        import numpy as np
        from scripts.racing_lab.models import softmax, targets
        from types import SimpleNamespace

        scores = softmax(np.array([1000, 1000, 0, math.log(2), 0]), [2, 3])
        np.testing.assert_allclose(scores, [0.5, 0.5, 0.25, 0.5, 0.25])
        data = SimpleNamespace(
            starts=np.array([0, 2, 5]),
            ids=np.array([0, 0, 1, 1, 1]),
            label=lambda name: np.array(
                {
                    'gallop': [1, 0, 0, 0, 0],
                    'win': [1, 0, 0, 1, 0],
                    'dq': [0, 0, 1, 0, 0],
                    'nonfinish': [0] * 5,
                }[name]
            ),
        )
        self.assertEqual(targets(data, 'clean').tolist(), [-1, -1, -1, 1, 0])

    def test_current_outcomes_have_no_effect_but_past_outcomes_do(self):
        import numpy as np
        from scripts.racing_lab import connections as c, sport as s

        columns = c.COLUMNS | s.COLUMNS

        class Sink:
            def __init__(self):
                self.rows = {key: [] for key in columns}

            def append(self, name, row):
                self.rows[name].append(dict(zip(columns[name], row, strict=True)))

        def inputs(history, day):
            sink = Sink()
            for model in history:
                model.inputs(self.race(), day, sink)
            return sink.rows

        def pair(race):
            prior = [s.Sport(), c.Connections()]
            sink = Sink()
            for model in prior:
                model.inputs(race, 1, sink)
            prior[0].observe(race, 1, 0)
            prior[1].observe(race, 1)
            return sink.rows, inputs(prior, 2)

        a, b = pair(self.race())
        modified = self.race()
        modified['starters'][1].update(
            gallop=True,
            disqualifiedCode='hpl',
            winOdds='100',
            price=0,
            kilometerTime='1.02.0',
            shoesFront='E',
        )
        modified['race'].update(
            marks=[[75, '2'], [76, None]], trackCondition='RASKAS_TALVIRATA', temperature=-20
        )
        new, after = pair(modified)
        for key in columns:
            np.testing.assert_equal(a[key], new[key], err_msg=key)
        self.assertEqual(b['speed'][1]['raw_last'], 77.8)
        self.assertTrue(math.isnan(after['speed'][1]['raw_last']))
        self.assertGreater(after['risk'][1]['driver_dq'], b['risk'][1]['driver_dq'])
        self.assertGreater(after['pace'][1]['last_front'], b['pace'][1]['last_front'])
        self.assertGreater(after['family'][0]['sire_other_dq'], b['family'][0]['sire_other_dq'])
        self.assertEqual(after['family'][1]['sire_other_dq'], b['family'][1]['sire_other_dq'])
        self.assertEqual(after['family'][1]['sire_other_starts'], 1)
        self.assertTrue(math.isnan(after['family'][1]['dam_own_win']))
        self.assertEqual(after['risk'][1]['driver30_n'], 1)

    def test_rolling_window_is_inclusive_and_expires_old_rows(self):
        from scripts.racing_lab.connections import Recent

        window = Recent(days=30)
        window.add((10, 1, 1, 1, 0, 0, 0, 0.4))
        window.add((30, 0, 1, 0.6, 1, 0, 0, 0.2))
        self.assertEqual(window.trim(40).n, 2)
        self.assertEqual(window.trim(41).n, 1)
        self.assertEqual(window.stats.wins, 0)
        self.assertAlmostEqual(window.stats.surprise, -0.2)
        self.assertEqual(window.trim(61).n, 0)

    def test_slow_pony_time_requires_matching_total_time_and_valid_result(self):
        from scripts.racing_lab.clocking import measured

        e = dict(placing='2', distance='1600', kilometerTime='3.10.0', totalTime='5.04.0')
        r = dict(startType='PONI')
        self.assertEqual(measured(r, e), 190.0)
        self.assertIsNone(measured(dict(startType='TOTO'), e))
        self.assertIsNone(measured(r, dict(e, totalTime='3.04.0')))
        self.assertIsNone(measured(r, dict(e, disqualifiedCode='hlo')))

    def test_competing_times_are_reproducible_when_later_dates_are_added(self):
        from types import SimpleNamespace
        import numpy as np
        from scripts.racing_lab.clocking import simulate

        def run(sizes):
            m = sum(sizes)
            info = SimpleNamespace(
                base=np.zeros((m, 44)),
                ids=np.arange(m),
                sizes=np.array(sizes),
                starts=np.r_[0, np.cumsum(sizes)],
                load=lambda _: np.full((m, 3), 0.15),
            )
            return simulate(info, np.full((m, 16), 5.0))

        small = run([3, 5, 4])
        later = run([3, 5, 4, 3, 5, 4])
        np.testing.assert_equal(small, later[:12])
        np.testing.assert_allclose(np.add.reduceat(small[:, 0], [0, 3, 8]), 1, atol=1e-6)

    def test_prior_residuals_never_include_current_day(self):
        from scripts.racing_lab.feedback import FIELDS, Residuals
        import numpy as np

        state = Residuals()
        error = np.full(len(FIELDS), 0.5)
        error[1] = np.nan
        state.observe(21, error)
        with self.assertRaises(ValueError):
            state.inputs(21)
        self.assertEqual(state.inputs(22)[2], 0.0)
        self.assertGreater(state.inputs(22)[1], state.inputs(120)[1])

    def test_grouped_loss_matches_discounted_conditional_likelihood(self):
        from scripts.racing_lab.models import grouped_loss
        import numpy as np

        y = np.array([1.0, 2.0, 4.0, 3.0, 1.0, 0.0])
        pred = np.array([0.5, 0.1, -0.3, 0.7, 0.5, 0.4])
        objective = grouped_loss(y, np.array([4, 2]), True)
        g, h = objective(pred, None)
        self.assertTrue(np.all(h > 0))

        def loss(z):
            def term(score, idx):
                return np.log(np.exp(score).sum()) - score[idx]

            return (
                term(z[:4], 0) + 0.45 * term(0.78 * z[1:4], 0) + 0.3 * term(0.65 * z[2:4], 1) + term(z[4:], 0)
            )

        step = 1e-6
        numeric = [(loss(pred + d * step) - loss(pred - d * step)) / (2 * step) for d in np.eye(len(y))]
        np.testing.assert_allclose(g, numeric, atol=1e-8)

    def test_same_meeting_filter_is_by_timestamp_and_site_not_array_order(self):
        from hippos_analyst.prediction_features import scheduled_at
        from scripts.racing_lab.conditions import prior_results

        target = self.race()
        target['race']['before'] = {'same': True}
        cutoff = scheduled_at(target['race']) - 300

        def other(number, diff, site='H'):
            earlier = self.race()
            earlier['key'] = (target['key'][0], site, str(number))
            earlier['race'].update(plannedTime='17:30', result_seen=cutoff + diff)
            return earlier

        valid = other(2, 0)
        self.assertEqual(prior_results(target, [other(3, 1), other(4, -180, 'M'), valid, target]), [valid])
        target['race']['before']['same'] = False
        self.assertEqual(prior_results(target, [valid]), [])

    def test_weather_hours_and_no_observed_weather_on_current_runner(self):
        from datetime import datetime, timezone
        import numpy as np
        from scripts.racing_lab.observations import slots, historical

        race = dict(date='2025-07-01', plannedTime='17:57', actualTime='18:06')
        planned, actual, used, lag = slots(race)
        self.assertEqual(planned, datetime(2025, 7, 1, 15, tzinfo=timezone.utc).timestamp())
        self.assertEqual(actual, planned + 3600)
        self.assertTrue(used)
        self.assertEqual(lag, planned - 3 * 3600)
        self.assertEqual(slots(dict(race, actualTime='05:00'))[:3], (planned, planned, False))
        prior = [(0.8, 0, 0, 1, [4, 0, 3], [6, 1, 4], 5, 'RASKAS_KESARATA')]
        fresh = historical(prior, [4.0, 0.4, 8.0], None)
        self.assertEqual(fresh['expected_matched'][6], 0)
        self.assertEqual(fresh['equal_history'][6], 1)
        self.assertTrue(np.isnan(fresh['nowcast']).all())
        prior[0][5][1] = np.nan
        fresh = historical(prior, [4.0, 0, 8.0], None)
        self.assertEqual(fresh['measured_history'][6], 0)
        self.assertEqual(fresh['measured_history'][0], 1)
        self.assertEqual(fresh['equal_history'][0], 0)
        self.assertEqual(fresh['expected_matched'][0], 0)

    def test_station_observations_keep_missing_and_zero_distinct(self):
        import gzip
        import json
        import tempfile
        from pathlib import Path
        from scripts.racing_lab.observations import Stations
        from scripts.racing_lab.stations import parse

        body = b"""<a xmlns:gml="http://www.opengis.net/gml/3.2">
        <Point gml:id="point-1"><pos>61 25</pos></Point>
        <Point gml:id="point-2"><pos>61.1 25</pos></Point>
        <MultiPointCoverage><field name="WS_PT1H_AVG"/><field name="PRA_PT1H_ACC"/>
        <field name="TA_PT1H_AVG"/><field name="RH_PT1H_AVG"/>
        <positions>61 25 7200
        61.1 25 7200</positions>
        <doubleOrNilReasonTupleList>NaN -1 0 78
        5 1 4 82</doubleOrNilReasonTupleList></MultiPointCoverage></a>"""
        parsed = parse(body)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with gzip.open(folder / 'hourly-2025-03-0.json.gz', 'wt') as out:
                json.dump(parsed, out)
            stations = Stations(folder, '2025-03')
            x, d = stations.closest((61, 25), 7200)
            self.assertEqual(x, [0, 0, 18])
            self.assertEqual(d[:2], [0.0, 0.0])
            self.assertTrue(10 < d[2] < 12)
            self.assertIsNone(stations.closest((59, 30), 7200)[0])
            self.assertIsNone(stations.closest((61, 25), 3600)[0])
        with self.assertRaises(ValueError):
            parse(b'<!DOCTYPE test>' + body)

    def test_non_interchangeable_histories_and_removing_market_inputs(self):
        import numpy as np
        from scripts.racing_lab import models, strength

        class Capture:
            def __init__(self):
                self.values = {name: [] for name in strength.COLUMNS}

            def append(self, name, row):
                self.values[name].append(row)

        def example(price):
            prior, current = self.race(), self.race()
            prior['starters'][0]['winOdds'] = price
            book = strength.FormBook()
            prior['race']['eventType'] = 'SUOMENHEVOSET'
            book.observe(prior, 10)
            current['race']['eventType'] = 'KYLMAVERISET'
            sink = Capture()
            book.inputs(current, 20, sink)
            self.assertEqual(sink.values['bridge'][0][:2], [1, 10])
            self.assertEqual(sink.values['transfer'][0][0], 0)
            self.assertTrue(math.isnan(sink.values['ability'][0][1]))
            current['race']['eventType'] = 'SUOMENHEVOSET'
            current['race']['monte'] = True
            book.inputs(current, 20, sink)
            self.assertEqual(sink.values['transfer'][2][0], 1)
            current['race']['monte'] = False
            book.inputs(current, 20, sink)
            return sink.values

        a, b = example(1.2), example(8.0)
        self.assertNotEqual(a['ability'][-1][0], b['ability'][-1][0])
        for k, cols in strength.COLUMNS.items():
            kept = models.without_prices(k, cols)
            np.testing.assert_equal(np.array(a[k])[:, kept], np.array(b[k])[:, kept])

    def test_feature_loader_rejects_outcomes_and_event_memory(self):
        from scripts.racing_lab.models import matrix

        for key in ('labels', 'archive', 'sequence', 'history', '../result'):
            with self.assertRaises(ValueError):
                matrix(None, [key])


@unittest.skipUnless(importlib.util.find_spec('scipy'), 'Optional local ML environment required')
class ScoringTests(unittest.TestCase):
    def test_market_cutoff_uses_earlier_start_and_all_three_observations(self):
        from scripts.racing_lab.timing import stamps

        r = {'date': '2024-12-10', 'plannedTime': '18:00', 'actualTime': '17:59', 'startType': 'TOTO'}
        scheduled, actual = stamps(r)[:2]
        self.assertEqual(scheduled - actual, 60)
        before = dict(field_at=actual - 300, meeting_at=actual - 1800, card_at=actual - 900, same=True)
        self.assertTrue(stamps(dict(r, before=before))[7])
        # Five minutes before schedule can be less than five minutes before the start.
        for key in ('field_at', 'meeting_at', 'card_at'):
            later = {**before, key: scheduled - 300}
            self.assertFalse(stamps(dict(r, before=later))[7])
        for raw in ('00:00', '', None, '15:59'):
            stamps_for_day = stamps(dict(r, before=before, actualTime=raw))
            self.assertIsNone(stamps_for_day[1])
            self.assertFalse(stamps_for_day[7])

    def test_distillation_excludes_warmup_and_forecasts_beyond_training(self):
        import json
        import numpy as np
        from pathlib import Path
        from types import SimpleNamespace
        from tempfile import TemporaryDirectory
        from bisect import bisect_left
        from scripts.racing_lab.guidance import targets

        dates = ['2010'] * 500 + ['2011', '2012', '2013', '2014', '2015']
        spec = dict(
            previous={'2011': {'net': ['early']}, '2013': {'net': ['later']}},
            protocol={'dates': ['2013', '2015', '2016'], 'test': {'net': ['unavailable']}},
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = SimpleNamespace(
                days=dates,
                cut=lambda s: bisect_left(dates, s),
                sizes=np.full(len(dates), 2),
                ids=np.repeat(np.arange(len(dates)), 2),
                starts=np.arange(len(dates) + 1) * 2,
                races=[{}] * len(dates),
                info={'source': 42, 'before': '2015'},
                folder=root / 'input',
            )

            def write(stem, year, start):
                record = dict(first=start, last=start + 2, config=dict(source=42, start=year))
                (root / (stem + '.json')).write_text(json.dumps(record))

            write('early', '2011', 500)
            write('later', '2013', 502)
            np.save(root / 'early.npy', np.zeros(4))
            np.save(root / 'later.npy', np.log([0.9, 0.1, 0.3, 0.7]))
            before = targets(data, '2014', spec)
            self.assertEqual(len(before), 1006)
            np.testing.assert_array_equal(before[:1000], 0.0)
            np.testing.assert_allclose(before[1000:], [0.5, 0.5, 0.5, 0.5, 0.9, 0.1])
            np.save(root / 'later.npy', np.log([0.9, 0.1, 0.7, 0.3]))
            np.testing.assert_array_equal(before, targets(data, '2014', spec))
            write('later', '2014', 502)
            with self.assertRaisesRegex(ValueError, 'origin'):
                targets(data, '2014', spec)

    def test_seed_average_is_distinct_from_averaging_scores(self):
        import numpy as np
        from types import SimpleNamespace
        from scripts.racing_lab.scoring import Period
        from scripts.racing_lab.stability import repeat

        p = SimpleNamespace(
            sizes=np.array([2, 2]),
            winner=np.array([True, False, False, True]),
            paired=np.array([True, False]),
        )
        p.evaluate = lambda scores: Period.evaluate(p, scores)
        trials = [np.array([3, 0, 1, 0]), np.array([0, 2, 0, 2])]
        result = repeat(p, trials)
        self.assertEqual(result['hits'], [1.0, 1.0])
        self.assertEqual(result['priced'], [1.0, 0.0])
        self.assertEqual(result['averaged_scores']['hits'], 2.0)

    def test_seed_check_rejects_leaked_periods_and_unrelated_changes(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        import json
        from scripts.racing_lab.stability import control

        dates = SimpleNamespace(cut={'2022': 0, '2025': 3, '2027': 6}.get)
        period = SimpleNamespace(first=3, last=6, read=lambda _: 42, data=dates)
        with TemporaryDirectory() as folder:
            root = Path(folder)
            ref = dict(seed=42, depth=6, start='2022', end='2025')
            (root / 'reference.json').write_text(json.dumps(dict(config=ref)))

            def check(first=3, depth=6, metrics=None):
                cfg = dict(ref, seed=12, depth=depth, start='2025', end='2027')
                (root / 'model.json').write_text(
                    json.dumps(dict(config=cfg, first=first, last=6, metrics=metrics))
                )
                return control(period, root, 'model', 'reference', 12)

            self.assertEqual(check(), 42)
            for args in [dict(first=4), dict(depth=5), dict(metrics={'hit': 0.4})]:
                with self.assertRaises(ValueError):
                    check(**args)

    def test_corrected_favourite_gaps_only_count_distinct_single_picks(self):
        import numpy as np
        from types import SimpleNamespace
        from scripts.racing_lab.comparisons import changed_favourites

        p = SimpleNamespace(
            sizes=np.array([3] * 6),
            ids=np.repeat(np.arange(6), 3),
            starts=np.arange(0, 18, 3),
            paired=np.ones(6, bool),
            market=np.array(
                [
                    [0.4, 0.39, 0.21],
                    [0.6, 0.3, 0.1],
                    [0.5, 0.25, 0.25],
                    [0.45, 0.45, 0.1],
                    [0.6, 0.3, 0.1],
                    [0.5, 0.44, 0.06],
                ]
            ).ravel(),
            winner=(np.arange(18) % 3 == 1),
        )
        logits = np.array([[0, 1, 0], [0, 1, 0], [1, 0, 0], [0, 0, 1], [0, 1, 1], [0, 1, 0]]).ravel()
        result = changed_favourites(p, logits, np.array([1, 1, 1, 1, 1, 0], bool))
        self.assertEqual(result['close'], dict(n=1, alternative=1, favourite=0))
        self.assertEqual(result['wide'], dict(n=1, alternative=1, favourite=0))
        self.assertEqual(result['medium']['n'], 0)
        self.assertEqual(sum(r['n'] for r in result.values()), 2)

    def test_seed_controls_use_one_paired_observation_per_race(self):
        import numpy as np
        from types import SimpleNamespace
        from scripts.racing_lab.removals import effect, jobs

        period = SimpleNamespace(
            days=np.array(['a', 'a', 'b', 'c']), paired=np.array([True, False, True, True])
        )

        def sample(x):
            return dict(hit=np.array(x), loss=1.0 - np.array(x))

        original = {2: sample([1, 1, 1, 0]), 3: sample([1, 0, 0, 1])}
        reduced = {2: sample([1, 0, 1, 1]), 3: sample([0, 0, 0, 1])}
        report = effect(period, original, reduced)
        self.assertEqual(report['all']['n'], 4)
        self.assertEqual(report['all']['hit']['days'], 3)
        self.assertEqual(report['all']['gains'], [0.0, 1.0])
        self.assertAlmostEqual(report['all']['hit']['mean'], 0.125)
        self.assertAlmostEqual(report['all']['loss']['mean'], -0.125)
        self.assertEqual(report['priced']['gains'], [-1.0, 1.0])
        with self.assertRaisesRegex(ValueError, 'seeds'):
            effect(period, original, {3: reduced[3]})
        for job in jobs():
            self.assertEqual((job['start'], job['end']), ('2022', '2025'))
            self.assertFalse(job['save'])

    def test_conflicting_pick_gaps_partition_only_the_disagreements(self):
        import numpy as np
        from types import SimpleNamespace
        from scripts.racing_lab.comparisons import reason_groups

        p = SimpleNamespace(
            starts=np.arange(0, 12, 3),
            sizes=np.full(4, 3),
            ids=np.repeat(np.arange(4), 3),
            rows=slice(12),
            data=SimpleNamespace(base=np.zeros((12, 44))),
            winner=np.tile([True, False, False], 4),
            paired=np.ones(4, bool),
            label=lambda _: np.zeros(12),
            market=np.array([[0.4, 0.41, 0.19], [0.15, 0.75, 0.1], [0.5, 0.4, 0.1], [0.4, 0.4, 0.2]]).ravel(),
        )
        scores = np.log(np.tile([0.41, 0.38, 0.21], 4))
        result = reason_groups(p, scores, np.zeros(12))
        groups = result['subsets']
        self.assertEqual(groups['disagree']['n'], 2)
        self.assertEqual(groups['market_gap_0']['n'], 1)
        self.assertEqual(groups['market_gap_20']['n'], 1)
        self.assertEqual(groups['model_gap_2']['n'], 2)
        self.assertEqual(result['tied'], 1)

    def test_selected_training_plan_and_calibration_boundary(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from types import SimpleNamespace
        from scripts.racing_lab import recipe
        from scripts.racing_lab.models import check_origin

        selected = recipe.plans('capture', '2026-12-21', '2027')
        portable = recipe.plans('capture', '2026-12-21', '2027', six_cpu=True)
        self.assertEqual(portable['groups'], {'net': selected['groups']['net'][:1]})
        self.assertEqual(
            portable['nets'],
            [dict(selected['nets'][0], device='cpu', compact=True, micro_batch=32, skip_padding=True)],
        )
        self.assertNotIn('trees', portable)
        for jobs in [selected['nets'], selected['trees']]:
            for job in jobs:
                self.assertTrue(job['blind'] and job['save'])
                self.assertEqual((job['start'], job['end']), ('2026-12-21', '2027'))
                check_origin(SimpleNamespace(info={}), job['blocks'], 0)
                self.assertFalse(set(job['blocks']) & {'archive', 'history', 'sequence', 'labels'})
        with self.assertRaises(ValueError):
            recipe.plans('../escape', '2025', '2027')
        with self.assertRaises(ValueError):
            recipe.plans('test', '2027', '2025')
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'leak.json').write_text('{"first":0,"last":9}')
            with (
                patch('scripts.racing_lab.dataset.Dataset'),
                patch('scripts.racing_lab.scoring.Period') as period,
            ):
                period.return_value = SimpleNamespace(first=0, last=8)
                with self.assertRaisesRegex(ValueError, 'Calibration'):
                    recipe.calibration(root / 'study', {'net': ['leak']})

    def test_refits_change_only_subsequent_forecasts_and_use_the_locked_recipe(self):
        import json
        import numpy as np
        from bisect import bisect_left
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from scripts.racing_lab.cadence import refresh

        days = ['2022-01-03', '2024-06-03', '2025-01-01', '2025-07-01', '2026-01-03', '2026-07-01']
        labels = dict(
            win=np.tile([1, 0, 0], 6),
            place=np.ones(18),
            position=np.tile([1, 2, 3], 6),
            market=np.tile([0.5, 0.3, 0.2], 6),
        )
        data = SimpleNamespace(
            days=days,
            cut=lambda day: bisect_left(days, day),
            starts=np.arange(7) * 3,
            sizes=np.full(6, 3),
            ids=np.repeat(np.arange(6), 3),
            races=[{}] * 6,
            base=np.zeros((18, 44)),
            label=labels.__getitem__,
            info={'source': 42},
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            def group(start, end, pick):
                files = {k: [f'{k}{start}'] for k in ('net', 'tree', 'place')}
                for stems in files.values():
                    stem = stems[0]
                    record = dict(first=start, last=end, config=dict(source=42, seed=8))
                    (root / (stem + '.json')).write_text(json.dumps(record))
                    np.save(root / (stem + '.npy'), np.tile(np.eye(3)[pick], end - start))
                np.save(root / (f'net{start}_tasks.npy'), np.zeros((3 * (end - start), 6)))
                return files

            protocol = dict(
                dates=['2022', '2025', '2027'], fit=group(0, 2, 0), test=group(2, 6, 1), proposal='dual'
            )
            spec = dict(
                protocol=protocol,
                origins={'2025-07-01': group(3, 4, 0), '2026': group(4, 6, 0), '2026-07-01': group(5, 6, 2)},
            )
            result = refresh(data, root, spec)
            self.assertEqual(result['fixed']['all']['hits'], 0)
            self.assertEqual(result['annual']['years']['2025']['hits'], 0)
            self.assertEqual(result['annual']['years']['2026']['hits'], 2)
            self.assertEqual(result['semiannual']['years']['2025']['hits'], 1)
            self.assertEqual(result['semiannual']['years']['2026']['hits'], 1)
            del spec['origins']['2026']
            with self.assertRaisesRegex(ValueError, 'refresh dates'):
                refresh(data, root, spec)

    def test_head_to_head_keeps_tied_favourites_separate_and_honours_the_cohort(self):
        from types import SimpleNamespace
        import numpy as np
        from scripts.racing_lab.comparisons import head_to_head

        p = SimpleNamespace(
            starts=np.arange(0, 21, 3),
            sizes=np.full(7, 3),
            ids=np.repeat(np.arange(7), 3),
            winner=np.tile([True, False, False], 7),
        )
        first = np.array(
            [[1, 0, 0], [1, 0, 0], [0, 1, 0], [0, 1, 0], [0, 1, 0], [1, 1, 0], [1, 0, 0]]
        ).ravel()
        second = np.array(
            [[1, 0, 0], [0, 0, 1], [1, 0, 0], [0, 1, 0], [0, 0, 1], [0, 0, 1], [1, 0, 0]]
        ).ravel()
        result = head_to_head(p, first, second, np.arange(7) < 6)
        self.assertEqual(result, dict(valid=5, tied=1, agree=2, both=1, first=1, second=1, neither=2))

    def test_disagreements_split_closing_favourites_ties_and_missing_books(self):
        import numpy as np
        from types import SimpleNamespace
        from scripts.racing_lab.comparisons import disagreements

        p = SimpleNamespace(
            starts=np.arange(0, 24, 3),
            sizes=np.full(8, 3),
            ids=np.repeat(np.arange(8), 3),
            winner=np.eye(3, dtype=bool)[[0, 0, 2, 1, 1, 2, 1, 1]].ravel(),
            paired=np.arange(8) != 4,
        )
        p.market = np.array(
            [
                [0.6, 0.3, 0.1],
                [0.1, 0.7, 0.2],
                [0.2, 0.1, 0.7],
                [0.4, 0.4, 0.2],
                [-1, -1, -1],
                [0.6, 0.3, 0.1],
                [0.1, 0.7, 0.2],
                [0.1, 0.2, 0.7],
            ]
        ).ravel()
        a = np.tile([1.0, 0.0, 0.0], (8, 1))
        b = np.tile([0.0, 1.0, 0.0], (8, 1))
        a[5, 1] = 1  # Tied model pick.
        a[6] = b[6]  # Same pick.
        groups = disagreements(p, a.ravel(), b.ravel(), np.arange(8) < 7)
        self.assertEqual([v['n'] for v in groups.values()], [1] * 5)
        self.assertEqual(groups['network'], dict(n=1, network=1, tree=0, favourite=1))
        self.assertEqual(groups['tree']['network'], 1)
        self.assertEqual(groups['other']['favourite'], 1)
        self.assertIsNone(groups['tie']['favourite'])
        self.assertEqual(groups['missing']['tree'], 1)

    def test_selected_archive_fits_only_earlier_scores_and_requires_matching_model(self):
        import json
        import numpy as np
        from bisect import bisect_left
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from scripts.racing_lab.archive import frozen_scores

        days = ['2009-01-01'] * 500 + [
            '2009-05-24',
            '2010-02-04',
            '2011-07-01',
            '2012-01-08',
            '2013-01-01',
            '2014-12-01',
        ]
        actual = np.tile([1, 0, 0], len(days))
        labels = dict(
            win=actual,
            place=np.ones(len(actual)),
            position=np.tile([1, 2, 3], len(days)),
            market=np.zeros(len(actual)),
        )
        data = SimpleNamespace(
            days=days,
            cut=lambda day: bisect_left(days, day),
            starts=np.arange(len(days) + 1) * 3,
            sizes=np.full(len(days), 3),
            ids=np.repeat(np.arange(len(days)), 3),
            races=[{}] * len(days),
            base=np.zeros((len(actual), 44)),
            label=labels.__getitem__,
            info={'source': 42},
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            groups = []
            for j in range(3):
                files = {k: [f'{k}{j}'] for k in ('net', 'tree', 'place')}
                groups.append(files)
                for k, stems in files.items():
                    stem = stems[0]
                    record = dict(first=500 + 2 * j, last=502 + 2 * j, config=dict(source=42, seed=8))
                    (root / (stem + '.json')).write_text(json.dumps(record))
                    np.save(root / (stem + '.npy'), np.tile([1.0, 0.0, -1.0], 2))
                np.save(root / (f'net{j}_tasks.npy'), np.zeros((6, 6)))
            protocol = dict(dates=['2011', '2013', '2015'], fit=groups[1], test=groups[2], proposal='dual')
            spec = dict(protocol=protocol, previous={'2009-05-24': groups[0], '2011': groups[1]})
            before, meta = frozen_scores(data, root, spec)
            self.assertEqual(len(before), 18)
            self.assertEqual([x['calibration'] for x in meta.values()], [0, 2, 2])
            # Compare two standalone models without adding either output
            # as a new input to the frozen combination.
            for i, g in enumerate(groups):
                g.update(leader=g['net'], expanded=[f'cat{i}'])
                (root / f'cat{i}.json').write_text((root / f'tree{i}.json').read_text())
                np.save(root / f'cat{i}.npy', np.tile([-1.0, 0.0, float(i)], 2))
            separate = {}
            unchanged, _ = frozen_scores(data, root, spec, challengers=separate)
            np.testing.assert_array_equal(unchanged, before)
            np.testing.assert_array_equal(separate['leader'], np.tile([1.0, 0.0, -1.0], 6))
            np.testing.assert_array_equal(separate['expanded'][2::3], [0, 0, 1, 1, 2, 2])
            groups[0]['expanded'] = groups[1]['tree']
            with self.assertRaisesRegex(ValueError, 'origin'):
                frozen_scores(data, root, spec, challengers={})
            groups[0]['expanded'] = ['cat0']
            from scripts.racing_lab.archive import closing_report

            labels['market'][:] = np.tile([0.5, 0.3, 0.2], len(days))
            closing = {}
            sport, _ = frozen_scores(data, root, spec, closing=closing)
            np.testing.assert_array_equal(sport, before)
            self.assertEqual(list(closing), ['2011', '2013'])
            self.assertEqual(closing_report(data, closing, '2015')['all']['n'], 4)
            extra = {}
            sport, meta = frozen_scores(data, root, spec, closing=extra, challengers={})
            np.testing.assert_array_equal(sport, before)
            for when in closing:
                np.testing.assert_array_equal(closing[when]['residual'], extra[when]['residual'])
                self.assertEqual(set(meta[when]['closing']['six_residual']), {'market', 'leader', 'support'})
                self.assertEqual(set(meta[when]['closing']['cat_blend']), {'market', 'expanded'})
            self.assertIn('six_vs_full', closing_report(data, extra, '2015')['all'])
            labels['market'][-6:] = np.tile([0.15, 0.7, 0.15], 2)
            revised = {}
            sport, _ = frozen_scores(data, root, spec, closing=revised)
            np.testing.assert_array_equal(sport, before)
            np.testing.assert_array_equal(closing['2011']['residual'], revised['2011']['residual'])
            self.assertFalse(np.array_equal(closing['2013']['residual'], revised['2013']['residual']))
            self.assertEqual(closing_report(data, revised, '2015')['all']['scores']['market']['hit'], 0.5)
            _, revised_meta = frozen_scores(data, root, spec, closing={}, challengers={})
            self.assertEqual(meta['2013']['closing'], revised_meta['2013']['closing'])
            actual[-6:] = np.tile([0, 1, 0], 2)
            labels['position'][-6:] = np.tile([2, 1, 3], 2)
            after, _ = frozen_scores(data, root, spec)
            np.testing.assert_array_equal(before, after)
            path = root / 'net0.json'
            record = json.loads(path.read_text())
            record['config']['seed'] = 99
            path.write_text(json.dumps(record))
            with self.assertRaisesRegex(ValueError, 'Different model'):
                frozen_scores(data, root, spec)

    def test_repeat_fit_must_match_expected_recipe_period_and_blind_scoring(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from scripts.racing_lab.stability import checked, comparable
        import json

        cfg = dict(name='candidate', start='2025', end='2027', seed=42, device='cpu', micro_batch=32)
        p = SimpleNamespace(
            first=10,
            last=13,
            read=lambda stem: stem.name,
            data=SimpleNamespace(cut={'2024': 3, '2025': 10, '2027': 13}.get),
        )
        record = dict(first=10, last=13, config=cfg)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'candidate.json'
            path.write_text(json.dumps(record))
            self.assertEqual(checked(p, root, 'candidate', comparable(cfg)), 'candidate')
            for change in (
                dict(first=9),
                dict(config=dict(cfg, start='2024')),
                dict(metrics={'hits': 2}),
                dict(config=dict(cfg, micro_batch=64)),
            ):
                path.write_text(json.dumps({**record, **change}))
                with self.assertRaises(ValueError):
                    checked(p, root, 'candidate', comparable(cfg))

    def test_locked_recipe_tolerates_new_defaults_but_no_implicit_hyperparameter_changes(self):
        from scripts.racing_lab.evaluate import comparable

        cfg = {'seed': 51, 'name': 'demo', 'start': '2022', 'end': '2025', 'epochs': 12}
        later = dict(cfg, start='2025', end='2027', name='refit', members=1, margins=0.0)
        self.assertEqual(comparable(cfg), comparable(later))
        for field in ('seed', 'epochs', 'members', 'margins'):
            self.assertNotEqual(comparable(cfg), comparable(dict(later, **{field: 2})))

    def test_preview_uses_program_numbers_and_requires_unknown_outcomes(self):
        import numpy as np
        from types import SimpleNamespace
        from scripts.racing_lab.preview import cards

        race = dict(
            key=['2026-01-02', 'A', '10'],
            numbers=['2', '9'],
            n=2,
            unlabelled=True,
            winner=None,
            podium=None,
            market=False,
        )
        span = SimpleNamespace(starts=[0], sizes=[2], races=[race])
        probs = dict(
            win=np.array([0.3, 0.7]),
            place=np.full(2, np.nan),
            lead=np.array([0.6, 0.4]),
            gallop=np.array([0.15, 0.22]),
            dq=np.array([0.06, 0.09]),
        )
        ranked = cards(span, probs)[0]['runners']
        self.assertEqual(ranked[0]['program'], '9')
        self.assertIsNone(ranked[0]['place'])
        self.assertEqual(
            cards(span, {'win': probs['win']})[0]['runners'],
            [dict(program='9', win=0.7), dict(program='2', win=0.3)],
        )
        for bad in [
            {'win': np.array([0.5, 0.4])},
            {'win': np.array([0.3, 0.7, 0.1])},
            {'win': probs['win'], 'lead': probs['lead']},
        ]:
            with self.assertRaises(ValueError):
                cards(span, bad)
        race['winner'] = 1
        with self.assertRaises(ValueError):
            cards(span, probs)

    def test_order_marginalization_against_enumeration(self):
        import numpy as np
        from itertools import permutations
        from scripts.racing_lab.scoring import inclusion, project_three

        weights = np.array([[4, 2, 1], [1, 1, 7], [2, 5, 3], [2, 1, 9], [3, 4, 8]], float)
        exact = np.zeros(len(weights))
        for order in permutations(range(len(weights)), 3):
            mass, remaining = 1.0, set(range(len(weights)))
            for rank, i in enumerate(order):
                mass *= weights[i, rank] / weights[list(remaining), rank].sum()
                remaining.remove(i)
            exact[list(order)] += mass
        scores = np.log(np.vstack((weights, weights[:3], np.ones((4, 3)))))
        actual = inclusion(scores, [5, 3, 4])
        np.testing.assert_allclose(actual, np.r_[exact, [1] * 3, [0.75] * 4])
        adjusted = project_three(scores[:, 0], [5, 3, 4])
        np.testing.assert_allclose(np.add.reduceat(adjusted, [0, 5, 8]), 3.0)
        with self.assertRaises(ValueError):
            inclusion(scores, [5, 5, 2])

    def test_calibration_tied_forecasts_and_paired_uncertainty(self):
        import numpy as np
        from scripts.racing_lab.scoring import rank_fit, race_metrics, paired_interval

        sizes = np.array([2] * 4)
        scores = np.tile([1.0, 0.0], 4)
        y = np.array([1, 0, 1, 0, 0, 1, 1, 0], bool)
        self.assertAlmostEqual(rank_fit(scores, y, sizes)[0], math.log(3), places=5)
        metrics = race_metrics(np.full(8, 0.5), sizes, y)
        np.testing.assert_equal(metrics['hit'], [0.5] * 4)
        self.assertAlmostEqual(metrics['loss'].mean(), math.log(2))
        interval = paired_interval(['1', '1', '2', '3'], [0.0, 0.0, 1.0, -1.0])
        self.assertEqual(interval['days'], 3)
        self.assertEqual(interval['mean'], 0.0)
        with self.assertRaises(ValueError):
            rank_fit(scores, np.ones(8), sizes)

    def test_related_history_excludes_same_day_and_empty_id(self):
        import numpy as np
        from scripts.racing_lab.entities import past_starts

        dates = [1, 1, 1, 2, 2, 3, 3, 3, 4, 4]
        codes = [10, 20, 10, 20, 0, 10, 10, 20, 0, 10]
        rows = past_starts(dates, codes, 3)
        np.testing.assert_equal(rows[2], [-1, -1, -1])
        np.testing.assert_equal(rows[5], [-1, 0, 2])
        np.testing.assert_equal(rows[6], rows[5])
        np.testing.assert_equal(rows[7], [-1, 1, 3])
        np.testing.assert_equal(rows[8], [-1, -1, -1])
        np.testing.assert_equal(rows[9], [2, 5, 6])
        with self.assertRaises(ValueError):
            past_starts([2, 1], [9, 9])

    def test_scarce_data_do_not_borrow_future_coverage(self):
        import numpy as np
        from scripts.racing_lab.probes import standardize

        a = np.arange(40, dtype='f')[:, None]
        a[:21] = np.nan
        self.assertEqual(standardize(a, 20).shape, (40, 0))
        b = np.arange(40, dtype='f')[:, None]
        initial = standardize(b, 20)
        b[20:] = 10000.0
        np.testing.assert_equal(initial[:20], standardize(b, 20)[:20])

    def test_six_hours_require_complete_observations(self):
        import math
        from scripts.racing_lab.observations import six_hours

        values = {i * 3600: [i - 4, 0.2, 9.0] for i in range(1, 7)}
        rain, thaw = six_hours(21600, values.get)
        self.assertAlmostEqual(rain, 1.2)
        self.assertEqual(thaw, 1)
        values[3600][1] = math.nan
        self.assertTrue(math.isnan(six_hours(21600, values.get)[0]))
        values.pop(10800)
        self.assertTrue(all(map(math.isnan, six_hours(21600, values.get))))

    def test_correction_is_estimated_before_month_and_by_discipline(self):
        import numpy as np
        from scripts.racing_lab.track_speed import adjusted

        x = np.ones((6, 1))
        months = np.array([1, 1, 2, 2, 3, 3])
        group = np.array([0, 1, 0, 1, 0, 1])
        values = np.array([2.0, -2.0, 1.0, -1.0, 0.0, 0.0])
        shift = adjusted(months, x, values, np.ones(6), group, regularization=1)
        np.testing.assert_equal(shift[:2], [0.0, 0.0])
        self.assertGreater(shift[2], 0.0)
        self.assertLess(shift[3], 0.0)
        values[2:] = 33.0
        new = adjusted(months, x, values, np.ones(6), group, regularization=1)
        np.testing.assert_equal(shift[:4], new[:4])

    def test_horse_weather_preferences_are_relative_and_from_previous_dates(self):
        import numpy as np
        from scripts.racing_lab.sensitivity import Prior

        state = Prior(np.array([1, 2, 1, 1, 1, 0]), np.array([1, 1, 2, 3, 3, 4]))
        a = np.array([0.0, 1.0, 1.0, 2.0, 3.0, 1.0])
        m = state.sensitivity(a, a + 2, np.ones(6))
        self.assertTrue(m[3] > 0)
        self.assertEqual(m[3], m[4])
        self.assertEqual(m[5], 0.0)
        np.testing.assert_allclose(m, state.sensitivity(a, a + 100, np.ones(6)))
        a[3:] = 0.0
        np.testing.assert_allclose(m, state.sensitivity(a, a + 2, np.ones(6)))

    def test_graph_uses_only_intervening_starts_by_same_opponent(self):
        import numpy as np
        from scripts.racing_lab.opposition import latest_index

        horse = np.array([1, 2, 3, 1, 0, 2, 1, 2, 2])
        day = np.array([1, 1, 1, 2, 2, 2, 3, 3, 4])
        known = np.ones(len(day), bool)
        known[5] = False
        select = latest_index(horse, day, known)
        self.assertEqual(select(0, 6), 3)
        self.assertEqual(select(1, 7), -1)
        self.assertEqual(select(1, 8), 7)
        self.assertEqual(select(2, 8), -1)
        self.assertEqual(select(4, 8), -1)

    def test_withdrawals_are_separate_from_past_starts(self):
        from scripts.racing_lab.circuits import absences

        before = absences(20, 12, [(2, 1, 2), (11, 6, 2), (18, 3, 2)], {'driverId': 6, 'trainerId': 2})
        self.assertEqual(before, [3, 2, 1, 3, 3, 2, 1, 10, 1, 0])
        with self.assertRaises(ValueError):
            absences(15, 9, [(15, 1, 1)], {})

    def test_exact_or_unordered_trio_under_ties(self):
        import math
        import numpy as np
        from scripts.racing_lab.trios import joint

        actual = np.array([[2, 1, 0], [2, 1, 3]])
        test = joint(np.zeros((7, 3)), np.array([3, 4]), actual)
        self.assertAlmostEqual(test['order'], (1 / 6 + 1 / 24) / 2)
        self.assertAlmostEqual(test['set'], (1 + 0.25) / 2)
        self.assertAlmostEqual(test['order_loss'], (math.log(6) + math.log(24)) / 2)
        self.assertAlmostEqual(test['set_loss'], math.log(4) / 2)
        with self.assertRaises(ValueError):
            joint(np.zeros((4, 3)), np.array([4]), np.array([[2, 2, 1]]))

    def test_probabilities_require_no_targets_or_actual_prices(self):
        import numpy as np
        from scripts.racing_lab.ensemble import predict

        values = {'net': np.arange(9, dtype=float)}
        weights = {k: {'net': 1.0} for k in ('win', 'second', 'third', 'lead', 'gallop', 'dq')}
        result = predict(weights, values, np.array([2, 4, 3]))
        self.assertTrue(np.isnan(result['place'][:2]).all())
        for label in ('win', 'lead'):
            np.testing.assert_allclose(np.add.reduceat(result[label], [0, 2, 6]), 1.0)
        np.testing.assert_allclose(np.add.reduceat(result['place'], [2, 6]), 3.0)
        self.assertGreater(result['place'][5], result['win'][5])
        self.assertLess(result['place'][2], result['place'][5])

    def test_unsettled_span_has_no_results(self):
        import numpy as np
        from types import SimpleNamespace
        from scripts.racing_lab.scoring import Period, Span

        source = SimpleNamespace(
            cut=lambda x: int(x),
            starts=np.array([0, 2]),
            sizes=np.array([2]),
            races=[{}],
            ids=np.array([0, 0]),
            days=['2025-01-02'],
            label=lambda name: np.array([-1, -1]),
        )
        self.assertFalse(hasattr(Span(source, 0, 1), 'winner'))
        with self.assertRaises(ValueError):
            Period(source, 0, 1)

    def test_simulation_averages_all_possible_outcomes(self):
        import numpy as np
        from scripts.racing_lab.scenarios import leader_scenarios, integrated_lead, integrated_gait

        sizes = np.array([2, 3])
        runners, leaders, counts = leader_scenarios(sizes)
        np.testing.assert_equal(counts, [2, 2, 3, 3, 3])
        cond = np.array([0.8, 0.2, 0.3, 0.7, 0.5, 0.3, 0.2, 0.4, 0.4, 0.2, 0.1, 0.2, 0.7])
        chance = np.array([0.7, 0.3, 0.2, 0.3, 0.5])
        p = integrated_lead(chance, cond, runners, leaders)
        np.testing.assert_allclose(p, [0.65, 0.35, 0.27, 0.28, 0.45])
        clean, broken = np.array([0.8, 0.4]), np.array([0.2, 0.3])
        result = integrated_gait(np.array([1.0, 0.5]), np.array([1.0, 0.0]), clean, broken, [2])
        np.testing.assert_allclose(result, [0.5, 0.5])


@unittest.skipUnless(
    importlib.util.find_spec('torch') and importlib.util.find_spec('numpy'),
    'Optional local neural experiments',
)
class NeuralTests(unittest.TestCase):
    def test_flattened_history_keeps_oldest_first_and_no_ids_or_current_results(self):
        import json
        import numpy as np
        from pathlib import Path
        from types import SimpleNamespace
        from tempfile import TemporaryDirectory
        from scripts.racing_lab import history

        raw = np.zeros((3, len(history.COLUMNS['sequence'])), dtype='f')
        raw[:, 0] = [1, 2, 4]
        raw[:, 1] = [0.3, 0.1, 0.9]
        raw[:, -2:] = [[501, 777], [500, 0], [501, 0]]
        lookup = np.full((3, history.LOOKBACK), -1, dtype='i')
        lookup[2, -2:] = [0, 1]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = SimpleNamespace(
                load={'history': lookup, 'sequence': raw}.get,
                folder=root,
                ids=np.arange(3),
                info={'source': 42},
            )
            history.prior_columns(data)
            cols = json.loads((root / 'prior_starts.columns.json').read_text())['columns']
            x = np.load(root / 'prior_starts.npy', allow_pickle=False)
            self.assertFalse(x[:2].any())
            self.assertLess(float(x.max()), 2.0)
            last = dict(zip(cols, x[2], strict=True))
            self.assertAlmostEqual(last['prior_2_position'], 0.3)
            self.assertAlmostEqual(last['prior_1_position'], 0.1)
            self.assertEqual(last['prior_2_same_driver'], 1)
            self.assertEqual(last['prior_1_same_trainer'], 0)
            self.assertEqual(last['prior_3_valid'], 0)
            self.assertEqual(last['prior_1_valid'], 1)
        lookup[2, -1] = 2
        with TemporaryDirectory() as tmp:
            data.folder = Path(tmp)
            with self.assertRaisesRegex(ValueError, 'current-day'):
                history.prior_columns(data)

    def test_forecast_targets_preserve_uncovered_training_races_and_ignore_padding(self):
        import torch
        from scripts.racing_lab.neural import learn

        scores = torch.zeros(2, 3, 6, requires_grad=True)
        mask = torch.tensor([[True, True, False]] * 2)
        labels = torch.zeros(2, 3, 6)
        labels[:, 0, 0] = 1.0
        labels[:, 2, -1] = 0.9
        labels[1, :2, -1] = torch.tensor([0.2, 0.8])
        learn(scores, labels, mask, 0.0, 0.0, guidance=0.25).backward()
        torch.testing.assert_close(
            scores.grad[:, :, 0], torch.tensor([[-0.25, 0.25, 0.0], [-0.15, 0.15, 0.0]])
        )

    def test_padding_skip_retains_real_runners_and_training_gradients(self):
        import torch
        from scripts.racing_lab.neural import FieldNet

        torch.manual_seed(23)
        model = FieldNet(8, 16, 0.0, 'attention', 7, teacher=True, members=3).train()
        x = torch.randn(3, 5, 8)
        history = torch.randn(3, 5, 12, 7)
        active = torch.arange(5)[None, :] < torch.tensor([5, 2, 4])[:, None]

        # With dropout off, each active runner contributes exactly the same loss.
        def sample(skip):
            model.zero_grad(set_to_none=True)
            out = model(x, active, history, skip_padding=skip)
            scores = out[active.repeat_interleave(3, dim=0)]
            scores.square().sum().backward()
            return scores.detach(), [p.grad.clone() for p in model.parameters()]

        dense, grad = sample(False)
        sparse, other = sample(True)
        torch.testing.assert_close(dense, sparse)
        for a, b in zip(grad, other, strict=True):
            torch.testing.assert_close(a, b, rtol=2.0e-5, atol=2.0e-6)

    def test_withheld_outcomes_do_not_train_their_heads(self):
        import torch
        from scripts.racing_lab.neural import learn

        valid = torch.tensor([[True, True, True]])
        labels = torch.tensor(
            [[[1.0, 1.0, 0.0, 1.0, 0.0, 0.1], [2.0, 1.0, 1.0, 0.0, 0.0, 0.6], [3.0, 1.0, 0.0, 0.0, 1.0, 0.3]]]
        )

        def gradient(disabled=()):
            scores = torch.zeros(1, 3, 7, requires_grad=True)
            learn(scores, labels, valid, 0.4, 0.15, 9.0, favourite=1.75, withheld=disabled).backward()
            return scores.grad

        full = gradient()
        for name, head in [('lead', [3]), ('incidents', [4, 5]), ('public', [6])]:
            self.assertTrue((full.abs().sum(dim=(0, 1))[head] > 0).all())
            earlier = full.clone()
            earlier[:, :, head] = 0
            torch.testing.assert_close(gradient((name,)), earlier)

    def test_scoring_shares_only_identical_inputs_within_one_batch(self):
        import json
        import numpy as np
        import torch
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from scripts.racing_lab import neural, serving

        cfg = dict(
            blocks=['base'],
            context='attention',
            hidden=16,
            dropout=0.0,
            teacher=1.0,
            members=3,
            links=[],
            attentive=False,
            preprocess=None,
        )
        net = neural.FieldNet(4, 16, 0.0, 'attention', 6, teacher=True, members=3).eval()
        table = np.arange(10, dtype='f').reshape(5, 2) / 4
        past = np.ones((5, 2, 5), dtype='f')
        past[:, 1, 0] = table[:, 0]
        features = dict(base=table, past=past, sizes=np.array([2, 3]))
        params = dict(
            win=dict(net=1.0),
            second=dict(second=1.0),
            third=dict(third=1.0),
            lead=dict(lead=1.0),
            gallop=dict(gallop=1.0),
            dq=dict(dq=1.0),
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = dict(groups=dict(net=['a', 'b', 'c']), parameters=params, models={})
            for name in info['groups']['net']:
                path = root / (name + '.pt')
                scale = [torch.full((2,), float(name == 'b')), torch.ones(2)]
                memory = [torch.full((1,), float(name == 'c')), torch.ones(1)]
                torch.save(dict(scale=scale, history_scale=memory, state=net.state_dict()), path)
                info['models'][name] = dict(config=cfg, suffix='.pt', sha256=serving.checksum(path))
            (root / 'manifest.json').write_text(json.dumps(info))
            engine = serving.Runtime(root, root)
            for _ in range(2):
                raw, full = engine.predict(features)
                _, fast = engine.predict(features, winner_only=True)
                self.assertEqual(set(fast), {'win'})
                np.testing.assert_allclose(fast['win'], full['win'])
                for name, model in engine.models.items():
                    # Independently score the unpadded races, each with its own scaler.
                    parts = []
                    for block in (slice(0, 2), slice(2, 5)):
                        rows = torch.arange(len(table[block]))[None]
                        x = model.prepare({'base': table[block]})
                        h = model.history(past[block], rows)
                        with torch.inference_mode():
                            y = model.model(x[rows], torch.ones_like(rows, dtype=torch.bool), h)
                        parts.append(y[0].numpy())
                    np.testing.assert_allclose(raw[name], np.vstack(parts), atol=1.0e-6)
                table[1] = -1
                past[0, :, 0] = -2

    def test_forecast_export_restores_precision_even_after_failure(self):
        import torch
        from scripts.racing_lab.neural import forecast_precision

        previous = torch.backends.cudnn.allow_tf32
        with self.assertRaises(RuntimeError):
            with forecast_precision(True):
                self.assertFalse(torch.backends.cudnn.allow_tf32)
                raise RuntimeError('Interrupted export')
        self.assertEqual(torch.backends.cudnn.allow_tf32, previous)
        with forecast_precision(False):
            self.assertEqual(torch.backends.cudnn.allow_tf32, previous)

    def test_accumulation_preserves_race_and_starter_weights_in_uneven_fields(self):
        import torch
        from scripts.racing_lab.neural import accumulate

        sizes = torch.tensor([2, 4, 3, 3, 2])
        rows = torch.arange(20).reshape(5, 4)
        active = torch.arange(4)[None, :] < sizes[:, None]
        y = torch.zeros(20, 6)
        y[:, 0] = torch.arange(4).repeat(5) + 1
        y[:, 1] = torch.where(sizes[:, None] >= 3, (y[:, 0].view(5, 4) <= 3).float(), -1.0).flatten()
        y[:, 2] = (y[:, 0] == 1).float()
        y[:, 3] = (y[:, 0] == 2).float()
        y[:, 4] = (y[:, 0] > 3).float()
        y[:, 5] = (active / sizes[:, None]).flatten()
        for members in (1, 3):
            logits = torch.linspace(-2, 2, 5 * members * 4 * 7).view(5, members, 4, 7).requires_grad_()

            def forward(ix):
                return logits[ix].flatten(0, 1)

            gradients = []
            for part in (0, 1, 2, 4):
                logits.grad = None
                accumulate(torch.arange(5), forward, rows, active, y, members, part, 0.4, 0.15, 9.0)
                gradients.append(logits.grad.clone())
            for split in gradients[1:]:
                torch.testing.assert_close(split, gradients[0], rtol=1.0e-5, atol=1.0e-8)

    @unittest.skipUnless(importlib.util.find_spec('catboost'), 'Local CatBoost benchmark')
    def test_catboost_benchmark_reloads_forecasts_without_neural_history(self):
        import json
        import numpy as np
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from scripts.racing_lab import models, serving
        from scripts.racing_lab.scoring import Span

        table = np.array([[i % 3, i % 2] for i in range(18)], dtype='f')
        data = SimpleNamespace(
            base=table,
            starts=np.arange(0, 19, 3),
            sizes=np.full(6, 3),
            ids=np.repeat(np.arange(6), 3),
            days=list('012345'),
            cut=int,
            races=[{}] * 6,
            info={'source': 42, 'features': ['a', 'b'], 'before': '4'},
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            actual = models.fit(
                table[:12],
                np.tile([1, 0, 0], 4),
                data.ids[:12],
                table[12:],
                'cat',
                3,
                2,
                42,
                'CPU',
                0.1,
                4,
                root / 'cat',
            )
            np.save(root / 'cat.npy', actual)
            info = dict(
                config=dict(source=42, blocks=['base'], kind='cat', start='4', end='6'), first=4, last=6
            )
            (root / 'cat.json').write_text(json.dumps(info))
            serving.export(Span(data, '4', '6'), root, {'cat': ['cat']}, root / 'pack')
            result = serving.measure(root, root / 'pack', 2)
            self.assertLess(result['peak_logit_difference'], 1.0e-6)
            cpu = serving.Runtime(root, root / 'pack')
            span = Span(data, '4', '6')
            raw, _ = cpu.from_matrix(span)
            np.testing.assert_allclose(raw['cat'], actual)
            data.info['features'].reverse()
            with self.assertRaisesRegex(ValueError, 'order'):
                cpu.from_matrix(span)
            data.info['source'] += 1
            with self.assertRaisesRegex(ValueError, 'origin'):
                cpu.from_matrix(span)
            self.assertEqual(result['starters'], 6)

    def test_feature_reuse_is_identical_at_each_cutoff_and_never_uses_future_scale(self):
        import numpy as np
        import torch
        from types import SimpleNamespace
        from scripts.racing_lab.neural import SharedInputs, dense_inputs, transform, normalize, expand_inputs

        rows = np.arange(12 * 44, dtype='f').reshape(-1, 44)
        rows[3, 0] = -999
        rows[8:] = 1.0e8
        rows.setflags(write=False)
        data = SimpleNamespace(starts=np.arange(0, 14, 2), base=rows, cut=int)
        cache = SharedInputs(data, [{'end': '4'}, {'end': '6'}])

        def evaluate(stop, end, method):
            got, stats = cache.prepare(['base'], False, [], method, stop, end, 'cpu')
            expected, scale = dense_inputs(transform(rows[:end].copy(), ['base'], method), stop, end, 'cpu')
            self.assertTrue(torch.equal(got, expected))
            conventional = normalize(transform(rows[:end].copy(), ['base'], method), scale)
            self.assertEqual(got.shape, rows[:end].shape)
            np.testing.assert_array_equal(expand_inputs(got).numpy(), conventional)
            np.testing.assert_equal(stats, scale)
            self.assertEqual(len(got), end)
            return got, stats

        a, scales = evaluate(6, 8, 'signed_log')
        b, _ = evaluate(6, 8, 'signed_log')
        self.assertIs(a, b)
        c, next_scales = evaluate(8, 12, 'signed_log')
        self.assertFalse(np.array_equal(scales[0], next_scales[0]))
        self.assertLess(float(next_scales[0].max()), 7)
        raw, _ = evaluate(8, 12, None)
        self.assertFalse(torch.equal(c, raw))
        with self.assertRaisesRegex(ValueError, 'range'):
            evaluate(6, 13, None)

    def test_portable_race_history_uses_earlier_same_discipline_starts_only(self):
        import numpy as np
        from scripts.racing_lab.replay_cost import Events

        race = FeatureTests.race()
        race['x'][:, 1] = 2100
        for e in race['starters']:
            e['driverId'] = int(e['driverId'])
            e['trainerId'] = int(e['trainerId'])
        events = Events()

        def inputs(day):
            features = {'pace': np.ones((2, 20))}
            events.augment(race, day, features)
            return features['past']

        self.assertFalse(inputs(3).any())
        events.observe(race, 3)
        with self.assertRaisesRegex(ValueError, 'current-day'):
            inputs(3)
        race['starters'][1]['driverId'] = 0
        past = inputs(4)
        np.testing.assert_equal(past[:, -1, -3:], [[1, 1, 1], [0, 1, 1]])
        self.assertFalse(past[:, :-1].any())
        race['race']['monte'] = True
        self.assertFalse(inputs(4).any())

    def test_cpu_scoring_matches_saved_network_and_checks_weight_digest(self):
        import numpy as np
        import torch
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from scripts.racing_lab import neural, serving

        cfg = dict(
            blocks=['base'],
            context='mean',
            hidden=16,
            dropout=0.0,
            teacher=1.0,
            links=[],
            attentive=False,
            preprocess=None,
            compact=True,
        )
        model = neural.FieldNet(4, 16, 0.0, 'mean', 0, teacher=True)
        model.eval()
        table = np.array([[0.2, np.nan], [0.0, -0.5], [0.0, 3.0], [1.0, 1.0], [2.0, 0.5]], dtype='f')
        scale = [np.zeros(2, dtype='f'), np.ones(2, dtype='f')]
        x = neural.unpack(torch.as_tensor(neural.pack(table, scale)))
        with torch.no_grad():
            expected = torch.cat(
                [
                    model(part[None], torch.ones(1, len(part), dtype=torch.bool))[0]
                    for part in torch.split(x, [2, 3])
                ]
            ).numpy()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / 'model.pt'
            torch.save(
                dict(scale=[torch.tensor(v) for v in scale], state=model.state_dict(), history_scale=[]),
                target,
            )
            info = dict(
                groups=dict(net=['model']),
                parameters=None,
                models=dict(model=dict(sha256=serving.checksum(target), suffix='.pt', config=cfg)),
            )
            (root / 'manifest.json').write_text(json.dumps(info))
            runtime = serving.Runtime(root, root)
            raw, forecast = runtime.predict(dict(base=table, sizes=np.array([2, 3])))
            np.testing.assert_allclose(raw['model'], expected, atol=1.0e-6)
            np.testing.assert_allclose(np.add.reduceat(forecast['win'], [0, 2]), [1, 1])
            target.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'digest'):
                serving.Runtime(root, root)
            with self.assertRaisesRegex(ValueError, 'escapes'):
                serving.path_for(root, '../outside', '.pt')

    def test_shared_field_members_train_separately_and_predict_an_average(self):
        import torch
        from scripts.racing_lab.neural import FieldNet

        model = FieldNet(4, 16, 0.0, 'mean', 0, teacher=True, members=3, bends=0.8, residual=1.0)
        x = torch.randn(2, 5, 4)
        valid = torch.tensor([[True, True, True, True, True], [True, True, False, False, False]])
        per_member = model(x, valid)
        self.assertEqual(per_member.shape, (6, 5, 7))
        per_member[:, :, 0].sum().backward()
        self.assertIsNotNone(model.input_scale.grad)
        self.assertEqual(model.out[-1].weight.grad[6].abs().sum(), 0.0)
        expected = per_member.reshape(2, 3, 5, 7).mean(1)
        model.eval()
        x[~valid] = 100
        torch.testing.assert_close(model(x, valid)[valid], expected[valid])

    def test_margins_distinguish_close_finishes_and_require_a_measured_winner(self):
        import torch
        from scripts.racing_lab.neural import learn

        x = torch.zeros(1, 4, 6)
        x[0, 0, 0] = 4
        labels = torch.tensor(
            [[[1.0, 1.0, 0.0, 151.0], [2.0, 1.0, 0.0, 151.1], [0.0, 0.0, 0.0, 0.0], [0.0, 0.0, 0.0, 9.0]]]
        )
        mask = torch.tensor([[True, True, True, False]])

        def extra():
            return float(learn(x, labels, mask, 0, 0, margins=1.0) - learn(x, labels, mask, 0, 0))

        close = extra()
        labels[0, 1, -1] = 159.0
        self.assertGreater(close, extra())
        labels[0, 0, -1] = 0.0
        self.assertEqual(extra(), 0.0)

    def test_position_loss_rewards_correct_order_and_skips_padding(self):
        import torch
        from scripts.racing_lab.neural import learn

        valid = torch.tensor([[True, True, True, False]])
        labels = torch.tensor([[[1.0, 1.0, 0.0], [2.0, 1.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]])
        x = torch.zeros(1, 4, 6)
        x[0, :, 0] = torch.tensor([10.0, 0.0, -10.0, 100.0])

        def cost():
            return float(learn(x, labels, valid, 0, 0, expected=1.0) - learn(x, labels, valid, 0, 0))

        self.assertAlmostEqual(cost(), 0.0, places=5)
        x[0, :, 0] = torch.tensor([-10.0, 0.0, 10.0, 100.0])
        self.assertAlmostEqual(cost(), 2 / 3, places=3)

    def test_scoring_pack_contains_no_own_race_history(self):
        import numpy as np
        from types import SimpleNamespace
        from scripts.racing_lab.serving import prior

        raw = np.array([[1.0, 5.0, 8.0, 2.0], [3.0, 7.0, 8.0, 0.0], [5.0, 1000.0, 8.0, 2.0]])
        data = SimpleNamespace(load={'sequence': raw, 'archive': raw[:, 1:2]}.get)
        h = prior(data, np.array([2]), np.array([[-1, 0, 1]]))
        np.testing.assert_equal(h[0, :, 0], [0.0, 5.0, 7.0])
        np.testing.assert_equal(h[0, :, -3:], [[0.0, 0.0, 0.0], [1.0, 1.0, 1.0], [1.0, 0.0, 1.0]])
        raw[2, 1] = -999
        np.testing.assert_equal(h, prior(data, np.array([2]), np.array([[-1, 0, 1]])))
        with self.assertRaises(ValueError):
            prior(data, np.array([2]), np.array([[2]]))
        with self.assertRaises(ValueError):
            prior(data, np.array([1]), np.array([[2]]))

    def test_packed_scalars_keep_missing_separate_and_fit_only_to_past(self):
        import torch
        import numpy as np
        from types import SimpleNamespace
        from scripts.racing_lab.neural import packed_inputs, unpack, normalize, transform, scaling

        dataset = SimpleNamespace(base=np.arange(4 * 44, dtype='f').reshape(4, 44))
        dataset.base[1, 1] = -999
        dataset.base[2, 1] = np.nan
        dataset.base[2, 12] = -1
        dataset.base[3, :] = 99999
        x = transform(dataset.base.copy(), ['base'], 'signed_log')
        expected = normalize(x, scaling(x[:3]))
        packed, stats = packed_inputs(dataset, ['base'], 3, 4, 'signed_log')
        self.assertEqual(packed.dtype, torch.uint8)
        np.testing.assert_allclose(unpack(packed).numpy(), expected, atol=0.02)
        np.testing.assert_allclose(stats[0], scaling(x[:3])[0])
        self.assertEqual(dataset.base[1, 1], -999)
        # Column 0 is about four standard deviations away after arcsinh. Column 1,
        # which has a single observed training value, saturates the upper endpoint.
        self.assertEqual(packed[3, 0], 229)
        self.assertEqual(packed[3, 1], 255)

    def test_accuracy_training_terms_and_padding(self):
        import torch
        from scripts.racing_lab.neural import learn

        valid = torch.tensor([[True, True, True, False]])
        labels = torch.tensor(
            [
                [
                    [1.0, 1.0, 0.0, 0.0, 0.0, 0.5],
                    [2.0, 1.0, 0.0, 0.0, 0.0, 0.25],
                    [3.0, 1.0, 0.0, 0.0, 0.0, 0.25],
                    [-1.0] * 6,
                ]
            ]
        )
        x = torch.zeros(1, 4, 7)
        x[0, 3] = 100
        x[0, 0, 6] = math.log(2)
        base = learn(x, labels, valid, 0, 0, teacher=1.0)
        adjusted = learn(x, labels, valid, 0, 0, teacher=1.0, price_error=2.0, challenge=1.0, runner_up=1.0)
        self.assertAlmostEqual(float(adjusted - base), 2 * math.log(2), places=5)
        labels[:, :, 5] = -1.0
        self.assertAlmostEqual(
            float(learn(x, labels, valid, 0, 0, teacher=1.0, price_error=2.0)), math.log(3), places=5
        )

    def test_only_older_events_are_accessible(self):
        from types import SimpleNamespace
        import numpy as np
        import torch
        from scripts.racing_lab.neural import Sequence

        data = {
            'sequence': np.array([[1.0, 7, 4, 5], [2.0, 8, 4, 8], [3.0, 5, 9, 10]], dtype='f'),
            'history': np.array([[-1, -1], [-1, 0], [0, 1]]),
        }
        ds = SimpleNamespace(load=data.get)
        ids = torch.tensor([[0, 1, 2]])
        a = Sequence(ds, 2, 3, 'cpu').inputs(ids)
        data['sequence'][2, 1] = 1000.0
        b = Sequence(ds, 2, 3, 'cpu').inputs(ids)
        torch.testing.assert_close(a, b)
        self.assertEqual(a[0, 0].abs().sum().item(), 0.0)
        data['sequence'][2, 0] = 2.0
        with self.assertRaises(ValueError):
            Sequence(ds, 2, 3, 'cpu')

    def test_zero_and_masked_contexts_and_unavailable_market(self):
        import torch
        from scripts.racing_lab.neural import RelevantStarts, learn

        encoder = RelevantStarts(3, 5).eval()
        inputs = torch.rand(2, 4, 3)
        history = torch.rand(2, 4, 3, 5)
        history[..., -1] = 0
        with torch.no_grad():
            self.assertEqual(encoder(inputs, history).abs().sum(), 0.0)
            history[:, :, 0, -1] = 1.0
            previous = encoder(inputs, history)
            history[:, :, 1:, :-1] = 300.0
            torch.testing.assert_close(previous, encoder(inputs, history))
        labels = torch.tensor([[[1.0, 1.0, 0.0, 0.0, 0.0, -1.0], [2.0, 1.0, 1.0, 0.0, 0.0, -1.0]]])
        valid = torch.ones(1, 2, dtype=torch.bool)
        raw = torch.randn(1, 2, 7)
        base = learn(raw, labels, valid, 0.4, 0.15)
        teacher = learn(raw, labels, valid, 0.4, 0.15, teacher=4.0, contrast=1.0, favourite=3.0)
        torch.testing.assert_close(base, teacher)

    def test_ablation_preserves_unmasked_inputs(self):
        from types import SimpleNamespace
        import numpy as np
        from scripts.racing_lab.neural import remove_blocks

        x = np.ones((3, 4))
        source = {'a': x[:, :2], 'b': x[:, 2:3], 'c': x[:, 3:]}
        remove_blocks(SimpleNamespace(load=source.get), x, ['a', 'b', 'c'], ['b'])
        np.testing.assert_equal(x, np.tile([1, 1, 0, 1], (3, 1)))

    def test_forecast_does_not_depend_on_storage_order_or_padding(self):
        import torch
        from scripts.racing_lab.neural import FieldNet

        for context in ('attention', 'mean', 'none', 'relative', 'peak'):
            net = FieldNet(5, 16, 0.2, context, 0).eval()
            x = torch.rand(2, 5, 5)
            mask = torch.tensor([[1, 1, 1, 1, 1], [1, 1, 0, 0, 0]], dtype=torch.bool)
            indices = [2, 4, 3, 1, 0]
            with torch.no_grad():
                a = net(x, mask)
                x[~mask] = 100.0
                b = net(x[:, indices], mask[:, indices])
                torch.testing.assert_close(a[:, indices][mask[:, indices]], b[mask[:, indices]])
