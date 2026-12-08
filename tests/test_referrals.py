import os
import tempfile
import unittest
from unittest.mock import AsyncMock

from bot import database
from bot.referrals import record_successful_purchase


class ReferralProvisioningTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = os.path.join(self.temp_dir.name, "referrals.db")
        database.init_db()

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def _add_user(self, user_id, referral_by=None):
        database.add_or_update_user(user_id, f"user{user_id}", f"User {user_id}")
        if referral_by is not None:
            conn = database.get_connection()
            conn.execute(
                "UPDATE users SET referral_by = ? WHERE id = ?",
                (referral_by, user_id),
            )
            conn.commit()
            conn.close()

    async def test_referral_is_recorded_only_once_per_invited_user(self):
        self._add_user(200)
        self._add_user(100, referral_by=200)
        client = AsyncMock()

        self.assertTrue(await record_successful_purchase(client, 100, 1))
        self.assertFalse(await record_successful_purchase(client, 100, 2))
        self.assertEqual(database.get_referral_count(200), 1)
        self.assertEqual(database.get_referral_reward_count(200), 0)

    async def test_fifth_successful_referral_creates_ten_gb_reward(self):
        self._add_user(200)
        client = AsyncMock()

        for invited_id in range(101, 106):
            self._add_user(invited_id, referral_by=200)
            self.assertTrue(
                await record_successful_purchase(client, invited_id, invited_id)
            )

        self.assertEqual(database.get_referral_count(200), 5)
        self.assertEqual(database.get_referral_reward_count(200), 1)
        client.send_message.assert_awaited_once()
        self.assertIn("10GB", client.send_message.await_args.args[1])


if __name__ == "__main__":
    unittest.main()
