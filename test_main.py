import os
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

with patch.dict(os.environ, BOT_TOKEN="123456:test", ALLOWED_USER_ID="42"):
    import main


class SubscriptionTests(unittest.TestCase):
    def test_schedule(self):
        for frequency, start, today, expected in [
            ("daily", "2024-01-01", "2024-01-10", "2024-01-10"),
            ("weekly", "2024-01-01", "2024-01-08", "2024-01-08"),
            ("weekly", "2024-01-01", "2024-01-09", "2024-01-15"),
            ("monthly", "2024-01-31", "2024-02-01", "2024-02-29"),
            ("yearly", "2024-02-29", "2025-01-01", "2025-02-28"),
        ]:
            with self.subTest(frequency=frequency, today=today):
                result = main.next_charge(date.fromisoformat(start), frequency, date.fromisoformat(today))
                self.assertEqual(result.isoformat(), expected)

    def test_storage(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(
            main, "DB_PATH", os.path.join(folder, "test.db")
        ):
            main.init_db()
            key = main.add_sub(42, "Demo", Decimal("9.99"), "EUR", date.today(), "monthly")
            self.assertEqual(main.list_subs(42)[0][1:4], ("Demo", "9.99", "EUR"))
            self.assertFalse(main.delete_sub(43, key))
            self.assertTrue(main.delete_sub(42, key))
            self.assertEqual(main.list_subs(42), [])
