import os
import sqlite3
import tempfile
import unittest

from bot import database


class WalletTransactionPaginationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = os.path.join(self.temp_dir.name, "wallet.db")
        database.init_db()

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_transactions_are_returned_newest_first_in_pages(self):
        with sqlite3.connect(database.DB_PATH) as conn:
            for amount in range(1, 11):
                conn.execute(
                    """
                    INSERT INTO wallet_transactions
                    (user_id, amount, transaction_type, description, created_at)
                    VALUES (?, ?, 'topup', ?, ?)
                    """,
                    (123, amount, f"Transaction {amount}", f"2026-12-{amount:02d}"),
                )

        first_page = database.get_wallet_transactions(123, limit=9, offset=0)
        second_page = database.get_wallet_transactions(123, limit=9, offset=8)

        self.assertEqual(len(first_page), 9)
        self.assertEqual([row["amount"] for row in first_page[:8]], list(range(10, 2, -1)))
        self.assertEqual([row["amount"] for row in second_page], [2, 1])

    def test_pagination_never_returns_another_users_transactions(self):
        with sqlite3.connect(database.DB_PATH) as conn:
            conn.execute(
                """
                INSERT INTO wallet_transactions
                (user_id, amount, transaction_type, description, created_at)
                VALUES (456, 500, 'topup', 'Other user', '2026-12-01')
                """
            )

        self.assertEqual(database.get_wallet_transactions(123, limit=8), [])


if __name__ == "__main__":
    unittest.main()
