from datetime import date, datetime, timezone
import unittest

from desktop_app.local_work import taipei_today


class TaipeiDateTests(unittest.TestCase):
    def test_utc_midnight_boundary_uses_fixed_taipei_offset(self):
        self.assertEqual(taipei_today(datetime(2026, 9, 27, 15, 59, tzinfo=timezone.utc)), date(2026, 9, 27))
        self.assertEqual(taipei_today(datetime(2026, 9, 27, 16, 0, tzinfo=timezone.utc)), date(2026, 9, 28))
        with self.assertRaises(ValueError):
            taipei_today(datetime(2026, 9, 27))
