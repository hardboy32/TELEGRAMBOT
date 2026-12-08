import asyncio
from datetime import datetime, timezone

from bot.alihapp import AliHappClient, AliHappError, extract_user_data
from bot.database import (
    get_active_subscriptions,
    claim_subscription_alert,
    release_subscription_alert,
)


_monitor_task = None
CHECK_INTERVAL_SECONDS = 3600
_BYTES_PER_GB = 1024 ** 3
TRAFFIC_THRESHOLDS = (20, 10, 5)


def select_traffic_threshold(remaining_percent):
    """Return the next useful threshold; avoid sending three alerts at once."""
    try:
        percent = float(remaining_percent)
    except (TypeError, ValueError):
        return None
    crossed = [threshold for threshold in TRAFFIC_THRESHOLDS if percent <= threshold]
    return min(crossed) if crossed else None


def _parse_expire(value):
    if value in (None, "", 0, "0"):
        return None
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            return datetime.fromtimestamp(int(value), tz=timezone.utc)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def _format_remaining(limit, used):
    if limit <= 0:
        return "نامحدود"
    return f"{max(0, limit - used) / _BYTES_PER_GB:.2f} GB"


async def get_subscription_info(username):
    """Read live traffic and expiry directly from AliHapp."""
    username = str(username or "").strip()
    if not username:
        return {"success": False, "message": "نام کاربری ثبت نشده است."}

    api = AliHappClient()
    if not api.configured:
        return {"success": False, "message": "کلید API علی‌هاپ تنظیم نشده است."}

    try:
        payload = await api.get_user(username)
        user = extract_user_data(payload)
        if not isinstance(user, dict) or not user:
            return {"success": False, "message": "اطلاعات کاربر از علی‌هاپ دریافت نشد."}

        limit = int(user.get("data_limit") or 0)
        used = int(user.get("used_traffic") or 0)
        remaining = max(0, limit - used) if limit > 0 else None
        remaining_percent = (remaining / limit * 100) if limit > 0 else None
        return {
            "success": True,
            "username": user.get("username") or username,
            "status": user.get("status"),
            "data_limit": limit,
            "used_traffic": used,
            "remaining_bytes": remaining,
            "remaining_percent": remaining_percent,
            "remaining": _format_remaining(limit, used),
            "expire": user.get("expire"),
        }
    except (AliHappError, TypeError, ValueError) as exc:
        return {"success": False, "message": str(exc)}
    except Exception as exc:
        print(f"AliHapp subscription lookup failed for {username}: {exc}")
        return {"success": False, "message": "خطا در دریافت اطلاعات از علی‌هاپ."}


async def _send_once(client, user_id, subscription_id, alert_key, message):
    if not claim_subscription_alert(subscription_id, alert_key):
        return False
    try:
        await client.send_message(user_id, message)
        return True
    except Exception as exc:
        release_subscription_alert(subscription_id, alert_key)
        print(f"Hermes alert delivery failed for user {user_id}, {alert_key}: {exc}")
        return False


async def check_low_volume_once(client, config):
    if not config.get("hermes_check_enabled", False):
        return

    subscriptions = get_active_subscriptions()
    for subscription in subscriptions:
        user_id = subscription["user_id"]
        sub_id = subscription["id"]
        username = subscription.get("username")
        result = await get_subscription_info(username)
        if not result.get("success"):
            print(f"Hermes monitor could not inspect {username}: {result.get('message')}")
            continue

        remaining_percent = result.get("remaining_percent")
        if (config.get("low_volume_notification_enabled", True)
                and remaining_percent is not None):
            threshold = select_traffic_threshold(remaining_percent)
            if threshold is not None:
                # Mark all higher thresholds as passed, but send only the
                # closest threshold. This avoids a burst of 20/10/5% alerts
                # when the first poll finds an account already nearly empty.
                keys = [f"traffic_{item}" for item in TRAFFIC_THRESHOLDS if item >= threshold]
                new_keys = []
                for key in keys:
                    if claim_subscription_alert(sub_id, key):
                        new_keys.append(key)
                if new_keys:
                    message = (
                        "⚠️ هشدار کاهش حجم اشتراک\n\n"
                        f"📦 سرویس: {subscription.get('service_name') or 'VPN'}\n"
                        f"👤 نام کاربری: {username}\n"
                        f"💾 حجم باقی‌مانده: {result.get('remaining')}\n"
                        f"📉 کمتر از {threshold}٪ حجم اولیه باقی مانده است.\n\n"
                        "برای تمدید سرویس می‌توانید از منوی ربات اقدام کنید."
                    )
                    try:
                        await client.send_message(user_id, message)
                    except Exception as exc:
                        for key in new_keys:
                            release_subscription_alert(sub_id, key)
                        print(f"Hermes traffic alert failed for {user_id}/{username}: {exc}")

        if config.get("expiry_notification_enabled", True):
            expire = _parse_expire(result.get("expire"))
            if expire:
                seconds_left = (expire - datetime.now(timezone.utc)).total_seconds()
                if seconds_left <= 0:
                    key = "expiry_expired"
                    message = (
                        "⛔ اشتراک VPN شما منقضی شده است.\n\n"
                        f"👤 نام کاربری: {username}\n"
                        "برای تمدید از منوی ربات اقدام کنید."
                    )
                elif seconds_left <= 86400:
                    key = "expiry_1d"
                    message = (
                        "⏰ کمتر از ۲۴ ساعت تا پایان اشتراک شما باقی مانده است.\n\n"
                        f"👤 نام کاربری: {username}\n"
                        f"📅 تاریخ انقضا: {expire.astimezone().strftime('%Y/%m/%d %H:%M')}\n"
                        "برای تمدید از منوی ربات اقدام کنید."
                    )
                elif seconds_left <= 3 * 86400:
                    key = "expiry_3d"
                    message = (
                        "⏰ سه روز یا کمتر تا پایان اشتراک شما باقی مانده است.\n\n"
                        f"👤 نام کاربری: {username}\n"
                        f"📅 تاریخ انقضا: {expire.astimezone().strftime('%Y/%m/%d %H:%M')}\n"
                        "برای تمدید از منوی ربات اقدام کنید."
                    )
                else:
                    key = None
                    message = None
                if key:
                    await _send_once(client, user_id, sub_id, key, message)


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
    print("Hermes subscription monitor started (hourly traffic and expiry checks).")


async def stop_hermes_monitor():
    global _monitor_task
    if _monitor_task:
        _monitor_task.cancel()
        try:
            await _monitor_task
        except asyncio.CancelledError:
            pass
    _monitor_task = None
