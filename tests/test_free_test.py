import os
import tempfile
import unittest

from bot import database


class FreeTestClaimTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = os.path.join(self.temp_dir.name, "hermes.db")
        database.init_db()

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_user_can_claim_only_once_even_after_expiry(self):
        self.assertTrue(database.claim_free_test(123, "trial_123_12345", 2000))
        self.assertFalse(database.claim_free_test(123, "trial_123_54321", 3000))
        self.assertTrue(database.complete_free_test(123, 44))
        self.assertEqual(len(database.get_due_free_tests(1999)), 0)
        self.assertEqual(len(database.get_due_free_tests(2000)), 1)
        self.assertTrue(database.mark_free_test_expired(123))
        self.assertFalse(database.claim_free_test(123, "trial_123_99999", 4000))

    def test_failed_provisioning_reservation_can_be_released(self):
        self.assertTrue(database.claim_free_test(456, "trial_456_12345", 2000))
        self.assertTrue(database.release_free_test_claim(456))
        self.assertTrue(database.claim_free_test(456, "trial_456_54321", 3000))

    def test_releasing_failed_trial_also_removes_its_local_subscription(self):
        database.add_or_update_user(789, "trialuser", "Trial User")
        self.assertTrue(database.claim_free_test(789, "trial_789_12345", 2000))
        subscription_id = database.save_subscription(
            789, None, "Trial 500MB", "trial_789_12345",
            "https://example.invalid/sub/trial", None
        )
        self.assertTrue(database.release_free_test_claim(789, subscription_id))
        self.assertIsNone(database.get_subscription(subscription_id))
        self.assertTrue(database.claim_free_test(789, "trial_789_54321", 3000))


if __name__ == "__main__":
    unittest.main()
