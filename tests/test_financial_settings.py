import os
import tempfile
import unittest

from bot import database


class FinancialSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = os.path.join(self.temp_dir.name, "financial.db")
        database.init_db()
        database.add_or_update_user(100, "partner", "Partner")

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_wallet_reward_default_is_ten_percent_and_can_be_disabled(self):
        self.assertEqual(database.get_wallet_bonus_percent(), 10)
        database.set_setting("wallet_bonus_percent", 25)
        self.assertEqual(database.get_wallet_bonus_percent(), 25)
        database.set_setting("wallet_bonus_enabled", 0)
        self.assertEqual(database.get_wallet_bonus_percent(), 0)
        database.set_setting("wallet_bonus_enabled", 1)
        self.assertEqual(database.get_wallet_bonus_percent(), 25)

    def test_partner_discount_default_is_fifteen_and_is_configurable(self):
        database.add_partner(100, created_by=9)
        self.assertEqual(database.get_partner_discount_percent(100), 15)
        database.set_setting("partner_discount_percent", 30)
        self.assertEqual(database.get_partner_discount_percent(100), 30)
        database.set_setting("partner_discount_enabled", 0)
        self.assertEqual(database.get_partner_discount_percent(100), 0)
        database.set_setting("partner_discount_enabled", 1)
        self.assertEqual(database.get_partner_discount_percent(100), 30)

    def test_wallet_topup_does_not_add_bonus_when_switch_is_off(self):
        database.set_setting("wallet_bonus_enabled", 0)
        invoice_id = database.create_wallet_topup_invoice(100, 100000)
        database.set_invoice_receipt(invoice_id, "receipt")
        self.assertTrue(database.mark_invoice_paid(invoice_id, created_by=9))
        self.assertEqual(database.get_wallet_balance(100), 100000)
        types = [x["transaction_type"] for x in database.get_wallet_transactions(100)]
        self.assertEqual(types, ["topup"])

    def test_purchase_cashback_does_not_credit_when_switch_is_off(self):
        database.set_setting("wallet_bonus_enabled", 0)
        order_id = database.create_order(
            user_id=100, service_id=None, service_name="Test",
            order_type="buy", username="partner", original_price=100000,
            discount_percent=0, final_price=100000
        )
        database.set_receipt(order_id, "receipt")
        self.assertTrue(database.approve_order(order_id))
        database.save_subscription(
            user_id=100, order_id=order_id, service_name="Test",
            username="partner", subscription_url="https://example.invalid/sub/partner",
            config_text=None
        )
        self.assertEqual(database.credit_order_cashback(order_id), 0)
        self.assertEqual(database.get_wallet_balance(100), 0)

    def test_financial_summary_supports_older_paid_invoices(self):
        invoice_id = database.create_invoice(100, "Legacy invoice", 70000)
        self.assertTrue(database.set_invoice_receipt(invoice_id, "legacy-invoice-receipt"))
        self.assertTrue(database.mark_invoice_paid(invoice_id, created_by=9))
        conn = database.get_connection()
        conn.execute(
            "UPDATE invoices SET paid_amount = 0 WHERE id = ?",
            (invoice_id,)
        )
        conn.commit()
        conn.close()

        summary = database.get_user_financial_summary(100)
        self.assertEqual(summary["invoice_paid_total"], 70000)
        history, count = database.get_user_financial_history(100, limit=10)
        legacy_invoice = next(item for item in history if item["entry_type"] == "invoice")
        self.assertEqual(int(legacy_invoice["amount"]), 70000)
        self.assertEqual(count, 1)

    def test_financial_report_includes_wallet_orders_and_invoice_payments(self):
        database.adjust_wallet_balance(100, 200000, "funding", 9)
        database.create_wallet_order(
            user_id=100, service_id=None, service_name="Wallet order",
            order_type="buy", username="partner", original_price=50000,
            discount_percent=0, final_price=50000, volume_gb=10
        )
        invoice_id = database.create_invoice(100, "Service invoice", 70000)
        self.assertTrue(database.set_invoice_receipt(invoice_id, "service-invoice-receipt"))
        self.assertTrue(database.mark_invoice_paid(invoice_id, created_by=9))
        summary = database.get_user_financial_summary(100)
        self.assertEqual(summary["wallet_spent"], 50000)
        self.assertEqual(summary["invoice_paid_total"], 70000)
        self.assertEqual(summary["balance"], 150000)
        entries, total = database.get_user_financial_history(100, limit=2, offset=0)
        # One visible row per business event; the wallet debit is folded into
        # the order and the invoice payment into its invoice.
        self.assertEqual(total, 3)
        self.assertEqual(len(entries), 2)
        all_entries, total_again = database.get_user_financial_history(100, limit=10)
        self.assertEqual(total_again, 3)
        self.assertEqual({entry["entry_type"] for entry in all_entries}, {"wallet", "order", "invoice"})
        wallet_order = next(entry for entry in all_entries if entry["entry_type"] == "order")
        self.assertEqual(wallet_order["method"], "wallet")
        self.assertEqual(int(wallet_order["amount"]), 50000)


if __name__ == "__main__":
    unittest.main()
