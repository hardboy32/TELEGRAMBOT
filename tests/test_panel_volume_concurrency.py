import asyncio
import unittest

from bot.hermes_panel import HermesPanelClient


class HermesPanelVolumeConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_admin_increase_and_paid_renewal_preserve_both_volume_additions(self):
        gb = 1024 ** 3
        current_limit = 10 * gb
        update_statuses = []

        async def fake_get_user(username):
            # Yield so an unprotected read-modify-write implementation would
            # let both callers read the same old quota.
            await asyncio.sleep(0)
            return {
                "username": username,
                "data_limit": current_limit,
                "subscription_url": "https://vpn.example/sub/shared",
            }

        async def fake_update_user(
            username, *, data_limit_bytes=None, status=None, **kwargs
        ):
            nonlocal current_limit
            await asyncio.sleep(0)
            current_limit = int(data_limit_bytes)
            update_statuses.append(status)
            return {
                "username": username,
                "data_limit": current_limit,
                "status": status or "active",
                "subscription_url": "https://vpn.example/sub/shared",
            }

        customer_api = HermesPanelClient(
            base_url="https://example.invalid/api", api_key="test-key"
        )
        admin_api = HermesPanelClient(
            base_url="https://example.invalid/api", api_key="test-key"
        )
        for api in (customer_api, admin_api):
            api.get_user = fake_get_user
            api.update_user = fake_update_user

        await asyncio.gather(
            customer_api.renew_user("Shared_User", 5),
            admin_api.add_user_volume("shared_user", 7),
        )

        self.assertEqual(current_limit, 22 * gb)
        self.assertEqual(len(update_statuses), 2)
        self.assertIn("active", update_statuses)
        self.assertIn(None, update_statuses)

    async def test_add_user_volume_rejects_non_positive_amount(self):
        api = HermesPanelClient(
            base_url="https://example.invalid/api", api_key="test-key"
        )
        with self.assertRaisesRegex(Exception, "بیشتر از صفر"):
            await api.add_user_volume("customer", 0)

    async def test_admin_volume_increase_does_not_reactivate_a_paused_account(self):
        gb = 1024 ** 3
        current_limit = 10 * gb
        statuses = []

        async def fake_get_user(username):
            return {"username": username, "data_limit": current_limit}

        async def fake_update_user(
            username, *, data_limit_bytes=None, status=None, **kwargs
        ):
            nonlocal current_limit
            current_limit = int(data_limit_bytes)
            statuses.append(status)
            return {"username": username, "data_limit": current_limit}

        api = HermesPanelClient(
            base_url="https://example.invalid/api", api_key="test-key"
        )
        api.get_user = fake_get_user
        api.update_user = fake_update_user

        await api.add_user_volume("customer", 2)

        self.assertEqual(current_limit, 12 * gb)
        self.assertEqual(statuses, [None])


if __name__ == "__main__":
    unittest.main()
