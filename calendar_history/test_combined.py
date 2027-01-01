import unittest
import json
import os
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from calendar_history.combined import merge_rows, report_text, GROUPS
from calendar_history.monitor import build_rows
from calendar_history import combined


def history(before, after):
    return build_rows([
        {'date_from': day, 'slots': [
            {'key': '2026-10-29T' + time, 'available': value}
            for time, value in slots]}
        for day, slots in [('2026-10-27', before), ('2026-10-28', after)]
    ])


class JointTests(unittest.TestCase):
    def test_mass_cut_is_not_reported_as_sales_or_changes(self):
        from calendar_history.combined import changed_departures
        snapshots = [{'date_from': day, 'slots': [
            {'key': f'2026-12-{departure:02}T08:00', 'available': count}
            for departure in (2, 3, 5)]}
            for day, count in [('2026-11-29', 12), ('2026-11-30', 6)]]
        rows = merge_rows([build_rows(snapshots)], '2026-11-30')
        current = {'yulia': rows, 'dmitry': []}
        self.assertEqual(changed_departures(current), [])
        self.assertEqual([r['total'] for r in rows], [0, 0, 0])
        self.assertNotIn('продано', report_text(current))

    def test_closed_time_and_guide_totals(self):
        yulia = merge_rows([history([('08:00',12),('09:00',12)], [('08:00',7)])], '2026-10-28')
        dmitry = merge_rows([history([('08:00',12)], [('08:00',9)])], '2026-10-28')
        text = report_text({'yulia': yulia, 'dmitry': dmitry})
        self.assertIn('Юлия — продано 5 мест (всего 5)', text)
        self.assertIn('Дмитрий — продано 3 места (всего 3)', text)
        self.assertNotIn('Всего —', text)
        self.assertEqual(text.count('29.10.2026:'), 1)

    def test_closure_only_and_new_time(self):
        rows = history([('08:00',12),('09:00',12)], [('08:00',12),('10:00',12)])
        self.assertEqual(merge_rows([rows], '2026-10-28')[0]['daily'], 0)

    def test_initial_does_not_invent_total(self):
        rows = merge_rows([history([('08:00',12)], [('08:00',10)])], '2026-10-28')
        text = report_text({'yulia': rows, 'dmitry': []})
        self.assertIn('Дмитрий — нет сравнения (всего —)', text)
        self.assertNotIn('Всего —', text)

    def test_each_guide_keeps_total_since_first_observation(self):
        from calendar_history.combined import interval_rows
        observations = ('2026-11-01T11:00', '2026-11-01T20:00', '2026-11-02T11:00')

        def latest(counts):
            snapshots = [
                {'date_from': observed[:10], 'checked_at': observed + ':00+05:00',
                 'observation_id': observed,
                 'slots': [{'key': '2026-12-04T08:00', 'available': count}]}
                for observed, count in zip(observations, counts)
            ]
            return merge_rows([interval_rows(snapshots)], observations[-1])

        for counts, cumulative in (([12, 12, 12], 0), ([12, 9, 9], 3)):
            with self.subTest(dmitry_counts=counts):
                text = report_text({'yulia': latest([12, 10, 8]), 'dmitry': latest(counts)})
                self.assertIn('Юлия — продано 2 места (всего 4)', text)
                self.assertIn(f'Дмитрий — продано 0 мест (всего {cumulative})', text)
                self.assertNotIn('Всего —', text)

    def test_added_places_reduce_the_same_guide_total(self):
        yulia = merge_rows([history([('08:00',12)], [('08:00',14)])], '2026-10-28')
        dmitry = merge_rows([history([('08:00',12)], [('08:00',12)])], '2026-10-28')
        text = report_text({'yulia': yulia, 'dmitry': dmitry})
        self.assertIn('Юлия — добавлено 2 места (всего -2)', text)
        self.assertIn('Дмитрий — продано 0 мест (всего 0)', text)

    def test_configuration(self):
        self.assertEqual([t['id'] for t in GROUPS[1]['tours']], [57434,85543,55575,54971])


class HistoricalScheduleTests(unittest.TestCase):
    def test_schedule_and_receipts(self):
        from datetime import datetime, timezone
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from calendar_history.combined import due_observation
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            morning = datetime(2026, 10, 28, 6, tzinfo=timezone.utc)
            evening = datetime(2026, 10, 28, 15, tzinfo=timezone.utc)
            self.assertIsNone(due_observation(morning.replace(hour=5, minute=59), directory))
            self.assertEqual(due_observation(morning, directory), '2026-10-28T11:00')
            (directory / 'telegram').mkdir()
            (directory / 'telegram/2026-10-28T11:00.json').write_text('{}')
            self.assertIsNone(due_observation(morning, directory))
            self.assertEqual(due_observation(evening, directory), '2026-10-28T20:00')
            (directory / 'telegram/2026-10-28T20:00.json').write_text('{}')
            self.assertIsNone(due_observation(evening, directory))

    def test_previous_measurement_not_previous_day(self):
        from calendar_history.combined import interval_rows
        snapshots = []
        for observed, counts in [('2026-10-27T11:00', [12, 12]),
                                 ('2026-10-27T20:00', [7]),
                                 ('2026-10-28T11:00', [5])]:
            snapshots.append({
                'date_from': observed[:10], 'checked_at': observed + ':00+05:00',
                'observation_id': observed,
                'slots': [{'key': '2026-10-29T0' + str(8+i) + ':00', 'available': count}
                          for i, count in enumerate(counts)]
            })
        rows = interval_rows(snapshots)
        self.assertEqual(merge_rows([rows], '2026-10-27T20:00')[0]['daily'], 5)
        self.assertEqual(merge_rows([rows], '2026-10-28T11:00')[0]['daily'], 2)

    def test_legacy_report_counts_as_morning_only(self):
        from datetime import datetime
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from calendar_history.combined import due_observation, TZ
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'telegram').mkdir()
            (directory / 'telegram/2026-10-27.json').write_text('{}')
            self.assertIsNone(due_observation(datetime(2026,10,27,14,tzinfo=TZ), directory))
            self.assertEqual(due_observation(datetime(2026,10,27,20,tzinfo=TZ), directory), '2026-10-27T20:00')


class ThreeHourlyTests(unittest.TestCase):
    def test_all_slots_in_local_time_and_utc(self):
        from datetime import datetime, timezone
        from calendar_history.combined import observation_id, TZ
        for hour in (8, 11, 14, 17, 20, 23):
            at = datetime(2026, 11, 3, hour, tzinfo=TZ)
            expected = f'2026-11-03T{hour:02}:00'
            with self.subTest(hour=hour):
                self.assertEqual(observation_id(at), expected)
                self.assertEqual(observation_id(at.astimezone(timezone.utc)), expected)
                self.assertEqual(observation_id(at.replace(minute=59, second=59)), expected)
        self.assertIsNone(observation_id(datetime(2026, 11, 3, 7, 59, 59, tzinfo=TZ)))
        self.assertIsNone(observation_id(datetime(2026, 11, 4, 0, tzinfo=TZ)))

    def test_one_delivery_per_slot_and_next_slot_is_due(self):
        from datetime import datetime
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from calendar_history.combined import due_observation, TZ
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'telegram').mkdir()
            for hour in (8, 11, 14, 17, 20, 23):
                at = datetime(2026, 11, 3, hour, tzinfo=TZ)
                obs = f'2026-11-03T{hour:02}:00'
                self.assertEqual(due_observation(at, directory), obs)
                (directory / 'telegram' / f'{obs}.json').write_text('{}')
                self.assertIsNone(due_observation(at.replace(minute=40), directory))

    def test_rollout_does_not_invent_earlier_missed_slots(self):
        from datetime import datetime
        from calendar_history.combined import observation_id, TZ
        self.assertIsNone(observation_id(datetime(2026, 11, 2, 8, tzinfo=TZ)))
        self.assertEqual(observation_id(datetime(2026, 11, 2, 17, tzinfo=TZ)), '2026-11-02T11:00')
        self.assertEqual(observation_id(datetime(2026, 11, 2, 23, tzinfo=TZ)), '2026-11-02T23:00')


class QuietCompletionTests(unittest.TestCase):
    def run_case(self, *, baseline=True, changed=False, fail_send=False, fail_collect=False, split=False):
        with TemporaryDirectory() as tmp:
            root=Path(tmp); directory=root/'data/calendar_history/joint'
            now=datetime.fromisoformat('2026-11-11T17:45:00+05:00')
            for group in GROUPS:
                for tour in group['tours']:
                    base=(root/'data/calendar_history'/str(tour['id']) if group['key']=='yulia'
                          else root/'data/calendar_history/dmitry/tours'/str(tour['id']))
                    if baseline:
                        path=base/'measurements/2026-11-11T14:00.json';path.parent.mkdir(parents=True)
                        path.write_text(json.dumps({'date_from':'2026-11-11','checked_at':'2026-11-11T14:05:00+05:00',
                            'observation_id':'2026-11-11T14:00','slots':[{'key':'2026-12-04T08:00','available':12}]}))
            def collect(tour, **kwargs):
                if fail_collect and tour['id']==51192:
                    raise RuntimeError('test collection failure')
                return {'experience_id':tour['id'],'date_from':'2026-11-11','date_to':'2027-04-26',
                    'checked_at':now.isoformat(),'slots':[{'key':'2026-12-04T08:00',
                    'available':10 if changed and tour['id']==51192 else 12}]}
            collector=Mock(side_effect=collect);sender=Mock()
            receipt=directory/'telegram/2026-11-11T17:00.json'
            with patch.object(combined,'ROOT',root),patch.object(combined,'DIRECTORY',directory),\
                    patch.dict(os.environ,{'TELEGRAM_BOT_TOKEN':'test','TELEGRAM_CHAT_ID':'test'} if changed else {},clear=True):
                if fail_send or fail_collect:
                    if fail_send: sender.side_effect=RuntimeError('test delivery failure')
                    with self.assertRaises(RuntimeError):
                        combined.run(now,collector,sender)
                    self.assertFalse(receipt.exists())
                    if fail_collect:
                        sender.assert_not_called()
                        return
                    sender.reset_mock(side_effect=True)
                if split:
                    with self.assertRaises(RuntimeError):
                        combined.run(now,collector,sender,deliver_only=True)
                    collector.assert_not_called()
                    sender.assert_not_called()
                    combined.run(now,collector,sender,collect_only=True)
                    self.assertFalse(receipt.exists())
                    sender.assert_not_called()
                    combined.run(now,collector,sender,deliver_only=True)
                else:
                    combined.run(now,collector,sender)
                combined.run(now,collector,sender)
            self.assertEqual(collector.call_count,7)
            evidence=json.loads(receipt.read_text())
            self.assertEqual(evidence['observation_id'],'2026-11-11T17:00')
            self.assertEqual(len(set(evidence['tours'])),7)
            self.assertTrue(evidence['delivery_complete'])
            self.assertEqual(evidence['changes_detected'],changed)
            self.assertEqual(evidence['delivery_required'],changed)
            self.assertTrue(json.loads((directory/'status.json').read_text())['ok'])
            self.assertTrue((root/'data/calendar_history/yulia/summary.csv').exists())
            if changed:
                sender.assert_called_once()
                self.assertIn('Юлия — продано 2 места',sender.call_args.args[2])
                self.assertNotIn('проверка выполнена',sender.call_args.args[2])
                self.assertEqual(evidence['notification'],'sent')
                self.assertEqual(evidence['sent_at'],evidence['completed_at'])
            else:
                sender.assert_not_called()
                self.assertEqual(evidence['notification'],'suppressed_no_changes')
                self.assertNotIn('sent_at',evidence)

    def test_unchanged_observation_is_saved_silently_once(self):
        self.run_case()

    def test_initial_baseline_does_not_send_a_status_message(self):
        self.run_case(baseline=False)

    def test_changes_still_send_the_original_guide_report_once(self):
        self.run_case(changed=True)

    def test_split_collection_sends_only_after_all_snapshots_are_saved(self):
        self.run_case(changed=True,split=True)

    def test_delivery_failure_keeps_immutable_measurements_for_retry(self):
        self.run_case(changed=True,fail_send=True)

    def test_partial_collection_cannot_be_certified_as_quiet_success(self):
        self.run_case(fail_collect=True)



class ClosureHistoryTests(unittest.TestCase):
    def test_screenshot_two_sales_and_two_closed_times_keep_total_two(self):
        from calendar_history.combined import interval_rows
        snapshots = [
            {'date_from': '2026-11-13', 'checked_at': '2026-11-13T23:46:14+05:00',
             'observation_id': '2026-11-13T23:00',
             'slots': [{'key': '2026-11-21T' + at, 'available': 6}
                       for at in ('05:15', '05:30', '05:45')]},
            {'date_from': '2026-11-14', 'checked_at': '2026-11-14T08:04:53+05:00',
             'observation_id': '2026-11-14T08:00',
             'slots': [{'key': '2026-11-21T05:45', 'available': 4}]},
        ]
        dmitry = merge_rows([interval_rows(snapshots)], '2026-11-14T08:00')
        self.assertEqual(dmitry[0]['daily'], 2)
        self.assertEqual(dmitry[0]['total'], 2)
        self.assertEqual(dmitry[0]['final_remaining'], '6 6 —')
        text = report_text({'yulia': [], 'dmitry': dmitry})
        self.assertIn('Дмитрий — продано 2 места (всего 2)', text)

    @staticmethod
    def snapshots(counts, departure='2026-12-04'):
        return [
            {'date_from': '2026-11-05', 'checked_at': f'2026-11-05T{hour:02}:00:00+05:00',
             'observation_id': f'2026-11-05T{hour:02}:00',
             'slots': [] if count is None else [
                 {'key': departure + 'T08:00', 'available': count}]}
            for hour, count in zip((8, 11, 14, 17, 20, 23), counts)
        ]

    def test_total_survives_repeated_closure_and_is_not_a_sale(self):
        from calendar_history.combined import interval_rows
        rows = interval_rows(self.snapshots([12, 8, None, None]))
        for row in rows[-2:]:
            self.assertIsNone(row['remaining'])
            self.assertIsNone(row['daily_decrease'])
            self.assertEqual(row['total_decrease'], 4)
            self.assertEqual(row['final_remaining'], 8)
        merged = merge_rows([rows], '2026-11-05T17:00')[0]
        self.assertEqual(merged['total'], 4)
        self.assertEqual(merged['final_remaining'], '8')
        self.assertFalse(merged['changed'])

    def test_reopening_then_reclosing_uses_latest_known_count(self):
        from calendar_history.combined import interval_rows
        rows = interval_rows(self.snapshots([12, 8, None, 9, 7, None]))
        self.assertIsNone(rows[3]['daily_decrease'])
        self.assertIsNone(rows[3]['final_remaining'])
        self.assertEqual(rows[3]['total_decrease'], 3)
        self.assertEqual(rows[4]['daily_decrease'], 2)
        self.assertEqual(rows[-1]['final_remaining'], 7)
        self.assertEqual(rows[-1]['total_decrease'], 5)

    def test_observed_zero_is_retained_as_zero(self):
        from calendar_history.combined import interval_rows
        rows = interval_rows(self.snapshots([12, 0, None]))
        self.assertEqual(rows[1]['daily_decrease'], 12)
        self.assertEqual(rows[1]['final_remaining'], 0)
        self.assertEqual(rows[-1]['final_remaining'], 0)
        self.assertEqual(rows[-1]['total_decrease'], 12)
        self.assertIsNone(rows[-1]['daily_decrease'])

    def test_past_date_finalizes_after_a_missed_departure_day(self):
        from calendar_history.combined import interval_rows
        snapshots = self.snapshots([12, 9], departure='2026-11-06')
        snapshots += [
            {'date_from': day, 'checked_at': day + 'T08:00:00+05:00',
             'observation_id': day + 'T08:00', 'slots': []}
            for day in ('2026-11-07', '2026-11-08')
        ]
        rows = interval_rows(snapshots)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[-1]['observed'], '2026-11-07T08:00')
        self.assertEqual(rows[-1]['final_remaining'], 9)
        self.assertEqual(rows[-1]['total_decrease'], 3)
        self.assertIsNone(rows[-1]['daily_decrease'])

