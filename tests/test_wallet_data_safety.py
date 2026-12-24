import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

from bot import database


class WalletDataSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = os.path.join(self.temp_dir.name, "wallet-safety.db")
        database.init_db()

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_wallet_history_cannot_be_updated_or_deleted(self):
        conn = database.get_connection()
        conn.execute(
            """
            INSERT INTO wallet_transactions
            (user_id, amount, transaction_type, description, created_at)
            VALUES (101, 2500, 'topup', 'test topup', '2026-12-25 00:00:00')
            """
        )
        conn.commit()

        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("UPDATE wallet_transactions SET amount = 0 WHERE user_id = 101")
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM wallet_transactions WHERE user_id = 101")

        conn.close()
        self.assertEqual(database.get_wallet_balance(101), 2500)
        self.assertEqual(len(database.get_wallet_transactions(101)), 1)

    def test_startup_never_treats_missing_markers_as_permission_to_reset_database(self):
        source = Path(__file__).resolve().parents[1] / "app.py"
        app_source = source.read_text(encoding="utf-8")

        self.assertNotIn('os.remove("data/cafe_hermes.db")', app_source)
        self.assertNotIn('shutil.copyfile("config.defaults.json", "config.json")', app_source)
        self.assertIn("NEVER infer that missing setup markers mean this is a new bot.", app_source)
        self.assertIn("if not database_is_usable():", app_source)


if __name__ == "__main__":
    unittest.main()
