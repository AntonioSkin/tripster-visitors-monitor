import unittest
from datetime import datetime
from monthly_reports.monitor import reports, snapshot, count_from_text, tour_count_from_text, due, TZ


class MonthlyTests(unittest.TestCase):
    def test_approved_december_report(self):
        a, b = reports(snapshot('current'), snapshot('old'))
        self.assertIn('Антон — 6094 (+55)', a)
        self.assertIn('Всего — 18 483 (+223)', a)
        self.assertIn('=14 119 (+146)', b)
        self.assertIn('=6028 (+93)', b)
        self.assertIn('Наша доля 42% за интервал', b)
        self.assertNotIn('Ерсыдык', b)
        self.assertEqual(len(snapshot('current')['tours']), 20)
        self.assertEqual(len(snapshot('current')['guides']), 19)

    def test_next_report_uses_previous_snapshot_not_november(self):
        previous = snapshot('current')
        current = snapshot('current'); current['date'] = '2027-01-01'
        current['tours']['51584'] += 10; current['guides']['Антон'] += 10
        a, b = reports(current, previous)
        self.assertIn('Антон — 6104 (+10)', a)
        self.assertIn('Наша доля 100%', b)

    def test_ranks_by_current_total_including_group_sums(self):
        previous, current = snapshot('old'), snapshot('current')
        current['tours']['58568'] = 427
        previous['tours']['54971'] = 300
        current['guides']['Куаныш'] = 423
        current['guides']['Дима'] = 6000
        current['guides']['Антон'] = previous['guides']['Антон'] + 2000
        current['guides']['Юля'] = 11000
        a, b = reports(current, previous)
        self.assertLess(a.index('Юля инд — 427'), a.index('Дима Каинды — 421'))
        self.assertLess(b.index('Куаныш 423'), b.index('Гульзат 358'))
        self.assertLess(b.index('Юля и Дима 11000 + 6000'), b.index('Антон и Крис и Яна и Фил'))

    def test_zero_denominator(self):
        _, b = reports(snapshot('current'), snapshot('current'))
        self.assertIn('Наша доля не рассчитывается', b)

    def test_rendered_tour_header_does_not_use_profile_count(self):
        self.assertEqual(tour_count_from_text('609 отзывов\n6094 заказали\nАнтон\n8850 посетили'), 6094)
        with self.assertRaises(ValueError):
            tour_count_from_text('Пока нет отзывов\nАсем\n6 посетили')

    def test_profile_count_and_missing(self):
        self.assertEqual(count_from_text('952 отзыва\n8\u2009850 посетили\n3 года'), 8850)
        self.assertEqual(count_from_text('952отзыва8850посетили'), 8850)
        with self.assertRaises(ValueError):
            count_from_text('Пока нет данных')

    def test_local_monthly_gate_and_receipt(self):
        self.assertFalse(due(datetime(2027,1,1,11,59,tzinfo=TZ), None))
        self.assertTrue(due(datetime(2027,1,1,12,tzinfo=TZ), None))
        self.assertFalse(due(datetime(2027,1,1,12,tzinfo=TZ), {'ok': True}))
        self.assertTrue(due(datetime(2027,1,2,11,59,tzinfo=TZ), None))
        self.assertFalse(due(datetime(2027,1,2,12,tzinfo=TZ), None))
