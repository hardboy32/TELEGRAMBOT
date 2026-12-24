import asyncio
import os
import sqlite3
import tempfile
import unittest

from bot import database
from bot.hermes_panel import (
    HermesPanelClient, extract_user_data, extract_subscription_url
)
from bot.helpers import append_username_suffix, format_jalpanel_datetime, calc, payment_receipt_token
from bot.messages import custom_volume_quote_lines, order_text, payment


class JalaliDateTests(unittest.TestCase):
    def test_formats_gregorian_timestamp_as_jalpanel_date(self):
        self.assertEqual(
            format_jalpanel_datetime("2026-12-09 03:42:18"),
            "1405/09/18 - 03:42"
        )


class UserMessageTests(unittest.TestCase):
    def test_custom_volume_preview_shows_partner_discount_before_username(self):
        lines = custom_volume_quote_lines(200, 4500, 15)
        self.assertIn("💵 قیمت اصلی: 900,000 تومان", lines)
        self.assertIn("🤝 تخفیف: 15٪", lines)
        self.assertIn("💸 مبلغ تخفیف: 135,000 تومان", lines)
        self.assertIn("✅ مبلغ قابل پرداخت: 765,000 تومان", lines)
        self.assertNotIn("💵 مبلغ کل: 900,000 تومان", lines)
        regular_lines = custom_volume_quote_lines(200, 4500, 0)
        self.assertIn("✅ مبلغ قابل پرداخت: 900,000 تومان", regular_lines)
        self.assertFalse(any("تخفیف" in line for line in regular_lines))

    def test_order_preview_instructions_match_payment_method_buttons(self):
        service = {"id": 1, "name": "Test", "volume_gb": 10, "price": 70000}
        purchase_text = order_text(service, "user_12345", 0, 70000, "buy")
        renew_text = order_text(service, "user_12345", 0, 70000, "renew")
        self.assertIn("روش پرداخت موردنظر را انتخاب کنید", purchase_text)
        self.assertIn("روش پرداخت موردنظر را انتخاب کنید", renew_text)
        self.assertNotIn("تأیید خرید", purchase_text)
        self.assertNotIn("تأیید تمدید", renew_text)

    def test_invoice_receipt_action_tokens_change_with_receipt(self):
        self.assertNotEqual(
            payment_receipt_token("stored-receipt-one"),
            payment_receipt_token("stored-receipt-two")
        )

    def test_payment_details_are_html_escaped(self):
        content = payment("1234<&", "A&B <VIP>")
        self.assertIn("1234&lt;&amp;", content)
        self.assertIn("A&amp;B &lt;VIP&gt;", content)


class SubscriptionQrTests(unittest.TestCase):
    def test_subscription_qr_is_a_png_image_for_the_exact_subscription_url(self):
        from bot.qr import subscription_qr_file

        qr_file = subscription_qr_file("https://vpn.example/sub/pari_12345")
        self.assertEqual(qr_file.read(8), bytes([137, 80, 78, 71, 13, 10, 26, 10]))
        qr_file.close()

    def test_subscription_qr_rejects_non_http_links(self):
        from bot.qr import subscription_qr_file

        with self.assertRaises(ValueError):
            subscription_qr_file("not-a-subscription-link")


class UsernameSuffixTests(unittest.TestCase):
    def test_appends_exactly_two_digits_and_normalizes_case(self):
        self.assertEqual(append_username_suffix("Pari", "12"), "pari12")

    def test_rejects_base_name_that_would_exceed_panel_limit(self):
        with self.assertRaises(ValueError):
            append_username_suffix("a" * 31, "12")

    def test_rejects_suffix_that_is_not_exactly_two_digits(self):
        with self.assertRaises(ValueError):
            append_username_suffix("pari", "1234")


class PaymentSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = os.path.join(self.temp_dir.name, "test.db")
        database.init_db()
        database.add_or_update_user(100, "customer", "Customer")
        database.add_customer_ledger_entry(100, 500, "opening debt")

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def _order(self, user_id=100):
        return database.create_order(
            user_id=user_id, service_id=None, service_name="Test",
            order_type="buy", username="customer", original_price=1000,
            discount_percent=0, final_price=1000
        )

    def test_rejected_invoice_receipt_can_be_replaced_without_losing_partial_payments(self):
        invoice_id = database.create_wallet_topup_invoice(100, 5000)
        self.assertTrue(database.set_invoice_receipt(invoice_id, "first-receipt", "first-unique"))
        first = database.record_invoice_partial_payment(invoice_id, 1000, created_by=9)
        self.assertFalse(first["completed"])

        self.assertTrue(database.set_invoice_receipt(invoice_id, "bad-receipt", "bad-unique"))
        self.assertTrue(database.reject_invoice_receipt(invoice_id))
        invoice = database.get_invoice(invoice_id)
        self.assertEqual(invoice["status"], "pending")
        self.assertIsNone(invoice["receipt_file_id"])
        self.assertEqual(invoice["paid_amount"], 1000)
        self.assertFalse(database.reject_invoice_receipt(invoice_id))
        self.assertFalse(database.mark_invoice_paid(invoice_id, created_by=10))
        self.assertFalse(database.set_invoice_receipt(invoice_id, "reused", "bad-unique"))

        self.assertTrue(database.set_invoice_receipt(invoice_id, "new-receipt", "new-unique"))
        self.assertTrue(database.mark_invoice_paid(invoice_id, created_by=9))
        self.assertEqual(
            [item["amount"] for item in database.get_invoice_payments(invoice_id)],
            [1000, 4000]
        )
        self.assertEqual(database.get_wallet_balance(100), 5500)

    def test_stale_invoice_receipt_actions_cannot_affect_a_new_receipt(self):
        invoice_id = database.create_wallet_topup_invoice(100, 5000)
        self.assertTrue(database.set_invoice_receipt(invoice_id, "old-receipt"))
        self.assertTrue(database.reject_invoice_receipt(
            invoice_id, expected_file_id="old-receipt"
        ))
        self.assertTrue(database.set_invoice_receipt(invoice_id, "new-receipt"))
        self.assertFalse(database.reject_invoice_receipt(
            invoice_id, expected_file_id="old-receipt"
        ))
        self.assertFalse(database.mark_invoice_paid(
            invoice_id, created_by=9, expected_receipt_file_id="old-receipt"
        ))
        self.assertIsNone(database.record_invoice_partial_payment(
            invoice_id, 1000, created_by=9,
            expected_receipt_file_id="old-receipt"
        ))
        self.assertEqual(database.get_invoice(invoice_id)["receipt_file_id"], "new-receipt")
        self.assertTrue(database.mark_invoice_paid(
            invoice_id, created_by=9, expected_receipt_file_id="new-receipt"
        ))

    def test_pending_invoice_queue_only_returns_receipts_ready_for_review(self):
        database.add_or_update_user(101, "second", "Second")
        ready = database.create_wallet_topup_invoice(100, 5000)
        waiting = database.create_wallet_topup_invoice(101, 7000)
        self.assertTrue(database.set_invoice_receipt(ready, "ready-receipt"))
        self.assertEqual(
            [item["id"] for item in database.get_pending_payment_invoices()],
            [ready]
        )
        self.assertEqual(database.get_invoice(waiting)["status"], "pending")

    def test_user_can_be_blocked_and_unblocked(self):
        self.assertFalse(database.is_user_blocked(100))
        self.assertTrue(database.set_user_blocked(100, True))
        self.assertTrue(database.is_user_blocked(100))
        self.assertEqual(database.get_user(100)["is_blocked"], 1)
        self.assertTrue(database.set_user_blocked(100, False))
        self.assertFalse(database.is_user_blocked(100))

    def test_receipts_waiting_for_review_cannot_be_overwritten(self):
        order_id = self._order()
        self.assertTrue(database.set_receipt(order_id, "first-order-receipt", "first-order-unique"))
        self.assertFalse(database.set_receipt(order_id, "second-order-receipt", "second-order-unique"))
        self.assertEqual(database.get_order(order_id)["receipt_file_id"], "first-order-receipt")

        database.add_or_update_user(101, "second", "Second")
        invoice_id = database.create_wallet_topup_invoice(101, 5000)
        self.assertTrue(database.set_invoice_receipt(invoice_id, "first-invoice-receipt", "first-invoice-unique"))
        self.assertFalse(database.set_invoice_receipt(invoice_id, "second-invoice-receipt", "second-invoice-unique"))
        self.assertEqual(database.get_invoice(invoice_id)["receipt_file_id"], "first-invoice-receipt")

    def test_receipt_can_be_approved_only_once_for_multiple_admins(self):
        order_id = self._order()
        self.assertTrue(database.set_receipt(order_id, "receipt-once", "unique-once"))
        self.assertTrue(database.approve_order(order_id, created_by=9))
        self.assertFalse(database.approve_order(order_id, created_by=10))
        self.assertEqual(database.get_order(order_id)["status"], "approved")
        self.assertEqual(database.get_due_receipt_orders(0), [])

    def test_receipt_submission_time_controls_auto_approval_due_list(self):
        order_id = self._order()
        self.assertTrue(database.set_receipt(order_id, "receipt-file", "receipt-unique"))
        order = database.get_order(order_id)
        self.assertTrue(order.get("receipt_submitted_at"))
        due_immediately = database.get_due_receipt_orders(0)
        self.assertIn(order_id, [item["id"] for item in due_immediately])
        due_after_30_minutes = database.get_due_receipt_orders(30)
        self.assertNotIn(order_id, [item["id"] for item in due_after_30_minutes])

    def test_database_commit_schedules_remote_backup(self):
        from unittest.mock import patch

        with patch("bot.remote_storage.schedule_sync") as schedule:
            conn = database.get_connection()
            conn.execute("INSERT INTO settings (key, value) VALUES ('backup_test', '1')")
            conn.commit()
            conn.close()
        schedule.assert_called_once()

    def test_order_volume_is_persisted_for_remote_provisioning(self):
        order_id = database.create_order(
            user_id=100, service_id=None, service_name="Custom 50GB",
            order_type="buy", username="customer", original_price=350000,
            discount_percent=0, final_price=350000, volume_gb=50
        )
        self.assertEqual(database.get_order(order_id)["volume_gb"], 50)

    def test_new_invoices_ignore_retired_customer_ledger(self):
        invoice_id = database.create_invoice(100, "New invoice", 2500)
        invoice = database.get_invoice(invoice_id)
        self.assertEqual(invoice["balance_before"], 0)
        self.assertEqual(invoice["total_amount"], 2500)

    def test_wallet_topup_partial_payment_credits_wallet_when_completed(self):
        invoice_id = database.create_wallet_topup_invoice(100, 500000)
        self.assertTrue(database.set_invoice_receipt(invoice_id, "topup-receipt"))
        result = database.record_invoice_partial_payment(
            invoice_id, 500000, created_by=9
        )
        self.assertTrue(result["completed"])
        self.assertEqual(database.get_wallet_balance(100), 550000)

    def test_approving_card_order_does_not_grant_wallet_topup_bonus(self):
        order_id = self._order()
        self.assertTrue(database.set_receipt(order_id, "card-receipt"))
        self.assertTrue(database.approve_order(order_id))
        self.assertEqual(database.get_wallet_balance(100), 0)

    def test_card_purchase_cashback_is_credited_after_activation_and_only_once(self):
        order_id = self._order()
        self.assertTrue(database.set_receipt(order_id, "card-receipt"))
        self.assertTrue(database.approve_order(order_id))

        # Approving the receipt alone must not grant cashback.
        self.assertEqual(database.credit_order_cashback(order_id), 0)
        self.assertEqual(database.get_wallet_balance(100), 0)

        database.save_subscription(
            user_id=100, order_id=order_id, service_name="Test",
            username="customer", subscription_url="https://example.invalid/sub/customer",
            config_text=None
        )
        self.assertEqual(database.credit_order_cashback(order_id, created_by=9), 100)
        self.assertEqual(database.credit_order_cashback(order_id, created_by=9), 0)
        self.assertEqual(database.get_wallet_balance(100), 100)

        transactions = database.get_wallet_transactions(100)
        cashback = [item for item in transactions if item["transaction_type"] == "cashback"]
        self.assertEqual(len(cashback), 1)
        self.assertEqual(cashback[0]["reference_id"], order_id)

    def test_wallet_purchase_does_not_receive_cashback_after_activation(self):
        database.adjust_wallet_balance(100, 5000, "test wallet funding", 9)
        order_id = database.create_wallet_order(
            user_id=100, service_id=None, service_name="Wallet test",
            order_type="buy", username="customer", original_price=2000,
            discount_percent=0, final_price=2000, volume_gb=10
        )
        self.assertEqual(database.get_wallet_balance(100), 3000)

        database.save_subscription(
            user_id=100, order_id=order_id, service_name="Wallet test",
            username="customer", subscription_url="https://example.invalid/sub/customer",
            config_text=None
        )
        self.assertEqual(database.credit_order_cashback(order_id), 0)
        self.assertEqual(database.get_wallet_balance(100), 3000)
        cashback = [
            item for item in database.get_wallet_transactions(100)
            if item["transaction_type"] == "cashback"
        ]
        self.assertEqual(cashback, [])

    def test_same_payment_receipt_cannot_be_reused_for_orders_or_wallet_topups(self):
        invoice_id = database.create_wallet_topup_invoice(100, 5000)
        self.assertTrue(database.set_invoice_receipt(
            invoice_id, "archived-topup-file", "telegram-photo-unique-1"
        ))
        self.assertFalse(database.set_invoice_receipt(
            invoice_id, "archived-topup-file-copy", "telegram-photo-unique-1"
        ))
        self.assertTrue(database.mark_invoice_paid(invoice_id, created_by=9))

        first_order = self._order()
        second_order = self._order()
        self.assertFalse(database.set_receipt(
            first_order, "archived-order-replay", "telegram-photo-unique-1"
        ))
        self.assertTrue(database.set_receipt(
            first_order, "archived-file-2", "telegram-photo-unique-2"
        ))
        self.assertFalse(database.set_receipt(
            second_order, "archived-file-3", "telegram-photo-unique-2"
        ))

        # A receipt is globally unique across customer orders and top-up invoices.
        other_user_invoice = database.create_wallet_topup_invoice(101, 6000)
        self.assertFalse(database.set_invoice_receipt(
            other_user_invoice, "archived-file-4", "telegram-photo-unique-2"
        ))

    def test_financial_history_folds_order_cashback_and_topup_bonus_into_parent_rows(self):
        topup_id = database.create_wallet_topup_invoice(100, 100000)
        database.set_invoice_receipt(topup_id, "topup-receipt")
        self.assertTrue(database.mark_invoice_paid(topup_id, created_by=9))

        card_order = self._order()
        database.set_receipt(card_order, "card-receipt")
        self.assertTrue(database.approve_order(card_order))
        database.save_subscription(
            user_id=100, order_id=card_order, service_name="Card package",
            username="customer", subscription_url="https://example.invalid/card",
            config_text=None
        )
        self.assertEqual(database.credit_order_cashback(card_order), 100)

        database.adjust_wallet_balance(100, 100000, "Wallet test funding", 9)
        wallet_order = database.create_wallet_order(
            user_id=100, service_id=None, service_name="Wallet package",
            order_type="buy", username="customer", original_price=50000,
            discount_percent=0, final_price=50000, volume_gb=10
        )

        history, total = database.get_user_financial_history(100, limit=10)
        self.assertEqual(total, 4)
        rows_by_type = {}
        for item in history:
            rows_by_type.setdefault(item["entry_type"], []).append(item)

        self.assertEqual(len(rows_by_type["invoice"]), 1)
        self.assertEqual(rows_by_type["invoice"][0]["method"], "wallet_topup")
        self.assertEqual(int(rows_by_type["invoice"][0]["amount"]), 100000)
        self.assertEqual(int(rows_by_type["invoice"][0]["bonus_amount"]), 10000)

        orders = rows_by_type["order"]
        card_row = next(item for item in orders if int(item["id"]) == card_order)
        wallet_row = next(item for item in orders if int(item["id"]) == wallet_order)
        self.assertEqual(int(card_row["cashback_amount"]), 100)
        self.assertEqual(int(wallet_row["cashback_amount"]), 0)
        self.assertEqual(int(wallet_row["amount"]), 50000)
        self.assertEqual(len(rows_by_type["wallet"]), 1)  # Manual funding only.

    def test_purchase_cashback_is_not_given_without_a_live_subscription(self):
        order_id = self._order()
        self.assertTrue(database.set_receipt(order_id, "card-receipt"))
        self.assertTrue(database.approve_order(order_id))
        self.assertEqual(database.credit_order_cashback(order_id), 0)
        self.assertEqual(database.get_wallet_balance(100), 0)

    def test_wallet_order_ignores_legacy_ledger_and_refunds_only_once(self):
        database.adjust_wallet_balance(100, 3000, "test wallet funding", 9)
        order_id = database.create_wallet_order(
            user_id=100, service_id=None, service_name="Wallet test",
            order_type="buy", username="customer", original_price=2000,
            discount_percent=0, final_price=2000, volume_gb=10
        )

        order = database.get_order(order_id)
        self.assertEqual(order["balance_before"], 0)
        self.assertEqual(order["expected_total"], 2000)
        self.assertEqual(database.get_wallet_balance(100), 1000)

        self.assertTrue(database.refund_wallet_order(order_id, "test refund"))
        self.assertEqual(database.get_order(order_id)["status"], "refunded")
        self.assertTrue(database.refund_wallet_order(order_id, "duplicate test refund"))
        self.assertEqual(database.get_wallet_balance(100), 3000)

    def test_card_order_failure_refund_is_credited_to_wallet_only_once(self):
        order_id = self._order()
        self.assertTrue(database.set_receipt(order_id, "card-receipt"))
        self.assertTrue(database.approve_order(order_id))

        self.assertTrue(database.refund_wallet_order(order_id, "test card refund"))
        self.assertEqual(database.get_order(order_id)["status"], "refunded")
        self.assertTrue(database.refund_wallet_order(order_id, "duplicate test card refund"))
        self.assertEqual(database.get_wallet_balance(100), 1000)

    def test_partner_discount_is_saved_in_order_total(self):
        database.add_partner(100, created_by=9)
        self.assertTrue(database.is_partner(100))
        _, final_price = calc(200000, 15)
        order_id = database.create_order(
            user_id=100, service_id=None, service_name="Partner package",
            order_type="buy", username="customer", original_price=200000,
            discount_percent=15, final_price=final_price, volume_gb=20
        )
        order = database.get_order(order_id)
        self.assertEqual(order["discount_percent"], 15)
        self.assertEqual(order["final_price"], 170000)
        self.assertTrue(database.remove_partner(100))
        self.assertFalse(database.is_partner(100))

    def test_legacy_ledger_does_not_change_new_pending_order_after_another_order_is_approved(self):
        first = self._order()
        second = self._order()
        self.assertTrue(database.set_receipt(first, "receipt-first"))
        self.assertTrue(database.approve_order(first))
        second_order = database.get_order(second)
        self.assertEqual(second_order["balance_before"], 0)
        self.assertEqual(second_order["expected_total"], second_order["final_price"])
        self.assertEqual(second_order["expected_total"], 1000)

    def test_multiple_pending_orders_are_independent(self):
        first = self._order()
        second = self._order()
        self.assertNotEqual(first, second)

        self.assertTrue(database.set_receipt(first, "receipt-first"))
        self.assertTrue(database.set_receipt(second, "receipt-second"))

        # Approval order must not depend on other pending orders by the same user.
        self.assertTrue(database.approve_order(second))
        self.assertTrue(database.approve_order(first))
        self.assertEqual(database.get_order(first)["status"], "approved")
        self.assertEqual(database.get_order(second)["status"], "approved")

    def test_new_orders_ignore_retired_customer_ledger(self):
        first = self._order()
        second = self._order()
        for order_id in (first, second):
            order = database.get_order(order_id)
            self.assertEqual(order["balance_before"], 0)
            self.assertEqual(order["expected_total"], order["final_price"])

    def test_new_order_does_not_consume_legacy_ledger_balance(self):
        order_id = self._order()
        self.assertEqual(database.get_order(order_id)["balance_before"], 0)
        self.assertEqual(database.get_customer_balance(100), 500)

    def test_admin_pending_list_includes_orders_without_receipts(self):
        first = self._order()
        second = self._order()
        pending_ids = {item["id"] for item in database.get_pending_orders()}
        self.assertTrue({first, second}.issubset(pending_ids))

    def test_order_and_invoice_cannot_hold_parallel_balance_snapshots(self):
        first = self._order()
        with self.assertRaises(ValueError):
            database.create_invoice(100, "Extra", 1000)
        self.assertTrue(database.reject_order(first))
        invoice_id = database.create_invoice(100, "Extra", 1000)
        with self.assertRaises(ValueError):
            self._order()
        self.assertIsNotNone(invoice_id)

    def test_approving_final_invoice_receipt_records_only_the_remaining_amount(self):
        invoice_id = database.create_invoice(100, "Invoice", 1000)
        self.assertTrue(database.set_invoice_receipt(invoice_id, "receipt-one"))
        first = database.record_invoice_partial_payment(invoice_id, 400, created_by=9)
        self.assertFalse(first["completed"])
        self.assertTrue(database.set_invoice_receipt(invoice_id, "receipt-two"))
        self.assertTrue(database.mark_invoice_paid(invoice_id, created_by=9))
        invoice = database.get_invoice(invoice_id)
        self.assertEqual(invoice["paid_amount"], 1000)
        self.assertEqual([p["amount"] for p in database.get_invoice_payments(invoice_id)], [400, 600])

    def test_invoice_approval_rejects_amount_above_remaining_balance(self):
        invoice_id = database.create_invoice(100, "Exact invoice", 1000)
        self.assertTrue(database.set_invoice_receipt(invoice_id, "exact-receipt"))
        self.assertFalse(
            database.mark_invoice_paid(invoice_id, created_by=9, paid_amount=1500)
        )
        invoice = database.get_invoice(invoice_id)
        self.assertEqual(invoice["status"], "pending")
        self.assertEqual(invoice["paid_amount"], 0)
        self.assertEqual(database.get_invoice_payments(invoice_id), [])
        self.assertTrue(
            database.mark_invoice_paid(invoice_id, created_by=9, paid_amount=1000)
        )
        self.assertEqual(database.get_invoice( invoice_id )["paid_amount"], 1000)


    def test_nonzero_manual_invoice_cannot_be_settled_without_a_receipt(self):
        invoice_id = database.create_invoice(100, "Receipt required", 1000)
        self.assertFalse(database.mark_invoice_paid(invoice_id, created_by=9))
        self.assertEqual(database.get_invoice(invoice_id)["status"], "pending")
        self.assertEqual(database.get_invoice_payments(invoice_id), [])

    def test_zero_amount_invoice_can_be_completed_without_zero_payment_row(self):
        invoice_id = database.create_invoice(100, "Zero invoice", 0)
        self.assertTrue(database.mark_invoice_paid(invoice_id))
        self.assertEqual(database.get_invoice(invoice_id)["status"], "paid")
        self.assertEqual(database.get_invoice_payments(invoice_id), [])

    def test_zero_amount_coupon_order_refund_releases_coupon_once(self):
        self.assertTrue(database.create_coupon("FREE100", 100, max_uses=1))
        order_id = database.create_order(
            user_id=100, service_id=None, service_name="Free package",
            order_type="buy", username="customer", original_price=1000,
            discount_percent=100, final_price=0, coupon="FREE100", volume_gb=10
        )
        self.assertEqual(database.get_order(order_id)["expected_total"], 0)
        self.assertTrue(database.set_receipt(order_id, "free-receipt"))
        self.assertTrue(database.approve_order(order_id))
        self.assertTrue(database.refund_wallet_order(order_id, "zero amount test refund"))
        self.assertEqual(database.get_order(order_id)["status"], "refunded")
        with sqlite3.connect(database.DB_PATH) as conn:
            used_count = conn.execute("SELECT used_count FROM coupons WHERE code = 'FREE100'").fetchone()[0]
        self.assertEqual(used_count, 0)
        self.assertTrue(database.refund_wallet_order(order_id, "duplicate zero refund"))
        with sqlite3.connect(database.DB_PATH) as conn:
            used_count = conn.execute("SELECT used_count FROM coupons WHERE code = 'FREE100'").fetchone()[0]
        self.assertEqual(used_count, 0)

    def test_invoice_partial_payments_keep_individual_receipt_history(self):
        invoice_id = database.create_invoice(100, "Invoice", 1000)
        self.assertTrue(database.set_invoice_receipt(invoice_id, "receipt-one"))
        total = int(database.get_invoice(invoice_id)["total_amount"])
        first = database.record_invoice_partial_payment(invoice_id, 500, created_by=9)
        self.assertEqual(first["remaining"], total - 500)
        self.assertTrue(database.set_invoice_receipt(invoice_id, "receipt-two"))
        second = database.record_invoice_partial_payment(
            invoice_id, total - 500, created_by=9
        )
        self.assertTrue(second["completed"])
        payments = database.get_invoice_payments(invoice_id)
        self.assertEqual([p["amount"] for p in payments], [500, 500])
        self.assertEqual([p["receipt_file_id"] for p in payments], ["receipt-one", "receipt-two"])

    def test_referral_reset_removes_rows_and_allows_recount(self):
        database.add_or_update_user(200, "invited", "Invited", referral_by=100)
        self.assertTrue(database.record_successful_referral(100, 200, 1))
        self.assertEqual(database.get_referral_count(100), 1)
        database.reset_user_info(100)
        self.assertEqual(database.get_referral_count(100), 0)
        with sqlite3.connect(database.DB_PATH) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM referral_success WHERE inviter_id = 100"
            ).fetchone()[0]
        self.assertEqual(count, 0)
        self.assertTrue(database.record_successful_referral(100, 200, 2))
        self.assertEqual(database.get_referral_count(100), 1)

    def test_customer_or_partner_can_own_multiple_independent_subscriptions(self):
        database.add_partner(100, created_by=9)
        self.assertTrue(database.is_partner(100))
        subscription_ids = []
        for index in range(3):
            order_id = self._order()
            subscription_ids.append(database.save_subscription(
                user_id=100,
                order_id=order_id,
                service_name=f"Package {index + 1}",
                username=f"customer_{index + 1}",
                subscription_url=f"https://example.invalid/sub/customer_{index + 1}",
                config_text=None
            ))
        self.assertEqual(len(set(subscription_ids)), 3)
        subscriptions = database.get_user_subscriptions(100)
        self.assertEqual(len(subscriptions), 3)
        self.assertEqual(
            {item["username"] for item in subscriptions},
            {"customer_1", "customer_2", "customer_3"}
        )

    def test_user_removing_subscription_hides_all_renewal_records_for_same_username(self):
        first = database.save_subscription(
            100, 1, "10GB", "customer_12345", "https://example.invalid/old", None
        )
        second = database.save_subscription(
            100, 2, "20GB", "customer_12345", "https://example.invalid/new", None
        )
        self.assertEqual(len(database.get_user_subscriptions(100)), 2)
        self.assertTrue(database.delete_subscription(second, user_id=100))
        first_record = database.get_subscription(first)
        second_record = database.get_subscription(second)
        self.assertEqual(first_record["hidden"], 1)
        self.assertEqual(second_record["hidden"], 1)
        # Customers no longer see either renewal row, but admins and order
        # safety checks retain the full local history.
        self.assertEqual(database.get_user_subscriptions(100), [])
        self.assertEqual(len(database.get_user_subscriptions(100, include_hidden=True)), 2)

    def test_deleting_remote_account_marks_all_renewal_records_deleted(self):
        first = database.save_subscription(
            100, 1, "10GB", "customer_12345", "https://example.invalid/old", None
        )
        second = database.save_subscription(
            100, 2, "20GB", "customer_12345", "https://example.invalid/new", None
        )
        self.assertEqual(database.update_subscriptions_status_by_username("customer_12345", "deleted"), 2)
        for subscription_id in (first, second):
            sub = database.get_subscription(subscription_id)
            self.assertEqual(sub["status"], "deleted")
            self.assertEqual(sub["subscription_url"], "")
        self.assertEqual(database.get_user_subscriptions(100), [])

    def test_hiding_subscription_preserves_order_link_for_refund_safety(self):
        order_id = self._order()
        subscription_id = database.save_subscription(
            user_id=100,
            order_id=order_id,
            service_name="Test",
            username="customer",
            subscription_url="https://example.invalid/customer",
            config_text=None,
        )

        self.assertTrue(database.delete_subscription(subscription_id, user_id=100))
        hidden = database.get_subscription_by_order(order_id)
        self.assertIsNotNone(hidden)
        self.assertEqual(hidden["id"], subscription_id)
        self.assertEqual(hidden["hidden"], 1)
        self.assertEqual(database.get_user_subscriptions(100), [])

    def test_deleting_order_history_preserves_and_detaches_active_subscription(self):
        database.adjust_wallet_balance(100, 5000, "wallet funding", 9)
        order_id = database.create_wallet_order(
            user_id=100, service_id=None, service_name="Test",
            order_type="buy", username="customer", original_price=1000,
            discount_percent=0, final_price=1000, volume_gb=10
        )
        subscription_id = database.save_subscription(
            user_id=100, order_id=order_id, service_name="Test",
            username="customer", subscription_url="https://example.invalid",
            config_text="config"
        )
        self.assertEqual(database.get_wallet_balance(100), 4000)

        self.assertTrue(database.delete_order(order_id))
        self.assertIsNone(database.get_order(order_id))
        subscription = database.get_subscription(subscription_id)
        self.assertIsNotNone(subscription)
        self.assertIsNone(subscription["order_id"])
        self.assertEqual(subscription["status"], "active")
        # Deleting order history must not refund a still-active VPN service.
        self.assertEqual(database.get_wallet_balance(100), 4000)


class HermesPanelClientTests(unittest.IsolatedAsyncioTestCase):

    def test_extract_subscription_url_from_nested_api_envelopes(self):
        payload = {
            "data": {
                "user": {
                    "username": "customer",
                    "subscription_url": "https://vpn.example/sub/customer"
                }
            }
        }
        self.assertEqual(
            extract_user_data(payload)["username"],
            "customer"
        )
        self.assertEqual(
            extract_subscription_url(payload),
            "https://vpn.example/sub/customer"
        )

    def test_extract_subscription_url_keeps_parent_fields_when_user_is_nested(self):
        payload = {
            "data": {
                "user": {"username": "customer"},
                "subscription_url": "https://vpn.example/sub/customer"
            }
        }
        self.assertEqual(
            extract_subscription_url(payload),
            "https://vpn.example/sub/customer"
        )

    def test_extract_subscription_url_accepts_link_object(self):
        payload = {
            "result": {
                "links": {
                    "url": "https://vpn.example/sub/customer"
                }
            }
        }
        self.assertEqual(
            extract_subscription_url(payload),
            "https://vpn.example/sub/customer"
        )

    async def test_concurrent_renewals_do_not_overwrite_each_other(self):
        client = HermesPanelClient(base_url="https://example.invalid/api", api_key="test-key", group_name="hermes_panel")
        current_limit = 10 * 1024 ** 3

        async def fake_get_user(username):
            await asyncio.sleep(0)
            return {"username": username, "data_limit": current_limit}

        async def fake_update_user(username, *, data_limit_bytes=None, **kwargs):
            nonlocal current_limit
            await asyncio.sleep(0)
            current_limit = data_limit_bytes
            return {
                "username": username,
                "data_limit": current_limit,
                "subscription_url": "https://vpn.example/sub/customer"
            }

        client.get_user = fake_get_user
        client.update_user = fake_update_user

        await asyncio.gather(
            client.renew_user("customer", 5),
            client.renew_user("CUSTOMER", 5)
        )
        self.assertEqual(current_limit, 20 * 1024 ** 3)

    async def test_create_user_assigns_the_hermes_panel_group(self):
        client = HermesPanelClient(base_url="https://example.invalid/api", api_key="test-key", group_name="hermes_panel")
        calls = []

        async def fake_request(method, path, *, payload=None):
            calls.append((method, path, payload))
            if path == "/groups/simple":
                return {"groups": [{"id": 17, "name": "hermes_panel"}], "total": 1}
            if path == "/user":
                return {"username": "pari_12345", "subscription_url": "https://vpn.example/sub/pari"}
            raise AssertionError(f"Unexpected API call: {method} {path}")

        client.request = fake_request
        await client.create_user("pari_12345", 10, note="Hermes order #1")

        create_payload = next(payload for method, path, payload in calls if path == "/user")
        self.assertEqual(create_payload["group_ids"], [17])
        self.assertEqual(create_payload["data_limit"], 10 * 1024 ** 3)

    async def test_create_user_refuses_missing_hermes_panel_group(self):
        client = HermesPanelClient(base_url="https://example.invalid/api", api_key="test-key", group_name="hermes_panel")

        async def fake_request(method, path, *, payload=None):
            if path == "/groups/simple":
                return []
            raise AssertionError(f"Unexpected API call: {method} {path}")

        client.request = fake_request
        with self.assertRaisesRegex(Exception, "گروه دسترسی هرمس"):
            await client.create_user("pari_12345", 10)

    async def test_create_user_sends_group_proxy_table_and_byte_quota(self):
        client = HermesPanelClient(base_url="https://example.invalid/api", api_key="test-key", group_name="hermes_panel")
        captured = {}

        async def fake_request(method, path, *, payload=None):
            if path == "/groups/simple":
                return {"groups": [{"id": 17, "name": "hermes_panel"}], "total": 1}
            captured.update({"method": method, "path": path, "payload": payload})
            return {"username": "customer"}

        client.request = fake_request
        await client.create_user("customer", 20, note="Hermes order #1")

        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["path"], "/user")
        self.assertEqual(captured["payload"]["username"], "customer")
        self.assertEqual(captured["payload"]["proxy_settings"], {})
        self.assertEqual(captured["payload"]["group_ids"], [17])
        self.assertEqual(captured["payload"]["data_limit"], 20 * 1024 ** 3)
        self.assertEqual(captured["payload"]["data_limit_reset_strategy"], "no_reset")


if __name__ == "__main__":
    unittest.main()
