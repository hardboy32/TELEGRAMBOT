import asyncio

from bot.alihapp import AliHappClient, AliHappError
from bot.database import (
    get_active_subscriptions,
    get_low_volume_warned,
    set_low_volume_warned,
    reset_low_volume_warning,
)


_monitor_task = None
CHECK_INTERVAL_SECONDS = 3600
_BYTES_PER_GB = 1024 ** 3


async def get_subscription_info(username):
    """Read live traffic from AliHapp; subscription URLs are never scraped."""
    username = str(username or "").strip()
    if not username:
        return {"success": False, "message": "نام کاربری ثبت نشده است."}

    api = AliHappClient()
    if not api.configured:
        return {"success": False, "message": "کلید API علی‌هاپ تنظیم نشده است."}

    try:
        payload = await api.get_user(username)
        user = payload.get("user", payload) if isinstance(payload, dict) else {}
        if not isinstance(user, dict) or not user:
            return {"success": False, "message": "اطلاعات کاربر از علی‌هاپ دریافت نشد."}

        limit = int(user.get("data_limit") or 0)
        used = int(user.get("used_traffic") or 0)
        if limit <= 0:
            remaining = "نامحدود"
        else:
            remaining_bytes = max(0, limit - used)
            remaining = f"{remaining_bytes / _BYTES_PER_GB:.2f} GB"

        return {
            "success": True,
            "username": user.get("username") or username,
            "status": user.get("status"),
            "remaining": remaining,
        }
    except (AliHappError, TypeError, ValueError) as exc:
        return {"success": False, "message": str(exc)}
    except Exception as exc:
        print(f"AliHapp low-volume lookup failed for {username}: {exc}")
        return {"success": False, "message": "خطا در دریافت اطلاعات از علی‌هاپ."}


def remaining_less_than_one_gb(remaining, threshold_gb=1):
    if not remaining or str(remaining).strip() == "نامحدود":
        return False

    text = str(remaining).lower().replace(",", "").strip()
    try:
        if "gb" in text:
            number = float(text.replace("gb", "").strip())
            return number < float(threshold_gb)
        if "mb" in text:
            number = float(text.replace("mb", "").strip())
            return number < float(threshold_gb) * 1024
    except (TypeError, ValueError):
        pass
    return False


async def check_low_volume_once(client, config):
    if not config.get("hermes_check_enabled", False):
        return

    subscriptions = get_active_subscriptions()
    low_users = {}
    failed_users = set()

    for subscription in subscriptions:
        user_id = subscription["user_id"]
        result = await get_subscription_info(subscription.get("username"))
        if not result.get("success"):
            failed_users.add(user_id)
            continue

        remaining = result.get("remaining")
        if remaining_less_than_one_gb(remaining, config.get("low_volume_gb", 1)):
            low_users.setdefault(user_id, []).append({
                "username": subscription.get("username") or "نامشخص",
                "service_name": subscription.get("service_name") or "اشتراک",
                "remaining": remaining or "نامشخص",
            })

    user_ids = {item["user_id"] for item in subscriptions}
    for user_id in user_ids:
        low_items = low_users.get(user_id, [])
        if not low_items:
            if user_id not in failed_users:
                reset_low_volume_warning(user_id)
            continue

        if (not config.get("low_volume_notification_enabled", False)
                or get_low_volume_warned(user_id)):
            continue

        details = "\n".join(
            f"• {item['service_name']} ({item['username']}): {item['remaining']}"
            for item in low_items
        )
        try:
            await client.send_message(
                user_id,
                "⚠️ هشدار کاهش حجم اشتراک\n\n"
                + details
                + "\n\nحجم باقی‌مانده یکی از اشتراک‌های شما کمتر از "
                f"{config.get('low_volume_gb', 1)} گیگابایت است."
            )
            set_low_volume_warned(user_id)
        except Exception as exc:
            print(f"Hermes low-volume notification failed for {user_id}: {exc}")


async def _monitor_loop(client, config):
    try:
        while True:
            try:
                await check_low_volume_once(client, config)
            except Exception as exc:
                print(f"Hermes monitor check failed: {exc}")
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)
    except asyncio.CancelledError:
        raise
    finally:
        global _monitor_task
        _monitor_task = None


def start_hermes_monitor(client, config):
    global _monitor_task
    if not config.get("hermes_check_enabled", False):
        print("Hermes monitor is disabled by configuration.")
        return
    if _monitor_task and not _monitor_task.done():
        return
    _monitor_task = asyncio.create_task(_monitor_loop(client, config))
    print("Hermes subscription monitor started (hourly AliHapp API checks).")


async def stop_hermes_monitor():
    global _monitor_task
    if _monitor_task:
        _monitor_task.cancel()
        try:
            await _monitor_task
        except asyncio.CancelledError:
            pass
    _monitor_task = None
