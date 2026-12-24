from decimal import Decimal, ROUND_DOWN
import hashlib
import json


SECRET_CONFIG_KEYS = (
    "api_id",
    "api_hash",
    "bot_token",
    "payment_card",
    "payment_name",
    "hermes_panel_api_key"
)


def calc(price, percent):
    """
    محاسبه مبلغ تخفیف و مبلغ نهایی
    """
    price = int(price)
    percent = int(percent)

    if percent < 0:
        percent = 0

    if percent > 100:
        percent = 100

    discount = int(
        (Decimal(price) * Decimal(percent) / Decimal(100))
        .quantize(Decimal("1"), rounding=ROUND_DOWN)
    )

    final_price = price - discount

    return discount, final_price


def admin(uid, config):
    """Return True for the primary admin and all payment-only admins."""
    try:
        target = int(uid)
    except (TypeError, ValueError):
        return False
    if target <= 0:
        return False
    ids = set()
    for value in config.get("admin_ids", []):
        try:
            admin_id = int(value)
        except (TypeError, ValueError):
            continue
        if admin_id > 0:
            ids.add(admin_id)
    return target in ids


def primary_admin(uid, config):
    """Only the first valid configured admin may access full bot management."""
    try:
        target = int(uid)
    except (TypeError, ValueError):
        return False
    ids = []
    for value in config.get("admin_ids", []):
        try:
            admin_id = int(value)
        except (TypeError, ValueError):
            continue
        if admin_id > 0 and admin_id not in ids:
            ids.append(admin_id)
    return bool(ids and target == ids[0])


def payment_receipt_token(file_id):
    """Short opaque version token for invalidating stale invoice receipt buttons."""
    return hashlib.sha256(str(file_id or "").encode("utf-8")).hexdigest()[:10]


def referral_link(username, uid):
    username = str(username).replace("@", "").strip()

    return f"https://t.me/{username}?start=ref_{uid}"


def service_name_from_volume(volume_gb):
    """Create the standard package label from its traffic allowance."""
    volume = int(volume_gb)
    if volume < 1:
        raise ValueError("حجم سرویس باید بیشتر از صفر باشد.")
    return f"{volume}GB"


def service_admin_button_label(service):
    """Show package size once, even when the standard name is already '20GB'."""
    name = str(service.get("name") or "").strip()
    try:
        volume_label = service_name_from_volume(service.get("volume_gb"))
    except (TypeError, ValueError):
        volume_label = "حجم نامشخص"
    package_label = (
        name if name.casefold() == volume_label.casefold()
        else f"{name} | {volume_label}" if name
        else volume_label
    )
    return f"{package_label} | {format_price(service.get('price'))} تومان"


def service_name_after_volume_change(current_name, current_volume, new_volume):
    """Keep custom labels; update labels that were generated from the old volume."""
    name = str(current_name or "").strip()
    try:
        old_default = service_name_from_volume(current_volume)
    except (TypeError, ValueError):
        old_default = ""
    if not name or name.casefold() == old_default.casefold():
        return service_name_from_volume(new_volume)
    return name


def format_price(value):
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "0"


def safe_text(value):
    if value is None:
        return ""

    return str(value)


def normalize_username(username):
    username = str(username).strip()

    if username.startswith("@"):
        username = username[1:]

    return username


def append_username_suffix(username, suffix):
    """Append exactly two numeric digits to a username."""
    base = normalize_username(username).lower()
    suffix = str(suffix)
    if not base or not valid_username(base):
        raise ValueError("نام اصلی معتبر نیست.")
    if len(suffix) != 2 or not suffix.isdigit():
        raise ValueError("پسوند نام کاربری باید دقیقاً ۲ رقم باشد.")
    result = f"{base}{suffix}"
    if not valid_username(result):
        raise ValueError("نام کاربری نهایی معتبر نیست.")
    return result


def valid_username(username):
    username = normalize_username(username)

    if not username:
        return False

    if len(username) < 3 or len(username) > 32:
        return False

    allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"

    return all(char in allowed for char in username)


def mask_card(card):
    card = str(card).replace(" ", "")

    if len(card) <= 8:
        return card

    return f"{card[:4]} **** **** {card[-4:]}"


def save_config(config, path="config.json"):
    data = {}

    for key, value in config.items():
        if str(key).lower() in SECRET_CONFIG_KEYS:
            continue

        data[key] = value

    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            data,
            f,
            ensure_ascii=False,
            indent=2
        )


def apply_restored_config(config, path="config.json"):
    with open(path, "r", encoding="utf-8") as f:
        restored = json.load(f)

    for key, value in restored.items():
        if str(key).lower() in SECRET_CONFIG_KEYS:
            continue

        config[key] = value


def format_jalpanel_datetime(value):
    """Format a stored Gregorian timestamp as a Jalali date and local time."""
    from datetime import datetime

    raw = str(value or "").strip()
    if not raw:
        return "—"
    parsed = None
    for candidate in (raw, raw.replace("Z", "+00:00")):
        try:
            parsed = datetime.fromisoformat(candidate)
            break
        except ValueError:
            continue
    if parsed is None:
        for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(raw, pattern)
                break
            except ValueError:
                continue
    if parsed is None:
        return raw

    gy, gm, gd = parsed.year, parsed.month, parsed.day
    g_days = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    if gy > 1600:
        jy = 979
        gy -= 1600
    else:
        jy = 0
        gy -= 621
    gy2 = gy + 1 if gm > 2 else gy
    days = (
        365 * gy
        + (gy2 + 3) // 4
        - (gy2 + 99) // 100
        + (gy2 + 399) // 400
        - 80
        + gd
        + g_days[gm - 1]
    )
    jy += 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd = 1 + days % 31
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + (days - 186) % 30
    return f"{jy:04d}/{jm:02d}/{jd:02d} - {parsed:%H:%M}"
