import os
import sqlite3
import tempfile
import unittest

from bot import database


class SubscriptionVisibilityMigrationTests(unittest.TestCase):
    def test_existing_subscription_rows_are_preserved_and_default_to_visible(self):
        temp_dir = tempfile.TemporaryDirectory()
        original_path = database.DB_PATH
        database.DB_PATH = os.path.join(temp_dir.name, "legacy.db")
        try:
            with sqlite3.connect(database.DB_PATH) as conn:
                conn.execute("""
                    CREATE TABLE subscriptions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL,
                        order_id INTEGER,
                        service_name TEXT,
                        username TEXT,
                        subscription_url TEXT,
                        config_text TEXT,
                        status TEXT DEFAULT 'active',
                        created_at TEXT,
                        updated_at TEXT
                    )
                """)
                conn.execute("""
                    INSERT INTO subscriptions (
                        user_id, order_id, service_name, username,
                        subscription_url, status
                    ) VALUES (100, 5, 'Legacy', 'customer_12345',
                              'https://vpn.example/sub/legacy', 'active')
                """)

            database.init_db()

            subscription = database.get_user_subscriptions(100)
            self.assertEqual(len(subscription), 1)
            self.assertEqual(subscription[0]["username"], "customer_12345")
            self.assertEqual(subscription[0]["hidden"], 0)

            with sqlite3.connect(database.DB_PATH) as conn:
                columns = {
                    row[1] for row in conn.execute(
                        "PRAGMA table_info(subscriptions)"
                    ).fetchall()
                }
            self.assertIn("hidden", columns)
        finally:
            database.DB_PATH = original_path
            temp_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
