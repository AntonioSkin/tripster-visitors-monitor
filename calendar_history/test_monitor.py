import os
import tempfile
import unittest
from pathlib import Path
from datetime import datetime
from unittest.mock import Mock, patch
from calendar_history.monitor import build_rows, run
from seats.monitor import normalize


def snap(day, counts):
    return {'date_from': day, 'date_to': '2027-04-26', 'checked_at': day+'T09:00:00+05:00',
            'slots': [{'key': d+'T05:45', 'date': d, 'time': '05:45', 'available': n} for d,n in counts.items()]}


class HistoryTests(unittest.TestCase):
    def test_mass_limit_cut_rebases_and_preserves_sales(self):
        dates = ['2026-12-02', '2026-12-03', '2026-12-05', '2026-12-06']
        snapshots = [snap('2026-11-27', dict.fromkeys(dates, 14)),
                     snap('2026-11-28', dict.fromkeys(dates, 12)),
                     snap('2026-11-29', dict.fromkeys(dates, 6)),
                     snap('2026-11-30', {d: 5 if d == dates[0] else 6 for d in dates})]
        # The earlier 2-place cut also meets the rule, so use a single-date sale.
        snapshots[0]['slots'][0]['available'] = 15
        snapshots[0]['slots'] = snapshots[0]['slots'][:1]
        rows = build_rows(snapshots, intervals=True)
        cut = [r for r in rows if r['observed'] == '2026-11-29']
        self.assertEqual([r['daily_decrease'] for r in cut], [0, 0, 0, 0])
        self.assertEqual([r['total_decrease'] for r in cut], [3, 0, 0, 0])
        self.assertEqual([r['initial'] for r in cut], [9, 6, 6, 6])
        latest = [r for r in rows if r['observed'] == '2026-11-30']
        self.assertEqual(latest[0]['daily_decrease'], 1)
        self.assertEqual(latest[0]['total_decrease'], 4)

    def test_three_dates_cut_with_extra_sales_and_new_or_missing_slots(self):
        dates = ['2026-12-02', '2026-12-03', '2026-12-05', '2026-12-06']
        before = dict.fromkeys(dates, 12)
        after = dict.fromkeys(dates, 6)
        after[dates[-1]] = 4
        after['2026-12-07'] = 6
        rows = build_rows([snap('2026-11-29', before), snap('2026-11-30', after)])
        latest = [r for r in rows if r['observed'] == '2026-11-30']
        self.assertEqual([r['daily_decrease'] for r in latest], [0, 0, 0, 2, None])
        self.assertEqual([r['total_decrease'] for r in latest], [0, 0, 0, 2, 0])

    def test_two_dates_and_different_decreases_still_count(self):
        dates = ['2026-12-02', '2026-12-03', '2026-12-05']
        rows = build_rows([snap('2026-11-29', dict.fromkeys(dates, 12)),
                           snap('2026-11-30', dict(zip(dates, [6, 6, 5])))])
        self.assertEqual([r['daily_decrease'] for r in rows[-3:]], [6, 6, 7])

    def test_three_times_on_one_date_do_not_trigger_limit_cut(self):
        def observation(day, count):
            return {'date_from': day, 'slots': [
                {'key': '2026-12-02T' + time, 'available': count}
                for time in ['05:00', '06:00', '07:00']]}
        rows = build_rows([observation('2026-11-29', 12), observation('2026-11-30', 6)])
        self.assertEqual([r['daily_decrease'] for r in rows[-3:]], [6, 6, 6])

    def test_repeated_cuts_and_closure_keep_corrected_total(self):
        dates = ['2026-12-02', '2026-12-03', '2026-12-05']
        rows = build_rows([snap(day, dict.fromkeys(dates, count)) for day, count in
                           [('2026-11-27', 12), ('2026-11-28', 6), ('2026-11-29', 4)]]
                          + [snap('2026-11-30', {})])
        self.assertEqual([r['total_decrease'] for r in rows], [0] * 12)
        self.assertEqual([r['final_remaining'] for r in rows[-3:]], [4, 4, 4])

    def test_new_tail_baseline_zero_increases_and_missing(self):
        rows = build_rows([snap('2026-10-26', {'2027-04-25': 12}),
                           snap('2026-10-27', {'2027-04-25': 6, '2027-04-26': 19}),
                           snap('2026-10-28', {'2027-04-25': 0, '2027-04-26': 21}),
                           snap('2026-10-29', {})])
        self.assertEqual(rows[1]['daily_decrease'], 6)
        self.assertEqual(rows[2]['initial'], 19)
        self.assertIsNone(rows[2]['daily_decrease'])
        self.assertEqual(rows[3]['remaining'], 0)
        self.assertEqual(rows[3]['total_decrease'], 12)
        self.assertEqual(rows[4]['daily_decrease'], -2)
        self.assertIsNone(rows[5]['remaining'])
        self.assertIsNone(rows[5]['daily_decrease'])
        self.assertEqual(rows[5]['total_decrease'], 12)
        self.assertEqual(rows[5]['final_remaining'], 0)

    def test_daily_history_retains_last_known_count_after_closure(self):
        rows = build_rows([snap('2026-10-26', {'2026-10-29': 12}),
                           snap('2026-10-27', {'2026-10-29': 7}),
                           snap('2026-10-28', {}),
                           snap('2026-10-29', {})])
        for row in rows[-2:]:
            self.assertEqual(row['total_decrease'], 5)
            self.assertEqual(row['final_remaining'], 7)
            self.assertIsNone(row['daily_decrease'])

    def test_gap_is_not_called_daily_sales(self):
        rows = build_rows([snap('2026-10-26', {'2027-04-25': 12}), snap('2026-10-28', {'2027-04-25': 9})])
        self.assertIsNone(rows[-1]['daily_decrease'])
        self.assertEqual(rows[-1]['total_decrease'], 3)

    def test_full_calendar_includes_last_day(self):
        payload = {'timezone': 'Asia/Almaty', 'begin': '2026-10-27', 'end': '2027-04-26',
                   'schedule': {'2027-04-26': [{'type':'slot','time':'05:45','available_persons':12}]}}
        result = normalize(payload, datetime.fromisoformat('2026-10-26T09:00:00+05:00'), full_calendar=True)
        self.assertEqual(result['date_to'], '2027-04-26')
        self.assertEqual(len(result['slots']), 1)
        self.assertEqual(len(normalize(payload, datetime.fromisoformat('2026-10-26T09:00:00+05:00'))['slots']), 0)

    def test_retry_preserves_first_snapshot_and_daily_delivery(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'TELEGRAM_BOT_TOKEN':'123:test','TELEGRAM_CHAT_ID':'456','GITHUB_EVENT_NAME':'workflow_dispatch'}):
            collector = Mock(return_value=snap('2026-10-26', {'2027-04-25':12}))
            sender = Mock(side_effect=RuntimeError('send failed'))
            now = datetime.fromisoformat('2026-10-26T09:00:00+05:00')
            with self.assertRaises(RuntimeError):
                run(Path(tmp), now, collector, sender)
            self.assertTrue((Path(tmp)/'daily/2026-10-26.json').exists())
            sender = Mock()
            run(Path(tmp), now, collector, sender)
            run(Path(tmp), now, collector, sender)
            self.assertEqual(collector.call_count, 1)
            self.assertEqual(sender.call_count, 1)

