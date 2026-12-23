import os
import sqlite3
import tempfile
import unittest

from bot import database
from bot.affiliate import (
    affiliate_summary,
    attribute_customer,
    create_affiliate,
    get_affiliate_by_code,
    init_affiliate_tables,
    record_affiliate_commission,
    record_affiliate_payout,
    set_affiliate_percent,
    toggle_affiliate,
)


class AffiliateAccountingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = os.path.join(self.temp_dir.name, "affiliate.db")
        database.init_db()
        init_affiliate_tables()
        database.add_or_update_user(100, "customer100", "Customer 100")
        database.add_or_update_user(101, "customer101", "Customer 101")
        create_affiliate(900, "Test streamer", 30, 1, "streamer_test")
        self.assertTrue(attribute_customer(100, 900))

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def _create_approved_subscription(self, user_id, price, order_type="buy"):
        order_id = database.create_order(
            user_id=user_id,
            service_id=None,
            service_name="Test VPN",
            order_type=order_type,
            username=f"vpn_{user_id}_test",
            original_price=price,
            discount_percent=0,
            final_price=price,
        )
        self.assertTrue(database.set_receipt(order_id, f"receipt-{order_id}"))
        self.assertTrue(database.approve_order(order_id))
        database.save_subscription(
            user_id=user_id,
            order_id=order_id,
            service_name="Test VPN",
            username=f"vpn_{user_id}_test",
            subscription_url=f"https://example.invalid/sub/{order_id}",
            config_text=None,
        )
        return order_id

    def test_affiliate_customer_without_partner_is_full_price_but_partner_is_exempt(self):
        database.add_partner(101, created_by=1)
        database.add_or_update_user(102, "affiliate102", "Affiliate 102")
        self.assertTrue(attribute_customer(102, 900))
        database.add_partner(102, created_by=1)
        self.assertEqual(database.get_partner_discount_percent(100), 0)
        self.assertEqual(database.get_partner_discount_percent(101), 15)
        self.assertEqual(database.get_partner_discount_percent(102), 15)

        self.assertTrue(database.create_coupon("AFFSAVE", 20, max_uses=1))
        affiliate_order = database.create_order(
            user_id=100,
            service_id=None,
            service_name="Affiliate service",
            order_type="buy",
            username="affiliate_user",
            original_price=1000,
            discount_percent=20,
            final_price=800,
            coupon="AFFSAVE",
        )
        affiliate = database.get_order(affiliate_order)
        self.assertEqual(affiliate["final_price"], 1000)
        self.assertEqual(affiliate["discount_percent"], 0)
        self.assertIsNone(affiliate["coupon"])
        # Clear the deliberately unpaid draft before testing the wallet path;
        # normal checkout correctly blocks a second simultaneous order.
        self.assertTrue(database.reject_order(affiliate_order))

        ordinary_order = database.create_order(
            user_id=101,
            service_id=None,
            service_name="Regular service",
            order_type="buy",
            username="regular_user",
            original_price=1000,
            discount_percent=20,
            final_price=800,
            coupon="AFFSAVE",
        )
        ordinary = database.get_order(ordinary_order)
        self.assertEqual(ordinary["final_price"], 800)
        self.assertEqual(ordinary["discount_percent"], 20)
        self.assertEqual(ordinary["coupon"], "AFFSAVE")

        with sqlite3.connect(database.DB_PATH) as conn:
            used_count = conn.execute(
                "SELECT used_count FROM coupons WHERE code = 'AFFSAVE'"
            ).fetchone()[0]
        self.assertEqual(used_count, 1)

        database.adjust_wallet_balance(100, 3000, "test wallet funding", 1)
        wallet_order = database.create_wallet_order(
            user_id=100,
            service_id=None,
            service_name="Affiliate renewal",
            order_type="renew",
            username="affiliate_user",
            original_price=1200,
            discount_percent=15,
            final_price=1020,
            coupon=None,
            volume_gb=10,
        )
        wallet = database.get_order(wallet_order)
        # This customer is streamer-referred but is not a registered partner,
        # so the usual full-price/no-promotion rule still applies.
        self.assertEqual(wallet["final_price"], 1200)
        self.assertEqual(wallet["discount_percent"], 0)
        self.assertEqual(wallet["expected_total"], 1200)
        self.assertEqual(database.get_wallet_balance(100), 1800)

    def test_streamer_referred_active_partner_keeps_promotions_and_streamer_commission(self):
        database.add_partner(100, created_by=1)
        database.set_setting("wallet_bonus_percent", 25)
        self.assertTrue(database.is_affiliate_referred(100))
        self.assertFalse(database.is_affiliate_limited_customer(100))
        self.assertEqual(database.get_partner_discount_percent(100), 15)
        self.assertEqual(database.get_wallet_bonus_percent(100), 25)

        topup_id = database.create_wallet_topup_invoice(100, 1000)
        self.assertTrue(database.set_invoice_receipt(topup_id, "partner-topup"))
        self.assertTrue(database.mark_invoice_paid(topup_id, created_by=1))
        self.assertEqual(database.get_wallet_balance(100), 1250)

        # The normal partner discount is still applied to card-paid orders.
        card_order = database.create_order(
            user_id=100, service_id=None, service_name="Partner card purchase",
            order_type="buy", username="affiliate_partner",
            original_price=2000, discount_percent=15, final_price=1700,
        )
        self.assertEqual(database.get_order(card_order)["final_price"], 1700)
        self.assertTrue(database.set_receipt(card_order, "partner-card-receipt"))
        self.assertTrue(database.approve_order(card_order))
        database.save_subscription(100, card_order, "Partner card purchase",
                                   "affiliate_partner", "https://example.invalid/partner-card", None)
        self.assertEqual(database.credit_order_cashback(card_order, created_by=1), 425)
        self.assertTrue(record_affiliate_commission(100, card_order))

        # Active partners can also use regular coupons on wallet purchases.
        self.assertTrue(database.create_coupon("PARTNER20", 20, max_uses=1))
        wallet_order = database.create_wallet_order(
            user_id=100, service_id=None, service_name="Partner wallet renewal",
            order_type="renew", username="affiliate_partner",
            original_price=1000, discount_percent=20, final_price=800,
            coupon="PARTNER20", volume_gb=10,
        )
        saved_wallet_order = database.get_order(wallet_order)
        self.assertEqual(saved_wallet_order["final_price"], 800)
        self.assertEqual(saved_wallet_order["coupon"], "PARTNER20")
        database.save_subscription(100, wallet_order, "Partner wallet renewal",
                                   "affiliate_partner", "https://example.invalid/partner-wallet", None)
        self.assertTrue(record_affiliate_commission(100, wallet_order))

        self.assertEqual(database.get_wallet_balance(100), 875)
        stats = affiliate_summary(900)
        self.assertEqual(stats["orders_count"], 2)
        self.assertEqual(stats["sales"], 2500)
        self.assertEqual(stats["commissions"], 750)


    def test_affiliate_customer_never_receives_topup_bonus_or_card_cashback(self):
        database.set_setting("wallet_bonus_percent", 25)
        self.assertEqual(database.get_wallet_bonus_percent(100), 0)
        self.assertEqual(database.get_wallet_bonus_percent(101), 25)

        topup_id = database.create_wallet_topup_invoice(100, 1000)
        self.assertTrue(database.set_invoice_receipt(topup_id, "topup-full"))
        self.assertTrue(database.mark_invoice_paid(topup_id, created_by=1))
        self.assertEqual(database.get_wallet_balance(100), 1000)

        partial_id = database.create_wallet_topup_invoice(100, 2000)
        self.assertTrue(database.set_invoice_receipt(partial_id, "topup-part-1"))
        first = database.record_invoice_partial_payment(partial_id, 700, created_by=1)
        self.assertFalse(first["completed"])
        self.assertTrue(database.set_invoice_receipt(partial_id, "topup-part-2"))
        second = database.record_invoice_partial_payment(partial_id, 1300, created_by=1)
        self.assertTrue(second["completed"])
        self.assertEqual(database.get_wallet_balance(100), 3000)

        tx_types = [
            row["transaction_type"]
            for row in database.get_wallet_transactions(100, limit=20)
        ]
        self.assertEqual(tx_types.count("topup"), 2)
        self.assertNotIn("bonus", tx_types)

        order_id = self._create_approved_subscription(100, 4000)
        self.assertEqual(database.credit_order_cashback(order_id, created_by=1), 0)
        self.assertEqual(database.get_wallet_balance(100), 3000)

        ordinary_order = self._create_approved_subscription(101, 1000)
        self.assertEqual(database.credit_order_cashback(ordinary_order, created_by=1), 250)
        self.assertEqual(database.get_wallet_balance(101), 250)

    def test_every_renewal_is_commissioned_at_the_rate_at_that_purchase(self):
        first = database.create_order(
            user_id=100, service_id=None, service_name="First",
            order_type="buy", username="affiliate_user",
            original_price=1000, discount_percent=0, final_price=1000,
        )
        self.assertFalse(record_affiliate_commission(100, first))
        # The first order is created at 30%; changing the rate before the
        # receipt is approved must not rewrite this already-created order.
        self.assertTrue(set_affiliate_percent(900, 20))
        self.assertTrue(database.set_receipt(first, "commission-receipt-1"))
        self.assertTrue(database.approve_order(first))
        database.save_subscription(100, first, "First", "affiliate_user",
                                   "https://example.invalid/1", None)
        self.assertTrue(record_affiliate_commission(100, first))
        self.assertFalse(record_affiliate_commission(100, first))

        # Second order freezes 20%, even though the rate changes before
        # activation/provisioning takes place.
        second = database.create_order(
            user_id=100, service_id=None, service_name="Second",
            order_type="renew", username="affiliate_user",
            original_price=2000, discount_percent=0, final_price=2000,
        )
        self.assertTrue(set_affiliate_percent(900, 10))
        self.assertTrue(database.set_receipt(second, "commission-receipt-2"))
        self.assertTrue(database.approve_order(second))
        database.save_subscription(100, second, "Second", "affiliate_user",
                                   "https://example.invalid/2", None)
        self.assertTrue(record_affiliate_commission(100, second))

        # A wallet renewal also freezes the rate at order creation, not when
        # the service activation is recorded.
        database.adjust_wallet_balance(100, 1000, "test wallet funding", 1)
        wallet_renewal = database.create_wallet_order(
            user_id=100, service_id=None, service_name="Wallet renewal",
            order_type="renew", username="affiliate_user",
            original_price=500, discount_percent=0, final_price=500,
            volume_gb=10,
        )
        self.assertTrue(set_affiliate_percent(900, 5))
        database.save_subscription(100, wallet_renewal, "Wallet renewal", "affiliate_user",
                                   "https://example.invalid/wallet-renewal", None)
        self.assertTrue(record_affiliate_commission(100, wallet_renewal))

        toggle_affiliate(900)  # Stop new referrals, but retain existing customers.
        self.assertIsNone(get_affiliate_by_code("aff_streamer_test"))
        self.assertFalse(attribute_customer(101, 900))
        third = self._create_approved_subscription(100, 1500, "renew")
        self.assertTrue(record_affiliate_commission(100, third))

        stats = affiliate_summary(900)
        self.assertEqual(stats["referrals"], 1)
        self.assertEqual(stats["buyers"], 1)
        self.assertEqual(stats["orders_count"], 4)
        self.assertEqual(stats["sales"], 5000)
        self.assertEqual(stats["commissions"], 825)  # 300 + 400 + 50 + 75

        payout_id = record_affiliate_payout(900, 250, 1, "partial settlement")
        self.assertGreater(payout_id, 0)
        self.assertEqual(affiliate_summary(900)["balance"], 575)
        with self.assertRaises(ValueError):
            record_affiliate_payout(900, 576, 1, "too much")

    def test_reusing_an_affiliate_account_updates_its_link_code(self):
        create_affiliate(900, "Renamed streamer", 15, 1, "streamer_new_code")
        self.assertIsNone(get_affiliate_by_code("aff_streamer_test"))
        current = get_affiliate_by_code("aff_streamer_new_code")
        self.assertIsNotNone(current)
        self.assertEqual(current["display_name"], "Renamed streamer")
        self.assertEqual(current["commission_percent"], 15)

    def test_duplicate_link_codes_are_rejected_without_overwriting_other_affiliate(self):
        create_affiliate(901, "Another streamer", 25, 1, "streamer_other")
        with self.assertRaisesRegex(ValueError, "کد لینک قبلاً"):
            create_affiliate(902, "Third streamer", 10, 1, "streamer_other")
        self.assertIsNotNone(get_affiliate_by_code("aff_streamer_other"))
        self.assertIsNotNone(get_affiliate_by_code("aff_streamer_test"))


if __name__ == "__main__":
    unittest.main()
