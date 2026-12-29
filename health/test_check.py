import unittest
import tempfile
import json
from pathlib import Path
from datetime import datetime
from health.check import assess, notifications, TZ

class HealthTests(unittest.TestCase):
    def test_three_hour_deadlines_and_midnight_rollover(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertNotIn('3:2026-11-03T08:00', assess(root, datetime(2026,11,3,9,59,tzinfo=TZ)))
            self.assertIn('3:2026-11-03T08:00', assess(root, datetime(2026,11,3,10,tzinfo=TZ)))
            self.assertNotIn('3:2026-11-03T14:00', assess(root, datetime(2026,11,3,15,59,tzinfo=TZ)))
            self.assertIn('3:2026-11-03T14:00', assess(root, datetime(2026,11,3,16,tzinfo=TZ)))
            self.assertNotIn('3:2026-11-03T23:00', assess(root, datetime(2026,11,4,0,59,tzinfo=TZ)))
            checks = assess(root, datetime(2026,11,4,1,tzinfo=TZ))
            self.assertIn('3:2026-11-03T23:00', checks)
            self.assertNotIn('4:2026-11-03T23:00', checks)
            self.assertNotIn('3:2026-11-02T17:00', assess(root, datetime(2026,11,3,10,tzinfo=TZ)))

    def test_late_last_slot_uses_next_day_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt = root / 'data/calendar_history/joint/telegram/2026-11-03T23:00.json'
            receipt.parent.mkdir(parents=True)
            receipt.write_text(json.dumps({'sent_at': '2026-11-04T00:30:00+05:00'}))
            now = datetime(2026,11,4,1,30,tzinfo=TZ)
            self.assertNotIn('3:2026-11-03T23:00:late', assess(root, now))
            receipt.write_text(json.dumps({'sent_at': now.isoformat()}))
            self.assertIn('3:2026-11-03T23:00:late', assess(root, now))

    def test_quiet_completion_keeps_deadline_and_does_not_require_a_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt = root / 'data/calendar_history/joint/telegram/2026-11-03T23:00.json'
            receipt.parent.mkdir(parents=True)
            evidence = {'notification': 'suppressed_no_changes', 'changes_detected': False,
                        'delivery_required': False, 'delivery_complete': True,
                        'completed_at': '2026-11-04T00:30:00+05:00'}
            receipt.write_text(json.dumps(evidence))
            now = datetime(2026,11,4,1,30,tzinfo=TZ)
            key = '3:2026-11-03T23:00'
            checks = assess(root, now)
            self.assertTrue(checks[key][1])
            self.assertNotIn(key + ':late', checks)
            evidence['completed_at'] = now.isoformat()
            receipt.write_text(json.dumps(evidence))
            self.assertIn(key + ':late', assess(root, now))
            evidence['delivery_complete'] = False
            receipt.write_text(json.dumps(evidence))
            self.assertFalse(assess(root, now)[key][1])

    def test_deadlines_and_retry_grace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before = assess(root, datetime(2026,10,27,12,59,tzinfo=TZ))
            self.assertNotIn('1:2026-10-27', before)
            self.assertNotIn('3:2026-10-27T11:00', before)
            after = assess(root, datetime(2026,10,27,13,tzinfo=TZ))
            self.assertFalse(after['1:2026-10-27'][1])
            self.assertFalse(after['3:2026-10-27T11:00'][1])
            self.assertNotIn('3:2026-10-27T20:00', after)
            late = assess(root, datetime(2026,10,27,22,tzinfo=TZ))
            self.assertIn('3:2026-10-27T20:00', late)

    def test_visitors_accept_expanded_snapshot_but_reject_missing_planned_tour(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            day = '2026-12-29'
            now = datetime(2026, 12, 29, 13, 21, tzinfo=TZ)
            snapshot = root / f'data/daily/{day}.json'
            receipt = root / f'data/telegram/{day}.json'
            snapshot.parent.mkdir(parents=True)
            receipt.parent.mkdir(parents=True)
            (root / 'excursions.json').write_text(json.dumps([{'id': 1}]))
            receipt.write_text(json.dumps({'sent_at': f'{day}T08:52:00+05:00'}))
            rows = [
                {'id': 1, 'status': 'ok', 'visitors': 10},
                {'id': 2, 'status': 'ok', 'visitors': 0, 'guide': 'Юлия'},
            ]
            key = f'1:{day}'
            snapshot.write_text(json.dumps({'results': rows}))
            check = assess(root, now)[key]
            self.assertTrue(check[1])
            self.assertEqual(notifications({key: check}, {}, now), [])
            snapshot.write_text(json.dumps({'results': rows, 'expected_ids': [1, 2]}))
            self.assertTrue(assess(root, now)[key][1])
            snapshot.write_text(json.dumps({'results': rows[:1], 'expected_ids': [1, 2]}))
            check = assess(root, now)[key]
            self.assertFalse(check[1])
            self.assertIn('сбор данных', notifications({key: check}, {}, now)[0])

    def test_seat_freshness(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'data/seats').mkdir(parents=True)
            (root / 'data/seats/state.json').write_text(json.dumps({'last_success':'2026-10-27T12:00:00+05:00'}))
            self.assertTrue(assess(root, datetime(2026,10,27,13,30,tzinfo=TZ))['2:51584'][1])
            self.assertFalse(assess(root, datetime(2026,10,27,13,31,tzinfo=TZ))['2:51584'][1])

    def test_no_duplicate_and_recovery(self):
        state = {}
        now = datetime(2026,10,27,22,tzinfo=TZ)
        failed = {'1:2026-10-27':('Task',False,'interval','сбор данных')}
        ok = {'1:2026-10-27':('Task',True,'interval','сбор данных')}
        self.assertEqual(len(notifications(failed,state,now)),1)
        self.assertEqual(notifications(failed,state,now),[])
        self.assertEqual(len(notifications(ok,state,now)),1)
        self.assertEqual(notifications(ok,state,now),[])

    def test_task_two_service_alerts_and_legacy_recovery_are_silent(self):
        now = datetime(2026,10,28,20,tzinfo=TZ)
        state = {f'2:{tour}': 'failed' for tour in (51584,51691,83542,103689)}
        for ok in (False, True, False):
            checks = {key: ('Задача 2', ok, 'interval', 'сбор данных') for key in state}
            self.assertEqual(notifications(checks, state, now), [])
            self.assertTrue(all(value == ('ok' if ok else 'failed') for value in state.values()))

    def test_task_five_health_and_recovery_use_the_separate_external_channel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = datetime(2026,10,29,12,tzinfo=TZ)
            checks = assess(root, now)
            self.assertFalse(checks['5:closures'][1])
            state = {}
            self.assertEqual(notifications({'5:closures': checks['5:closures']}, state, now), [])
            (root / 'data/closures').mkdir(parents=True)
            (root / 'data/closures/completed.json').write_text(json.dumps({'completed_at': now.isoformat()}))
            check = assess(root, now)['5:closures']
            self.assertTrue(check[1])
            self.assertEqual(notifications({'5:closures': check}, state, now), [])
            self.assertEqual(state['5:closures'], 'ok')


