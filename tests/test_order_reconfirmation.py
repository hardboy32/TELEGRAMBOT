import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot import user_handlers


class OrderReconfirmationTests(unittest.IsolatedAsyncioTestCase):
    async def test_changed_price_requires_reconfirmation_and_clears_wallet_lock(self):
        state = {
            "step": "confirm",
            "username": "test_user_12345",
            "quoted_final_price": 700,
            "wallet_processing": True,
        }
        message = SimpleNamespace(reply_text=AsyncMock())
        query = SimpleNamespace(message=message, answer=AsyncMock())
        service = {"name": "Test VPN", "volume_gb": 10, "price": 1000}

        states = {}
        with patch.object(user_handlers, "user_states", states):
            changed = await user_handlers._reconfirm_if_price_changed(
                query, 123, state, service, 10, 900, "buy", coupon=None
            )

        self.assertTrue(changed)
        self.assertEqual(states[123]["quoted_final_price"], 900)
        self.assertNotIn("wallet_processing", states[123])
        message.reply_text.assert_awaited_once()
        query.answer.assert_awaited_once()

    async def test_legacy_quote_without_snapshot_requires_one_confirmation(self):
        state = {"step": "confirm", "username": "test_user_12345"}
        message = SimpleNamespace(reply_text=AsyncMock())
        query = SimpleNamespace(message=message, answer=AsyncMock())
        service = {"name": "Test VPN", "volume_gb": 10, "price": 1000}

        states = {}
        with patch.object(user_handlers, "user_states", states):
            changed = await user_handlers._reconfirm_if_price_changed(
                query, 123, state, service, 0, 1000, "buy", coupon=None
            )

        self.assertTrue(changed)
        self.assertEqual(states[123]["quoted_final_price"], 1000)
        message.reply_text.assert_awaited_once()

    async def test_unchanged_price_does_not_send_an_extra_prompt(self):
        state = {
            "step": "confirm",
            "username": "test_user_12345",
            "quoted_final_price": 1000,
        }
        message = SimpleNamespace(reply_text=AsyncMock())
        query = SimpleNamespace(message=message, answer=AsyncMock())
        service = {"name": "Test VPN", "volume_gb": 10, "price": 1000}

        with patch.object(user_handlers, "user_states", {}):
            changed = await user_handlers._reconfirm_if_price_changed(
                query, 123, state, service, 0, 1000, "buy", coupon=None
            )

        self.assertFalse(changed)
        message.reply_text.assert_not_awaited()
        query.answer.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
