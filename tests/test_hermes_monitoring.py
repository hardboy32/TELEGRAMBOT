import os
import tempfile
import unittest

from bot import database
from bot.hermes import select_traffic_threshold


class HermesMonitoringTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = os.path.join(self.temp_dir.name, "hermes.db")
        database.init_db()

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_only_five_percent_traffic_threshold_is_used(self):
        self.assertIsNone(select_traffic_threshold(50))
        self.assertIsNone(select_traffic_threshold(20))
        self.assertIsNone(select_traffic_threshold(10))
        self.assertEqual(select_traffic_threshold(5), 5)
        self.assertEqual(select_traffic_threshold(3), 5)
        self.assertEqual(select_traffic_threshold(0), 5)

    def test_subscription_alert_is_claimed_only_once_and_can_be_released(self):
        user_id = 123
        database.add_or_update_user(user_id, "tester", "Tester")
        subscription_id = database.save_subscription(
            user_id, 1, "10GB", "tester_12345",
            "https://example.invalid/sub/tester", None
        )
        self.assertTrue(database.claim_subscription_alert(subscription_id, "traffic_5"))
        self.assertFalse(database.claim_subscription_alert(subscription_id, "traffic_20"))
        database.release_subscription_alert(subscription_id, "traffic_20")
        self.assertTrue(database.claim_subscription_alert(subscription_id, "traffic_20"))
        database.clear_subscription_alerts(subscription_id)
        self.assertTrue(database.claim_subscription_alert(subscription_id, "traffic_20"))


if __name__ == "__main__":
    unittest.main()
