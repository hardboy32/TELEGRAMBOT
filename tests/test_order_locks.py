import asyncio
import unittest

from bot.order_locks import serialize_user_order_action


class UserOrderLockTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_customer_order_actions_run_one_at_a_time(self):
        events = []

        @serialize_user_order_action(
            lambda user_id, action: user_id
        )
        async def run_action(user_id, action):
            events.append(f"start:{action}")
            await asyncio.sleep(0)
            events.append(f"end:{action}")

        await asyncio.gather(
            run_action(123, "payment"),
            run_action(123, "delete"),
        )

        self.assertIn(
            events,
            [
                ["start:payment", "end:payment", "start:delete", "end:delete"],
                ["start:delete", "end:delete", "start:payment", "end:payment"],
            ],
        )


if __name__ == "__main__":
    unittest.main()
