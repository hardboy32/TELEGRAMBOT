import os
import tempfile
import unittest

from bot import database
from bot.hermes import _parse_expire, select_traffic_threshold


class HermesMonitoringTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = os.path.join(self.temp_dir.name, "hermes.db")
        database.init_db()

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_traffic_thresholds_are_staged_without_bursting(self):
        self.assertIsNone(select_traffic_threshold(50))
        self.assertEqual(select_traffic_threshold(18), 20)
        self.assertEqual(select_traffic_threshold(8), 10)
        self.assertEqual(select_traffic_threshold(3), 5)
        self.assertEqual(select_traffic_threshold(0), 5)

    def test_expiry_parser_accepts_unix_and_iso_values(self):
        self.assertIsNotNone(_parse_expire(1900000000))
        self.assertIsNotNone(_parse_expire("2030-01-01T00:00:00Z"))
        self.assertIsNone(_parse_expire(None))
        self.assertIsNone(_parse_expire("not-a-date"))

    def test_subscription_alert_is_claimed_only_once_and_can_be_released(self):
        user_id = 123
        database.add_or_update_user(user_id, "tester", "Tester")
        subscription_id = database.save_subscription(
            user_id, 1, "10GB", "tester_12345",
            "https://example.invalid/sub/tester", None
        )
        self.assertTrue(database.claim_subscription_alert(subscription_id, "traffic_20"))
        self.assertFalse(database.claim_subscription_alert(subscription_id, "traffic_20"))
        database.release_subscription_alert(subscription_id, "traffic_20")
        self.assertTrue(database.claim_subscription_alert(subscription_id, "traffic_20"))
        database.clear_subscription_alerts(subscription_id)
        self.assertTrue(database.claim_subscription_alert(subscription_id, "traffic_20"))


if __name__ == "__main__":
    unittest.main()
