import asyncio

from bot.hermes_panel import HermesPanelClient, HermesPanelError
from bot.database import get_due_free_tests, delete_subscription, mark_free_test_expired

_cleanup_task = None
CHECK_INTERVAL_SECONDS = 10


async def cleanup_free_tests_once(client=None):
    api = HermesPanelClient()
    for claim in get_due_free_tests():
        username = str(claim.get("username") or "").strip()
        if not username:
            continue
        try:
            await api.delete_user(username)
        except HermesPanelError as exc:
            message = str(exc).lower()
            if "404" not in message and "not found" not in message:
                print(f"Trial account deletion will retry for {username}: {exc}")
                continue
        except Exception as exc:
            print(f"Trial account deletion will retry for {username}: {exc}")
            continue

        subscription_id = claim.get("subscription_id")
        if subscription_id:
            delete_subscription(int(subscription_id))
        if mark_free_test_expired(int(claim["user_id"])) and client:
            try:
                await client.send_message(
                    int(claim["user_id"]),
                    "⏱ زمان اشتراک تست شما به پایان رسید و کانفیگ آن به‌طور کامل حذف شد."
                )
            except Exception as exc:
                print(f"Trial expiry notification failed for {claim['user_id']}: {exc}")


async def _cleanup_loop(client):
    try:
        while True:
            try:
                await cleanup_free_tests_once(client)
            except Exception as exc:
                print(f"Free test cleanup loop error: {exc}")
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)
    except asyncio.CancelledError:
        raise


def start_free_test_cleanup(client):
    global _cleanup_task
    if _cleanup_task and not _cleanup_task.done():
        return
    _cleanup_task = asyncio.create_task(_cleanup_loop(client))
    print("Hermes free trial cleanup started (10-second interval).")


async def stop_free_test_cleanup():
    global _cleanup_task
    if _cleanup_task:
        _cleanup_task.cancel()
        try:
            await _cleanup_task
        except asyncio.CancelledError:
            pass
    _cleanup_task = None
