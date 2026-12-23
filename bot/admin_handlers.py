import os
import html
import asyncio
import re
from types import SimpleNamespace
from pyrogram import filters, StopPropagation, enums
from pyrogram.errors import MessageNotModified
from pyrogram.types import (
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton
)

from bot.helpers import (
    admin, primary_admin, format_price, save_config, format_jalali_datetime,
    service_name_from_volume, service_name_after_volume_change,
    service_admin_button_label, payment_receipt_token
)
from bot.alihapp import (
    AliHappClient, AliHappError, extract_user_data, extract_subscription_url
)
from bot.keyboards import main_menu
from bot.remote_storage import store_media_message


from bot.referrals import record_successful_purchase
from bot.affiliate import record_affiliate_commission
from bot.order_locks import serialize_user_order_action


from bot.backup import (
    create_backup,
    inspect_backup,
    restore_backup
)

from bot.database import (
    get_pending_orders,
    get_pending_payment_invoices,
    get_order,
    approve_order,
    reject_order,
    save_subscription,
    add_service,
    get_services,
    get_service,
    toggle_service,
    update_service,
    delete_service,
    get_users_count,
    get_orders_count,
    get_all_user_ids,
    get_all_broadcast_chat_ids,
    remember_chat,
    create_coupon,
    get_pending_rewards,
    mark_reward_applied,
    get_referral_count,
    get_users_page,
    get_user,
    get_user_orders,
    get_user_subscriptions,
    get_subscription,
    get_subscription_by_order,
    delete_order,
    delete_pending_order,
    update_order_status,
    delete_subscription,
    update_subscription_fields,
    update_subscription_status,
    update_subscriptions_status_by_username,
    reset_user_info,
    get_tutorials,
    get_tutorial,
    update_tutorial_field,
    add_tutorial,
    toggle_tutorial,
    delete_tutorial,
    create_invoice,
    get_invoice,
    get_user_invoices,
    mark_invoice_paid,
    reject_invoice_receipt,
    record_invoice_partial_payment,
    set_setting,
    get_setting,
    credit_order_cashback,
    get_wallet_balance,
    get_wallet_transactions,
    get_wallet_bonus_percent,
    get_partner_discount_percent,
    get_user_financial_summary,
    get_user_financial_history,
    adjust_wallet_balance,
    refund_wallet_order,
    add_partner,
    remove_partner,
    get_partners,
    clear_subscription_alerts,
    get_due_receipt_orders,
    set_user_blocked
)


from bot.state_store import PersistentStateMap

admin_states = PersistentStateMap("admin", ttl_seconds=24 * 60 * 60)
_ali_admin_states = PersistentStateMap("ali_admin", ttl_seconds=30 * 60)
_AUTO_APPROVAL_TASK = None


async def stop_auto_approval_worker():
    global _AUTO_APPROVAL_TASK
    task = _AUTO_APPROVAL_TASK
    _AUTO_APPROVAL_TASK = None
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

def _is_definite_api_rejection(exc):
    # Refund only when the provider explicitly rejected the request.
    # Timeouts/5xx can be ambiguous because a remote mutation may have succeeded.
    message = str(exc)
    return any(f"({status})" in message for status in (400, 401, 403, 404, 422))


def _order_status_label(status):
    return {
        "pending": "در انتظار بررسی ⏳",
        "approved": "تأیید پرداخت‌شده ✅",
        "rejected": "رد شده ❌",
        "completed": "تکمیل‌شده ✅",
        "refunded": "وجه برگشت داده شد 💰",
    }.get(str(status or "").lower(), "نامشخص")



def admin_reply_menu():
    """
    کیبورد ثابت پایین صفحه برای پنل مدیریت
    """
    return ReplyKeyboardMarkup(
        [
            [
                KeyboardButton("🧾 سفارش‌های در انتظار"),
                KeyboardButton("📦 مدیریت سرویس‌ها")
            ],
            [
                KeyboardButton("🧰 مدیریت اشتراک‌ها"),
                KeyboardButton("👮 مدیریت ادمین‌ها")
            ],
            [
                KeyboardButton("⏱️ تأیید خودکار رسید"),
                KeyboardButton("💰 تنظیمات مالی")
            ],
            [
                KeyboardButton("👥 کاربران"),
                KeyboardButton("📊 آمار")
            ],
            [
                KeyboardButton("🎟️ کد تخفیف"),
                KeyboardButton("🎁 پاداش‌های دعوت")
            ],
            [
                KeyboardButton("📢 پیام همگانی"),
                KeyboardButton("⚙️ تنظیمات دکمه‌ها")
            ],
            [
                KeyboardButton("💳 تنظیمات پرداخت"),
                KeyboardButton("💰 قیمت هر گیگ")
            ],
            [KeyboardButton("🤝 مدیریت همکاران")],
            [KeyboardButton("🎥 مدیریت استریمرها")],
            [KeyboardButton("⏸ کنترل فروش")],
            [KeyboardButton("📚 مدیریت آموزش")],
            [
                KeyboardButton("💾 پشتیبان‌گیری"),
                KeyboardButton("♻️ بازگردانی بکاپ")
            ],
            [
                KeyboardButton("🏠 منوی کاربر")
            ]
        ],
        resize_keyboard=True,
        is_persistent=True
    )


def admin_panel_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "🧾 سفارش‌های در انتظار",
                    callback_data="admin_pending"
                )
            ],
            [
                InlineKeyboardButton(
                    "📦 مدیریت سرویس‌ها",
                    callback_data="admin_services"
                )
            ],
            [
                InlineKeyboardButton(
                    "🧰 مدیریت اشتراک‌ها",
                    callback_data="ali_admin_home"
                )
            ],
            [
                InlineKeyboardButton(
                    "👥 کاربران",
                    callback_data="admin_users"
                )
            ],
            [
                InlineKeyboardButton(
                    "📊 آمار",
                    callback_data="admin_stats"
                )
            ],
            [
                InlineKeyboardButton(
                    "🎟️ کد تخفیف",
                    callback_data="admin_coupon"
                )
            ],
            [
                InlineKeyboardButton(
                    "🎁 پاداش‌های دعوت",
                    callback_data="admin_rewards"
                )
            ],
            [
                InlineKeyboardButton(
                    "🎥 مدیریت استریمرها",
                    callback_data="admin_affiliates"
                )
            ],
            [
                InlineKeyboardButton(
                    "📢 پیام همگانی",
                    callback_data="admin_broadcast"
                )
            ],
            [
                InlineKeyboardButton(
                    "⚙️ تنظیمات دکمه‌ها",
                    callback_data="admin_buttons"
                )
            ],
            [
                InlineKeyboardButton(
                    "💳 تنظیمات پرداخت",
                    callback_data="admin_payment"
                )
            ],
            [
                InlineKeyboardButton(
                    "💰 تنظیمات مالی",
                    callback_data="admin_finance_settings"
                )
            ],
            [
                InlineKeyboardButton(
                    "⏱️ تأیید خودکار رسید",
                    callback_data="admin_auto_approval"
                )
            ],
            [
                InlineKeyboardButton(
                    "👮 مدیریت ادمین‌ها",
                    callback_data="admin_admins"
                )
            ],
            [
                InlineKeyboardButton(
                    "📚 مدیریت آموزش",
                    callback_data="admin_tutorials"
                )
            ],
        ]
    )


def payment_admin_reply_menu():
    """A restricted keyboard for secondary admins: payment review only."""
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton("🧾 پرداخت‌های در انتظار")],
            [KeyboardButton("🏠 منوی کاربر")]
        ],
        resize_keyboard=True,
        is_persistent=True
    )


def payment_admin_panel_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🧾 پرداخت‌های در انتظار", callback_data="admin_pending")]
    ])


def pending_payment_review(user_id=None, config=None):
    orders = get_pending_orders()
    if user_id is not None and config is not None and not _is_primary_admin(user_id, config):
        orders = [item for item in orders if str(item.get("receipt_file_id") or "").strip()]
    invoices = get_pending_payment_invoices()
    rows = []
    for order in orders:
        order_type = order.get("order_type", "buy")
        request_icon = "🛒" if order_type == "buy" else "🔄"
        rows.append([InlineKeyboardButton(
            f"{request_icon} سفارش #{order['id']} | {order.get('service_name') or '—'} | "
            f"{format_price(order.get('final_price'))} | "
            f"{'📎 رسید دارد' if order.get('receipt_file_id') else '⏳ بدون رسید'}",
            callback_data=f"admin_order_{order['id']}"
        )])
    for invoice in invoices:
        label = "شارژ کیف پول" if invoice.get("invoice_type") == "wallet_topup" else (invoice.get("title") or "فاکتور")
        remaining = max(0, int(invoice.get("total_amount") or 0) - int(invoice.get("paid_amount") or 0))
        customer = get_user(invoice["user_id"]) or {}
        customer_name = " ".join(
            part for part in (customer.get("first_name"), customer.get("last_name")) if part
        ).strip() or str(customer.get("username") or invoice["user_id"])
        rows.append([InlineKeyboardButton(
            f"💳 {customer_name[:22]} | #{invoice['id']} | {label} | {format_price(remaining)} تومان",
            callback_data=f"admin_invoice_review_{invoice['id']}"
        )])
    rows.append([InlineKeyboardButton("⬅️ بازگشت", callback_data="admin_home")])
    if not orders and not invoices:
        return "🧾 هیچ پرداختی با رسیدِ در انتظار بررسی وجود ندارد.", InlineKeyboardMarkup(rows)
    return "🧾 پرداخت‌های دارای رسید و در انتظار بررسی:", InlineKeyboardMarkup(rows)


def restore_confirm_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✅ تأیید بازگردانی",
                    callback_data="admin_restore_confirm"
                )
            ],
            [
                InlineKeyboardButton(
                    "❌ لغو",
                    callback_data="admin_home"
                )
            ]
        ]
    )


def admin_tutorials_keyboard(tutorials):
    rows = []

    for item in tutorials:
        status = "🟢" if item["active"] else "🔴"
        rows.append(
            [
                InlineKeyboardButton(
                    f"{status} {item['title']}",
                    callback_data=f"admin_tut_{item['id']}"
                )
            ]
        )

    rows.append(
        [
            InlineKeyboardButton(
                "➕ افزودن دکمه آموزش",
                callback_data="admin_tut_add"
            )
        ]
    )

    rows.append(
        [
            InlineKeyboardButton(
                "⬅️ بازگشت",
                callback_data="admin_home"
            )
        ]
    )

    return InlineKeyboardMarkup(rows)


def admin_tutorial_item_keyboard(tutorial_id):
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✏️ ویرایش متن",
                    callback_data=f"admin_tut_text_{tutorial_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "📎 تنظیم فایل نصب",
                    callback_data=f"admin_tut_file_{tutorial_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "🎬 تنظیم ویدیو",
                    callback_data=f"admin_tut_video_{tutorial_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "🔄 روشن/خاموش",
                    callback_data=f"admin_tut_toggle_{tutorial_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "🗑 حذف",
                    callback_data=f"admin_tut_del_{tutorial_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "⬅️ بازگشت",
                    callback_data="admin_tutorials"
                )
            ]
        ]
    )


def users_page_keyboard(offset, total, page_size=10):
    rows = []

    if offset > 0:
        rows.append(
            [
                InlineKeyboardButton(
                    "⬅️ قبلی",
                    callback_data=f"admin_users_page_{max(0, offset - page_size)}"
                )
            ]
        )

    if offset + page_size < total:
        rows.append(
            [
                InlineKeyboardButton(
                    "بعدی ➡️",
                    callback_data=f"admin_users_page_{offset + page_size}"
                )
            ]
        )

    rows.append(
        [
            InlineKeyboardButton(
                "⬅️ بازگشت",
                callback_data="admin_home"
            )
        ]
    )

    return InlineKeyboardMarkup(rows)


def back_admin_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "⬅️ بازگشت",
                    callback_data="admin_home"
                )
            ]
        ]
    )


def service_admin_keyboard(services):
    rows = []

    for service in services:
        status = "🟢" if service["active"] else "🔴"

        rows.append(
            [
                InlineKeyboardButton(
                    f"{status} {service_admin_button_label(service)}",
                    callback_data=f"admin_service_{service['id']}"
                )
            ]
        )

    rows.append(
        [
            InlineKeyboardButton(
                "➕ افزودن سرویس",
                callback_data="admin_add_service"
            )
        ]
    )

    rows.append(
        [
            InlineKeyboardButton(
                "⬅️ بازگشت",
                callback_data="admin_home"
            )
        ]
    )

    return InlineKeyboardMarkup(rows)


def service_detail_keyboard(service_id):
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "✏️ ویرایش نام",
                    callback_data=f"svc_edit_name_{service_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "💾 ویرایش حجم",
                    callback_data=f"svc_edit_vol_{service_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "💰 ویرایش قیمت",
                    callback_data=f"svc_edit_price_{service_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "🔄 فعال / غیرفعال",
                    callback_data=f"svc_toggle_{service_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "🗑 حذف سرویس",
                    callback_data=f"svc_del_{service_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "⬅️ بازگشت به لیست",
                    callback_data="admin_services"
                )
            ]
        ]
    )


def _order_callback_user_id(client, query):
    try:
        order_id = int(query.data.rsplit("_", 1)[1])
    except (AttributeError, TypeError, ValueError):
        return None
    order = get_order(order_id)
    return order.get("user_id") if order else None


def order_keyboard(order_id, has_receipt=True, status="pending", allow_delete=True):
    rows = []
    if status == "pending" and has_receipt:
        rows.append([
            InlineKeyboardButton(
                "✅ تأیید پرداخت",
                callback_data=f"admin_approve_{order_id}"
            ),
            InlineKeyboardButton(
                "❌ رد پرداخت",
                callback_data=f"admin_reject_{order_id}"
            )
        ])
    elif status == "pending":
        rows.append([InlineKeyboardButton(
            "⏳ منتظر ارسال رسید مشتری",
            callback_data=f"admin_order_{order_id}"
        )])
    if status == "pending" and allow_delete:
        rows.append([InlineKeyboardButton(
            "🗑 حذف سفارش بدون اطلاع کاربر",
            callback_data=f"admin_delete_silent_{order_id}"
        )])
    rows.append([InlineKeyboardButton(
        "⬅️ بازگشت",
        callback_data="admin_pending"
    )])
    return InlineKeyboardMarkup(rows)



def _financial_switch_enabled(key, default=True):
    fallback = "1" if default else "0"
    value = str(get_setting(key, fallback) or "").strip().lower()
    return value in ("1", "true", "yes", "on", "enabled")


def _financial_setting_percent(key, default):
    try:
        value = int(get_setting(key, str(default)))
    except (TypeError, ValueError):
        value = int(default)
    return max(0, min(100, value))


def financial_settings_keyboard():
    wallet_on = _financial_switch_enabled("wallet_bonus_enabled", True)
    partner_on = _financial_switch_enabled("partner_discount_enabled", True)
    wallet_percent = _financial_setting_percent("wallet_bonus_percent", 10)
    partner_percent = _financial_setting_percent("partner_discount_percent", 15)
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            f"{'🟢' if wallet_on else '🔴'} بازگشت وجه و پاداش کیف پول: {'روشن' if wallet_on else 'خاموش'}",
            callback_data="admin_fin_toggle_wallet"
        )],
        [InlineKeyboardButton(
            f"✏️ درصد پاداش کیف پول: {wallet_percent}٪",
            callback_data="admin_fin_percent_wallet"
        )],
        [InlineKeyboardButton(
            f"{'🟢' if partner_on else '🔴'} تخفیف همکار: {'روشن' if partner_on else 'خاموش'}",
            callback_data="admin_fin_toggle_partner"
        )],
        [InlineKeyboardButton(
            f"✏️ درصد تخفیف همکار: {partner_percent}٪",
            callback_data="admin_fin_percent_partner"
        )],
        [InlineKeyboardButton("⬅️ بازگشت به پنل مدیریت", callback_data="admin_home")]
    ])


def financial_settings_text():
    wallet_percent = _financial_setting_percent("wallet_bonus_percent", 10)
    partner_percent = _financial_setting_percent("partner_discount_percent", 15)
    wallet_on = _financial_switch_enabled("wallet_bonus_enabled", True)
    partner_on = _financial_switch_enabled("partner_discount_enabled", True)
    return (
        "💰 تنظیمات مالی Hermes\n\n"
        f"🎁 پاداش کیف پول: {'روشن' if wallet_on else 'خاموش'} | درصد: {wallet_percent}٪\n"
        "این درصد برای هدیه شارژ کیف پول و بازگشت وجه خرید کارت‌به‌کارت است.\n\n"
        f"🤝 تخفیف همکار: {'روشن' if partner_on else 'خاموش'} | درصد: {partner_percent}٪\n"
        "این تخفیف هنگام محاسبه قیمت سفارش همکاران اعمال می‌شود.\n\n"
        "درصد هر بخش از صفر تا ۱۰۰ قابل تنظیم است. خاموش‌کردن، درصد ذخیره‌شده را حذف نمی‌کند."
    )


def user_detail_keyboard(user_id, is_blocked=False):
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "🧾 سفارش‌ها",
                    callback_data=f"admin_uorders_{user_id}"
                ),
                InlineKeyboardButton(
                    "📦 اشتراک‌ها",
                    callback_data=f"admin_usubs_{user_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "🧾 ساخت فاکتور پرداختی",
                    callback_data=f"admin_invoice_{user_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "💰 کیف پول",
                    callback_data=f"admin_wallet_{user_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "📊 گزارش مالی و پرداخت‌ها",
                    callback_data=f"admin_ufin_{user_id}_0"
                )
            ],
            [
                InlineKeyboardButton(
                    "✉️ پیام به کاربر",
                    callback_data=f"admin_msg_{user_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "✅ رفع مسدودی کاربر" if is_blocked else "🚫 مسدود کردن کاربر",
                    callback_data=f"admin_user_unblock_{user_id}" if is_blocked
                    else f"admin_user_block_{user_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "♻️ ریست اطلاعات",
                    callback_data=f"admin_ureset_{user_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "⬅️ بازگشت به لیست",
                    callback_data="admin_users"
                )
            ]
        ]
    )



def buttons_keyboard(config):
    items = [
        ("buy_enabled", "🛒 خرید سرویس"),
        ("renew_enabled", "🔄 تمدید"),
        ("subscriptions_enabled", "📦 اشتراک‌های من"),
        ("status_enabled", "📊 وضعیت اشتراک"),
        ("referral_enabled", "👥 دعوت دوستان"),
        ("coupon_enabled", "🎟️ کد تخفیف"),
        ("order_history_enabled", "📜 تاریخچه سفارش‌ها"),
        ("account_enabled", "👤 حساب من"),
        ("support_enabled", "☎️ پشتیبانی"),
        ("tutorial_enabled", "📚 آموزش"),
        ("free_test_enabled", "🎁 تست رایگان"),
        ("festival_enabled", "🎉 جشنواره")
    ]

    rows = []

    for key, title in items:
        enabled = bool(config.get(key, True))
        status = "🟢" if enabled else "🔴"

        rows.append(
            [
                InlineKeyboardButton(
                    f"{status} {title}",
                    callback_data=f"admin_toggle_{key}"
                )
            ]
        )

    rows.append(
        [
            InlineKeyboardButton(
                "⬅️ بازگشت",
                callback_data="admin_home"
            )
        ]
    )

    return InlineKeyboardMarkup(rows)


def _configured_admin_ids(config):
    result = []
    for value in config.get("admin_ids", []):
        try:
            admin_id = int(value)
        except (TypeError, ValueError):
            continue
        if admin_id > 0 and admin_id not in result:
            result.append(admin_id)
    return result


def _is_primary_admin(user_id, config):
    return primary_admin(user_id, config)


def _auto_approval_value():
    value = str(get_setting("receipt_auto_approve_minutes", "manual") or "manual").strip()
    return value if value in {"manual", "0", "30", "60", "120"} else "manual"


def auto_approval_keyboard():
    current = _auto_approval_value()
    options = [
        ("manual", "👤 دستی (پیش‌فرض)"),
        ("0", "⚡ فوری (حداکثر حدود ۵ ثانیه)"),
        ("30", "🕧 بعد از ۳۰ دقیقه"),
        ("60", "🕐 بعد از ۱ ساعت"),
        ("120", "🕑 بعد از ۲ ساعت"),
    ]
    rows = []
    for value, label in options:
        rows.append([InlineKeyboardButton(
            ("✅ " if current == value else "") + label,
            callback_data=f"admin_auto_approval_{value}"
        )])
    rows.append([InlineKeyboardButton("⬅️ بازگشت", callback_data="admin_home")])
    return InlineKeyboardMarkup(rows)


def auto_approval_text():
    value = _auto_approval_value()
    labels = {
        "manual": "تأیید دستی توسط ادمین",
        "0": "بلافاصله پس از دریافت رسید",
        "30": "۳۰ دقیقه پس از دریافت رسید",
        "60": "۱ ساعت پس از دریافت رسید",
        "120": "۲ ساعت پس از دریافت رسید",
    }
    api_status = (
        "🟢 کلید اتصال AliHapp تنظیم شده است."
        if AliHappClient().configured
        else "🔴 کلید ALIHAPP_API_KEY تنظیم نشده؛ تأیید خودکار و ساخت سرویس اجرا نخواهد شد."
    )
    return (
        "⏱️ تنظیم تأیید خودکار رسیدها\n\n"
        f"وضعیت فعلی: {labels[value]}\n"
        f"{api_status}\n\n"
        "در حالت خودکار، پس از پایان زمان انتخاب‌شده، سفارش به‌صورت خودکار تأیید و ساخت سرویس شروع می‌شود. "
        "حالت فوری تقریباً هر ۵ ثانیه بررسی می‌شود؛ اگر هاست خاموش باشد، بعد از روشن‌شدن دوباره بررسی خواهد شد.\n\n"
        "⚠️ این قابلیت واریز واقعی را از بانک بررسی نمی‌کند؛ فقط دریافت عکس رسید را مبنا قرار می‌دهد. "
        "بنابراین رسید جعلی هم ممکن است باعث فعال‌شدن سرویس شود. حالت دستی امن‌ترین گزینه است."
    )


def admin_management_text(config):
    ids = _configured_admin_ids(config)
    lines = ["👮 مدیریت ادمین‌های ربات", ""]
    for index, admin_id in enumerate(ids):
        lines.append(
            f"{'👑 مدیر اصلی' if index == 0 else '🛡️ ادمین'}: <code>{admin_id}</code>"
        )
    if not ids:
        lines.append("هیچ ادمینی ثبت نشده است.")
    lines.extend([
        "",
        "ادمین‌های اضافه‌شده فقط به بررسی و تأیید/رد پرداخت‌ها و شارژ کیف پول دسترسی دارند؛ دسترسی کامل فقط برای مدیر اصلی است.\n"
        "برای دریافت پیام‌های سفارش و پرداخت، ادمین جدید باید حداقل یک‌بار ربات را Start کرده باشد."
    ])
    return "\n".join(lines)


def admin_management_keyboard(config):
    ids = _configured_admin_ids(config)
    rows = [[InlineKeyboardButton("➕ افزودن ادمین", callback_data="admin_add_admin")]]
    for index, admin_id in enumerate(ids):
        if index == 0:
            continue
        rows.append([InlineKeyboardButton(
            f"🗑 حذف ادمین {admin_id}",
            callback_data=f"admin_remove_admin_{admin_id}"
        )])
    rows.append([InlineKeyboardButton("⬅️ بازگشت", callback_data="admin_home")])
    return InlineKeyboardMarkup(rows)


def register(app, config):

    @app.on_callback_query(group=-100)
    async def restrict_secondary_admin_callbacks(client, query):
        user_id = query.from_user.id if query.from_user else None
        if not user_id or not admin(user_id, config) or _is_primary_admin(user_id, config):
            return
        data = str(query.data or "")
        allowed = (
            data in {"admin_home", "admin_pending"}
            or bool(re.fullmatch(
                r"admin_(?:order|approve|reject|invoice_review)_\d+",
                data
            ))
            or bool(re.fullmatch(
                r"admin_invoice_(?:approve|partial|reject)_\d+_[a-f0-9]{10}",
                data
            ))
        )
        if allowed:
            return
        if data.startswith(("admin_", "ali_admin_", "svc_", "store_")):
            try:
                await query.message.edit_reply_markup(None)
            except Exception:
                pass
            await query.answer(
                "این بخش برای مدیر اصلی است یا دکمه قدیمی شده؛ فقط پرداخت‌ها را از فهرست پرداخت‌های در انتظار بررسی کنید.",
                show_alert=True
            )
            raise StopPropagation

    # Track every chat where the bot receives an update.
    @app.on_message(filters.all, group=-100)
    async def remember_broadcast_destination(client, message):
        chat = getattr(message, "chat", None)
        if chat and chat.id:
            try:
                remember_chat(chat.id, getattr(chat, "type", None),
                              getattr(chat, "title", None) or getattr(chat, "username", None))
            except Exception as exc:
                print(f"Broadcast chat registration error: {exc}")

    # Copy complete messages so photos, captions, formatting and files work.
    @app.on_message(
        filters.private & (
            filters.text | filters.photo | filters.video | filters.document |
            filters.animation | filters.audio | filters.voice | filters.video_note
        ),
        group=-2
    )
    async def admin_broadcast_message(client, message):
        user_id = message.from_user.id if message.from_user else None
        if not user_id or not primary_admin(user_id, config):
            return
        if (admin_states.get(user_id) or {}).get("step") != "broadcast":
            return
        admin_states.pop(user_id, None)
        targets = get_all_broadcast_chat_ids()
        success = failed = 0
        await message.reply_text(f"📢 ارسال پیام به {len(targets)} گفتگو شروع شد...")
        for target_id in targets:
            try:
                await client.copy_message(target_id, message.chat.id, message.id)
                success += 1
            except Exception as exc:
                failed += 1
                print(f"Broadcast failed for chat {target_id}: {exc}")
        await message.reply_text(
            "📢 ارسال پیام همگانی تمام شد.\n\n"
            f"✅ موفق: {success}\n❌ ناموفق: {failed}",
            reply_markup=admin_reply_menu()
        )
        raise StopPropagation
    # Cancel an unfinished admin text-input workflow when the admin chooses
    # a customer-facing menu button. Let the normal user handler process it.
    @app.on_message(
        filters.private & filters.text,
        group=-20
    )
    async def cancel_admin_input_on_customer_navigation(client, message):
        user_id = message.from_user.id
        if not admin(user_id, config):
            return
        # Any menu/command leaves the current text-input workflow first.
        # This runs before broadcast (-2), wallet input (-10), and admin text (-1).
        text = " ".join(
            (message.text or "").replace("\\ufe0e", "").replace("\\ufe0f", "")
            .replace("\\u200b", "").replace("\\u200e", "").replace("\\u200f", "")
            .split()
        )
        if text in {"/start", "/admin"}:
            admin_states.pop(user_id, None)
            return

        navigation_labels = {
            "🛒 خرید سرویس",
            "🔄 تمدید",
            "💰 کیف پول",
            "📦 اشتراک‌های من",
            "📊 وضعیت اشتراک",
            "👥 دعوت دوستان",
            "🎟️ کد تخفیف",
            "📜 تاریخچه سفارش‌ها",
            "👤 حساب من",
            "☎️ پشتیبانی",
            "📚 آموزش",
            "⚙️ پنل مدیریت",
            "⏸ کنترل فروش",
            "🎁 تست رایگان",
            "🎉 جشنواره",
            "🏠 منوی اصلی",
            "⬅️ بازگشت",
            "❌ لغو سفارش",
            "🏠 منوی کاربر",
            "🧾 سفارش‌های در انتظار",
            "🧾 پرداخت‌های در انتظار",
            "🧰 مدیریت اشتراک‌ها", "👮 مدیریت ادمین‌ها", "⏱️ تأیید خودکار رسید",
            "📦 مدیریت سرویس‌ها",
            "👥 کاربران",
            "📊 آمار",
            "🎁 پاداش‌های دعوت",
            "📢 پیام همگانی",
            "⚙️ تنظیمات دکمه‌ها",
            "💳 تنظیمات پرداخت",
            "💰 قیمت هر گیگ",
            "💰 تنظیمات مالی",
            "🧰 مدیریت اشتراک‌ها", "👮 مدیریت ادمین‌ها", "⏱️ تأیید خودکار رسید",
            "🤝 مدیریت همکاران",
            "🎥 مدیریت استریمرها",
            "📚 مدیریت آموزش",
            "💾 پشتیبان‌گیری",
            "♻️ بازگردانی بکاپ",
        }
        if text in navigation_labels:
            admin_states.pop(user_id, None)

    # =========================================================
    # /start برای ادمین
    # =========================================================

    @app.on_message(
        filters.private & filters.command("start"),
        group=-1
    )
    async def admin_start(client, message):

        user_id = message.from_user.id

        if not admin(user_id, config):
            return

        if _is_primary_admin(user_id, config):
            await message.reply_text(
                "👋 سلام مدیر اصلی عزیز.\n\n⚙️ دسترسی کامل مدیریت برای شما فعال است.",
                reply_markup=admin_reply_menu()
            )
        else:
            await message.reply_text(
                "👋 سلام. دسترسی شما محدود به بررسی پرداخت‌ها و شارژ کیف پول است.",
                reply_markup=payment_admin_reply_menu()
            )
        raise StopPropagation

    # =========================================================
    # /admin
    # =========================================================

    @app.on_message(
        filters.private & filters.command("admin"),
        group=-1
    )
    async def admin_command(client, message):

        user_id = message.from_user.id

        if not admin(user_id, config):
            return

        if _is_primary_admin(user_id, config):
            await message.reply_text("⚙️ پنل مدیریت", reply_markup=admin_reply_menu())
        else:
            await message.reply_text(
                "🧾 پنل بررسی پرداخت‌ها",
                reply_markup=payment_admin_reply_menu()
            )
            await message.reply_text(
                "فقط رسید سفارش‌ها و فاکتورهای پرداختی را می‌توانید بررسی کنید. از دکمه پایین صفحه استفاده کنید.",
                reply_markup=payment_admin_reply_menu()
            )
        raise StopPropagation

    # =========================================================
    # پیام‌های متنی ادمین
    # =========================================================

    @app.on_message(
        filters.private
        & filters.text
        & ~filters.command(["start", "admin"]),
        group=-1
    )
    async def admin_text(client, message):

        user_id = message.from_user.id

        if not admin(user_id, config):
            return

        text = message.text.strip()

        if not _is_primary_admin(user_id, config):
            state = admin_states.get(user_id) or {}
            if state.get("step") == "invoice_partial_amount":
                try:
                    amount = int(text.replace(",", "").replace("٬", ""))
                    if amount <= 0:
                        raise ValueError("مبلغ باید بیشتر از صفر باشد.")
                    result = record_invoice_partial_payment(
                        state["invoice_id"], amount, created_by=user_id,
                        expected_receipt_file_id=state.get("receipt_file_id", "")
                    )
                    if not result:
                        raise ValueError("فاکتور دیگر در انتظار پرداخت نیست.")
                except ValueError as exc:
                    await message.reply_text(str(exc) or "مبلغ معتبر نیست.")
                    raise StopPropagation
                invoice_id = state["invoice_id"]
                admin_states.pop(user_id, None)
                if result["completed"]:
                    invoice = get_invoice(invoice_id) or {}
                    if invoice.get("invoice_type") == "wallet_topup":
                        topup_amount = int(invoice.get("base_amount") or result["paid_amount"])
                        bonus_percent = get_wallet_bonus_percent(result['user_id'])
                        bonus = topup_amount * bonus_percent // 100
                        bonus_line = (
                            f"🎁 هدیه {bonus_percent}٪: {format_price(bonus)} تومان"
                            if bonus_percent > 0 else "🎁 هدیه شارژ: برای این حساب اعمال نمی‌شود."
                        )
                        customer_message = (
                            f"✅ شارژ کیف پول شما تکمیل شد.\n"
                            f"💵 مبلغ شارژ: {format_price(topup_amount)} تومان\n"
                            f"{bonus_line}\n"
                            f"💰 موجودی جدید: {format_price(get_wallet_balance(result['user_id']))} تومان"
                        )
                        await message.reply_text(f"✅ شارژ کیف پول فاکتور #{invoice_id} تکمیل شد.")
                    else:
                        customer_message = f"✅ پرداخت فاکتور #{invoice_id} به‌طور کامل ثبت شد."
                        await message.reply_text(f"✅ پرداخت فاکتور #{invoice_id} کامل شد.")
                    try:
                        await client.send_message(result["user_id"], customer_message)
                    except Exception:
                        pass
                else:
                    await message.reply_text(
                        f"✅ پرداخت جزئی ثبت شد.\nپرداخت‌شده: {format_price(result['paid_amount'])} تومان\n"
                        f"مانده فاکتور: {format_price(result['remaining'])} تومان"
                    )
                    try:
                        await client.send_message(
                            result["user_id"],
                            f"💳 پرداخت جزئی فاکتور #{invoice_id} ثبت شد.\n"
                            f"مانده قابل پرداخت: {format_price(result['remaining'])} تومان"
                        )
                    except Exception:
                        pass
                raise StopPropagation

            if text in {"🧾 سفارش‌های در انتظار", "🧾 پرداخت‌های در انتظار"}:
                review_text, review_markup = pending_payment_review(user_id, config)
                await message.reply_text(review_text, reply_markup=review_markup)
                raise StopPropagation
            if text == "⚙️ پنل مدیریت":
                admin_states.pop(user_id, None)
                await message.reply_text(
                    "🧾 پنل بررسی پرداخت‌ها",
                    reply_markup=payment_admin_reply_menu()
                )
                await message.reply_text(
                    "فقط رسید سفارش‌ها و فاکتورهای پرداختی در دسترس شماست. از دکمه پایین صفحه استفاده کنید.",
                    reply_markup=payment_admin_reply_menu()
                )
                raise StopPropagation
            if text == "🏠 منوی کاربر":
                admin_states.pop(user_id, None)
                await message.reply_text(
                    "🏠 منوی کاربر",
                    reply_markup=main_menu(config, is_admin=False)
                )
                raise StopPropagation
            if state:
                admin_states.pop(user_id, None)
                await message.reply_text(
                    "⛔ دسترسی شما فقط برای بررسی پرداخت‌هاست؛ عملیات قبلی لغو شد."
                )
                raise StopPropagation
            restricted_menu_labels = {
                "📦 مدیریت سرویس‌ها", "👥 کاربران", "📊 آمار", "🎟️ کد تخفیف",
                "🎁 پاداش‌های دعوت", "📢 پیام همگانی", "⚙️ تنظیمات دکمه‌ها",
                "💳 تنظیمات پرداخت", "💰 قیمت هر گیگ", "💰 تنظیمات مالی",
                "🤝 مدیریت همکاران", "🎥 مدیریت استریمرها", "📚 مدیریت آموزش", "💾 پشتیبان‌گیری",
                "♻️ بازگردانی بکاپ", "⏱️ تأیید خودکار رسید", "⏸ کنترل فروش"
            }
            if text in restricted_menu_labels:
                await message.reply_text("⛔ این بخش فقط برای مدیر اصلی فعال است.")
                raise StopPropagation
            return

        # =====================================================
        # دکمه ثابت پنل مدیریت
        # =====================================================

        if text == "⚙️ پنل مدیریت":

            admin_states.pop(
                user_id,
                None
            )

            await message.reply_text(
                "⚙️ پنل مدیریت\n\n"
                "از دکمه‌های پایین صفحه استفاده کنید.",
                reply_markup=admin_reply_menu()
            )
            await message.reply_text(
                "از دکمه‌های پایین صفحه برای ورود به بخش‌های مدیریت استفاده کنید.",
                reply_markup=admin_reply_menu()
            )

            raise StopPropagation

        if text == "🏠 منوی کاربر":

            admin_states.pop(user_id, None)

            await message.reply_text(
                "🏠 منوی کاربر",
                reply_markup=main_menu(
                    config,
                    is_admin=False
                )
            )

            raise StopPropagation

        # دکمه‌های ثابت پنل (ReplyKeyboard)
        if text == "🧾 سفارش‌های در انتظار":

            orders = get_pending_orders()

            if not orders:
                await message.reply_text(
                    "🧾 هیچ سفارش در انتظاری وجود ندارد.",
                    reply_markup=admin_reply_menu()
                )
                raise StopPropagation

            rows = []

            for order in orders:
                rows.append(
                    [
                        InlineKeyboardButton(
                            f"#{order['id']} | "
                            f"{order['service_name']} | "
                            f"{format_price(order['final_price'])}",
                            callback_data=f"admin_order_{order['id']}"
                        )
                    ]
                )

            await message.reply_text(
                "🧾 سفارش‌های در انتظار:",
                reply_markup=InlineKeyboardMarkup(rows)
            )

            raise StopPropagation

        if text == "🧰 مدیریت اشتراک‌ها":
            admin_states.pop(user_id, None)
            await message.reply_text(
                "🧰 مدیریت اشتراک‌ها را باز کنید:",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("ورود به مدیریت اشتراک‌ها", callback_data="ali_admin_home")
                ]])
            )
            raise StopPropagation

        if text == "⏱️ تأیید خودکار رسید":
            admin_states.pop(user_id, None)
            await message.reply_text(
                auto_approval_text(),
                reply_markup=auto_approval_keyboard()
            )
            raise StopPropagation

        if text == "👮 مدیریت ادمین‌ها":
            admin_states.pop(user_id, None)
            await message.reply_text(
                admin_management_text(config),
                reply_markup=admin_management_keyboard(config),
                parse_mode=enums.ParseMode.HTML
            )
            raise StopPropagation

        if text == "📦 مدیریت سرویس‌ها":

            services = get_services(False)

            await message.reply_text(
                "📦 مدیریت سرویس‌ها",
                reply_markup=service_admin_keyboard(services)
            )

            raise StopPropagation

        if text == "👥 کاربران":

            count = get_users_count()
            page_size = 20
            users = get_users_page(0, page_size)

            lines = [
                "👥 کاربران\n",
                f"تعداد کل: {count}\n",
                "برای مشاهده جزئیات، نام کاربر را انتخاب کنید."
            ]

            rows = []
            for index in range(0, len(users), 2):
                row = []
                for u in users[index:index + 2]:
                    name = u.get("first_name") or u.get("username") or "بدون نام"
                    row.append(InlineKeyboardButton(
                        f"👤 {name}"[:60],
                        callback_data=f"admin_user_{u['id']}"
                    ))
                rows.append(row)

            if count > page_size:
                rows.append([
                    InlineKeyboardButton(
                        "بعدی ➡️",
                        callback_data=f"admin_users_page_{page_size}"
                    )
                ])

            rows.append([
                InlineKeyboardButton(
                    "⬅️ بازگشت",
                    callback_data="admin_home"
                )
            ])

            await message.reply_text(
                "\n".join(lines),
                reply_markup=InlineKeyboardMarkup(rows),
                parse_mode=enums.ParseMode.HTML
            )

            raise StopPropagation

        if text == "📊 آمار":

            users = get_users_count()
            orders = get_orders_count()
            pending = len(get_pending_orders())

            await message.reply_text(
                "📊 آمار ربات\n\n"
                f"👥 کاربران: {users}\n"
                f"🧾 کل سفارش‌ها: {orders}\n"
                f"⏳ در انتظار: {pending}",
                reply_markup=admin_reply_menu()
            )

            raise StopPropagation

        if text == "🎟️ کد تخفیف":

            admin_states[user_id] = {
                "step": "coupon"
            }

            await message.reply_text(
                "🎟️ کد تخفیف را این‌طور بفرستید:\n\n"
                "کد درصد\n\n"
                "مثال:\nHERMES20 20"
            )

            raise StopPropagation

        if text == "🎁 پاداش‌های دعوت":

            rewards = get_pending_rewards()

            if not rewards:
                await message.reply_text(
                    "🎁 پاداش در انتظاری نیست.",
                    reply_markup=admin_reply_menu()
                )
                raise StopPropagation

            rows = []

            for r in rewards:
                rows.append(
                    [
                        InlineKeyboardButton(
                            f"🎁 {r['user_id']} | {r.get('volume_gb', 10)}GB",
                            callback_data=f"admin_reward_{r['id']}"
                        )
                    ]
                )

            await message.reply_text(
                "🎁 پاداش‌های دعوت در انتظار:",
                reply_markup=InlineKeyboardMarkup(rows)
            )

            raise StopPropagation

        if text == "📢 پیام همگانی":

            admin_states[user_id] = {
                "step": "broadcast"
            }

            await message.reply_text(
                "📢 پیام همگانی را ارسال کنید.\n\nمی‌توانید متن، عکس همراه کپشن، ویدیو یا فایل بفرستید:"
            )

            raise StopPropagation

        if text == "⚙️ تنظیمات دکمه‌ها":

            await message.reply_text(
                "⚙️ تنظیمات دکمه‌های کاربر",
                reply_markup=buttons_keyboard(config)
            )

            raise StopPropagation

        if text == "💰 تنظیمات مالی":
            admin_states.pop(user_id, None)
            await message.reply_text(
                financial_settings_text(),
                reply_markup=financial_settings_keyboard()
            )
            raise StopPropagation

        if text == "🎥 مدیریت استریمرها":
            admin_states.pop(user_id, None)
            await message.reply_text(
                "🎥 مدیریت استریمرها",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("ورود به مدیریت استریمرها", callback_data="admin_affiliates")
                ]])
            )
            raise StopPropagation

        if text == "🤝 مدیریت همکاران":
            admin_states[user_id] = {"step": "partner_manage"}
            partners = get_partners()
            partner_lines = "\n".join(
                f"• {item['user_id']}" for item in partners
            ) or "هنوز همکاری ثبت نشده است."
            await message.reply_text(
                "🤝 مدیریت همکاران\n\n"
                f"همکاران فعال:\n{partner_lines}\n\n"
                "برای افزودن همکار، شناسه عددی تلگرام را ارسال کنید.\n"
                "همکاران حتی اگر از لینک استریمر معرفی شده باشند، تخفیف و مزایای همکار را می‌گیرند؛ پورسانت استریمر جداگانه ثبت می‌شود.\n"
                "برای حذف، عبارت «حذف» و سپس شناسه را بفرستید.\n\n"
                "مثال افزودن: 123456789\n"
                "مثال حذف: حذف 123456789"
            )
            raise StopPropagation

        if text == "💰 قیمت هر گیگ":
            current = int(get_setting("price_per_gb", "7000") or 7000)
            admin_states[user_id] = {"step": "price_per_gb"}
            await message.reply_text(f"💰 قیمت فعلی هر گیگ: {format_price(current)} تومان\n\nقیمت جدید هر گیگ را به تومان وارد کنید:")
            raise StopPropagation

        if text == "💳 تنظیمات پرداخت":

            admin_states[user_id] = {
                "step": "payment_card"
            }

            await message.reply_text(
                "💳 شماره کارت جدید را وارد کنید:"
            )

            raise StopPropagation

        if text == "📚 مدیریت آموزش":

            tutorials = get_tutorials(False)

            await message.reply_text(
                "📚 مدیریت آموزش‌ها\n\n"
                "روی هر مورد بزنید تا متن، فایل یا ویدیو را تنظیم کنید.",
                reply_markup=admin_tutorials_keyboard(tutorials)
            )

            raise StopPropagation

        if text == "💾 پشتیبان‌گیری":

            await message.reply_text(
                "در حال ساخت بکاپ..."
            )

            zip_path = None
            try:
                zip_path = create_backup(config)

                await client.send_document(
                    user_id,
                    zip_path,
                    caption=(
                        "💾 بکاپ کامل Hermes VPN\n\n"
                        "حتماً در Saved Messages ذخیره کنید."
                    )
                )

                await message.reply_text(
                    "✅ بکاپ ارسال شد.",
                    reply_markup=admin_reply_menu()
                )

            except Exception as e:

                await message.reply_text(
                    f"❌ خطا در ساخت بکاپ:\n{e}",
                    reply_markup=admin_reply_menu()
                )

            finally:
                # The archive has already been delivered to the admin; keep
                # Inforflow storage free of redundant local ZIP copies.
                if zip_path and os.path.isfile(zip_path):
                    try:
                        os.remove(zip_path)
                    except OSError as cleanup_error:
                        print(f"Manual backup cleanup error: {cleanup_error}")

            raise StopPropagation

        if text == "♻️ بازگردانی بکاپ":

            admin_states[user_id] = {
                "step": "restore_backup"
            }

            await message.reply_text(
                "♻️ فایل zip بکاپ را همینجا ارسال کنید."
            )

            raise StopPropagation

        state = admin_states.get(user_id)

        if state and state.get("step") == "add_admin_id":
            if not _is_primary_admin(user_id, config):
                admin_states.pop(user_id, None)
                await message.reply_text("❌ فقط مدیر اصلی می‌تواند ادمین اضافه کند.")
                raise StopPropagation
            try:
                target_id = int(text.strip())
                if target_id <= 0:
                    raise ValueError
                ids = _configured_admin_ids(config)
                if target_id in ids:
                    await message.reply_text("این شناسه از قبل ادمین است.")
                    raise StopPropagation
                ids.append(target_id)
                config["admin_ids"] = ids
                save_config(config)
                admin_states.pop(user_id, None)
                await message.reply_text(
                    f"✅ ادمین {target_id} اضافه شد.\n"
                    "برای دریافت پیام‌های ربات، از او بخواهید یک‌بار ربات را Start کند.",
                    reply_markup=admin_reply_menu()
                )
                try:
                    await client.send_message(
                        target_id,
                        "👮 شما به‌عنوان ادمین پرداخت‌های Hermes VPN اضافه شدید. دسترسی شما فقط برای بررسی و تأیید/رد پرداخت‌هاست. برای ورود، /admin را بزنید."
                    )
                except Exception as notify_error:
                    print(f"New admin start notification failed for {target_id}: {notify_error}")
            except ValueError:
                await message.reply_text("شناسه تلگرام باید یک عدد معتبر باشد. دوباره شناسه را ارسال کنید.")
            raise StopPropagation

        if state and state.get("step") == "partner_manage":
            try:
                parts = text.split()
                if len(parts) == 1:
                    target_id = int(parts[0])
                    add_partner(target_id, created_by=user_id)
                    partner_percent = get_partner_discount_percent(target_id)
                    partner_message = (
                        f"✅ کاربر {target_id} به همکاران اضافه شد. تخفیف فعلی: {partner_percent}٪."
                        if partner_percent > 0
                        else f"✅ کاربر {target_id} به همکاران اضافه شد؛ تخفیف همکار در حال حاضر غیرفعال است."
                    )
                    await message.reply_text(
                        partner_message,
                        reply_markup=admin_reply_menu()
                    )
                elif len(parts) == 2 and parts[0] in ("حذف", "remove", "delete"):
                    target_id = int(parts[1])
                    removed = remove_partner(target_id)
                    await message.reply_text(
                        "✅ همکار حذف شد." if removed else "این شناسه در فهرست همکاران نبود.",
                        reply_markup=admin_reply_menu()
                    )
                else:
                    raise ValueError()
            except ValueError:
                await message.reply_text(
                    "شناسه باید عددی باشد. برای حذف بنویسید: حذف 123456789"
                )
            else:
                admin_states.pop(user_id, None)
            raise StopPropagation

        if state and state.get("step") == "invoice_partial_amount":
            try:
                amount = int(text.replace(",", "").replace("٬", ""))
                if amount <= 0:
                    raise ValueError("مبلغ باید بیشتر از صفر باشد.")
                result = record_invoice_partial_payment(
                    state["invoice_id"], amount, created_by=user_id,
                    expected_receipt_file_id=state.get("receipt_file_id", "")
                )
                if not result:
                    raise ValueError("فاکتور دیگر در انتظار پرداخت نیست.")
            except ValueError as e:
                await message.reply_text(str(e) or "مبلغ معتبر نیست.")
                raise StopPropagation
            invoice_id = state["invoice_id"]
            admin_states.pop(user_id, None)
            if result["completed"]:
                invoice = get_invoice(invoice_id) or {}
                if invoice.get("invoice_type") == "wallet_topup":
                    topup_amount = int(invoice.get("base_amount") or result["paid_amount"])
                    bonus_percent = get_wallet_bonus_percent(invoice['user_id'])
                    bonus = topup_amount * bonus_percent // 100
                    bonus_line = (
                        f"🎁 هدیه {bonus_percent}٪: {format_price(bonus)} تومان"
                        if bonus_percent > 0 else "🎁 هدیه شارژ: برای این حساب اعمال نمی‌شود."
                    )
                    customer_message = (
                        f"✅ شارژ کیف پول شما تکمیل شد.\n"
                        f"💵 مبلغ شارژ: {format_price(topup_amount)} تومان\n"
                        f"{bonus_line}\n"
                        f"💰 موجودی جدید: {format_price(get_wallet_balance(result['user_id']))} تومان"
                    )
                    await message.reply_text(f"✅ شارژ کیف پول فاکتور #{invoice_id} تکمیل شد.")
                else:
                    customer_message = f"✅ پرداخت فاکتور #{invoice_id} به‌طور کامل ثبت شد."
                    await message.reply_text(f"✅ پرداخت فاکتور #{invoice_id} کامل شد.")
                try:
                    await client.send_message(result["user_id"], customer_message)
                except Exception:
                    pass
            else:
                await message.reply_text(
                    f"✅ پرداخت جزئی ثبت شد.\nپرداخت‌شده: {format_price(result['paid_amount'])} تومان\n"
                    f"مانده فاکتور: {format_price(result['remaining'])} تومان"
                )
                try:
                    await client.send_message(
                        result["user_id"],
                        f"💳 پرداخت جزئی فاکتور #{invoice_id} ثبت شد.\n"
                        f"مانده قابل پرداخت: {format_price(result['remaining'])} تومان"
                    )
                except Exception:
                    pass
            raise StopPropagation

        if state and state.get("step") == "invoice_title":
            state["title"] = text
            state["step"] = "invoice_amount"
            await message.reply_text("مبلغ پایه فاکتور را به تومان وارد کنید:")
            raise StopPropagation

        if state and state.get("step") == "invoice_amount":
            try:
                amount = int(text.replace(",", "").replace("٬", ""))
                if amount < 0:
                    raise ValueError
            except ValueError:
                await message.reply_text("مبلغ باید عدد صحیح و صفر یا بیشتر باشد.")
                raise StopPropagation
            state["amount"] = amount
            state["step"] = "invoice_description"
            await message.reply_text("توضیحات فاکتور را وارد کنید؛ برای بدون توضیح یک - بفرستید:")
            raise StopPropagation

        if state and state.get("step") == "invoice_description":
            state["description"] = "" if text == "-" else text
            state["step"] = "invoice_approval_mode"
            await message.reply_text(
                "نوع فاکتور را انتخاب کنید:",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("💳 فاکتور پرداختی (ارسال رسید و تأیید ادمین)", callback_data="admin_invoice_mode_1")],
                    [InlineKeyboardButton("📄 اطلاع‌رسانی حساب (فقط جهت اطلاع، بدون نیاز به اقدام)", callback_data="admin_invoice_mode_0")]
                ])
            )
            raise StopPropagation

        # =====================================================
        # اگر ادمین در هیچ حالت مدیریتی نیست،
        # پیام باید توسط user_handlers پردازش شود.
        #
        # این قسمت عمداً StopPropagation ندارد.
        # بنابراین ادمین می‌تواند مثل کاربر خرید کند.
        # =====================================================

        if not state:
            return

        step = state.get("step")

        # =====================================================
        # متن آموزش
        # =====================================================

        if step == "tut_text":

            tutorial_id = state.get("tutorial_id")

            if not tutorial_id:
                admin_states.pop(user_id, None)

                await message.reply_text(
                    "❌ آموزش پیدا نشد.",
                    reply_markup=admin_reply_menu()
                )

                raise StopPropagation

            update_tutorial_field(
                tutorial_id,
                "body_text",
                text
            )

            admin_states.pop(
                user_id,
                None
            )

            await message.reply_text(
                "✅ متن آموزش ذخیره شد.",
                reply_markup=admin_reply_menu()
            )

            raise StopPropagation

        # =====================================================
        # ساخت سرویس - نام
        # =====================================================

        # Both the current flow and any older saved "service_name" state
        # now accept the package size directly. The visible name is generated
        # automatically (for example, 20GB); admins no longer enter a redundant name.
        if step in ("service_name", "service_volume"):

            raw_volume = (
                text.replace(",", "").replace("٬", "").replace("،", "")
                .replace("GB", "").replace("gb", "").strip()
            )
            digit_map = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
            raw_volume = raw_volume.translate(digit_map)

            try:
                volume = int(raw_volume)
                if volume < 10 or volume > 10000:
                    raise ValueError
            except ValueError:
                await message.reply_text(
                    "❌ حجم باید یک عدد صحیح بین ۱۰ تا ۱۰۰۰۰ گیگابایت باشد. مثال: 20"
                )
                raise StopPropagation

            name = service_name_from_volume(volume)
            try:
                unit_price = int(str(get_setting("price_per_gb", "7000") or "7000").replace(",", "").replace("٬", ""))
            except (TypeError, ValueError):
                unit_price = 0

            if unit_price <= 0:
                await message.reply_text(
                    "⛔ قیمت هر گیگابایت معتبر نیست؛ ابتدا آن را در تنظیمات قیمت مشخص کنید."
                )
                admin_states.pop(user_id, None)
                raise StopPropagation

            price = volume * unit_price
            service_id = add_service(name, volume, price)
            admin_states.pop(user_id, None)

            await message.reply_text(
                "✅ بسته با موفقیت اضافه شد.\n\n"
                f"🆔 شناسه: {service_id}\n"
                f"📦 نام بسته: {name}\n"
                f"💾 حجم: {volume} گیگابایت\n"
                f"💰 قیمت هر گیگابایت: {format_price(unit_price)} تومان\n"
                f"💵 قیمت کل بسته: {format_price(price)} تومان",
                reply_markup=admin_reply_menu()
            )
            raise StopPropagation

        # =====================================================
        # ثبت کانفیگ
        # =====================================================

        if step == "config":
            admin_states.pop(user_id, None)
            await message.reply_text("این مسیر قدیمی غیرفعال است؛ سفارش‌های جدید فقط به‌صورت خودکار از طریق سرویس تکمیل می‌شوند.")
            raise StopPropagation

        # =====================================================
        # ساخت کد تخفیف
        # =====================================================

        if step == "coupon":

            parts = text.split()

            if len(parts) < 2:

                await message.reply_text(
                    "❌ فرمت صحیح:\n\n"
                    "CODE PERCENT MAX_USES\n\n"
                    "مثال:\n"
                    "HERMES20 20 100"
                )

                raise StopPropagation

            code = parts[0].upper()

            try:

                percent = int(parts[1])

                max_uses = (
                    int(parts[2])
                    if len(parts) >= 3
                    else 0
                )

                if percent < 1 or percent > 100:
                    raise ValueError

                if max_uses < 0:
                    raise ValueError

            except ValueError:

                await message.reply_text(
                    "❌ اطلاعات کد تخفیف نامعتبر است."
                )

                raise StopPropagation

            result = create_coupon(
                code,
                percent,
                max_uses
            )

            admin_states.pop(
                user_id,
                None
            )

            if result:

                max_text = (
                    str(max_uses)
                    if max_uses > 0
                    else "نامحدود"
                )

                await message.reply_text(
                    "✅ کد تخفیف ساخته شد.\n\n"
                    f"🎟️ کد: {code}\n"
                    f"📉 تخفیف: {percent}%\n"
                    f"🔢 تعداد استفاده: {max_text}",
                    reply_markup=admin_reply_menu()
                )

            else:

                await message.reply_text(
                    "❌ این کد تخفیف قبلاً وجود دارد.",
                    reply_markup=admin_reply_menu()
                )

            raise StopPropagation

        # =====================================================
        # پیام به کاربر
        # =====================================================

        if step == "message_user":

            target_id = state.get("target_id")

            admin_states.pop(user_id, None)

            try:
                await client.send_message(
                    target_id,
                    f"📩 پیام از مدیریت:\n\n{text}"
                )
                await message.reply_text(
                    f"✅ پیام برای <code>{target_id}</code> ارسال شد.",
                    reply_markup=admin_reply_menu(),
                    parse_mode=enums.ParseMode.HTML
                )
            except Exception as e:
                await message.reply_text(
                    f"❌ ارسال ناموفق:\n{e}",
                    reply_markup=admin_reply_menu()
                )

            raise StopPropagation

        # =====================================================
        # افزودن اشتراک دستی - نام سرویس
        # =====================================================

        if step == "edit_sub_config":

            sub_id = state.get("sub_id")
            update_subscription_fields(sub_id, config_text=text)
            admin_states.pop(user_id, None)
            sub = get_subscription(sub_id)
            await message.reply_text(
                f"✅ کانفیگ اشتراک #{sub_id} به‌روز شد.",
                reply_markup=admin_reply_menu()
            )
            raise StopPropagation

        if step == "edit_sub_username":

            from bot.helpers import normalize_username, valid_username
            username = normalize_username(text)
            if not valid_username(username):
                await message.reply_text("❌ نام کاربری نامعتبر است. دوباره بفرستید:")
                raise StopPropagation

            sub_id = state.get("sub_id")
            update_subscription_fields(sub_id, username=username)
            admin_states.pop(user_id, None)
            await message.reply_text(
                f"✅ نام کاربری اشتراک #{sub_id} به <code>{username}</code> تغییر کرد.",
                reply_markup=admin_reply_menu(),
                parse_mode=enums.ParseMode.HTML
            )
            raise StopPropagation

        if step == "edit_sub_service":

            sub_id = state.get("sub_id")
            update_subscription_fields(sub_id, service_name=text)
            admin_states.pop(user_id, None)
            await message.reply_text(
                f"✅ نام سرویس اشتراک #{sub_id} به {text} تغییر کرد.",
                reply_markup=admin_reply_menu()
            )
            raise StopPropagation

        if step in ("manual_sub_service", "manual_sub_username", "manual_sub_config"):
            admin_states.pop(user_id, None)
            await message.reply_text("ثبت اشتراک دستی غیرفعال است؛ مدیریت اکانت‌ها فقط از طریق سرویس انجام می‌شود.")
            raise StopPropagation

        # =====================================================
        # کارت پرداخت
        # =====================================================

        if step == "price_per_gb":
            try:
                price = int(text.replace(",", "").replace("٬", "").strip())
                if price <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text("❌ قیمت باید عدد صحیح و بیشتر از صفر باشد. دوباره وارد کنید:")
                raise StopPropagation
            set_setting("price_per_gb", price)
            admin_states.pop(user_id, None)
            await message.reply_text(f"✅ قیمت هر گیگ روی {format_price(price)} تومان تنظیم شد.", reply_markup=admin_reply_menu())
            raise StopPropagation

        if step == "financial_percent":
            try:
                percent = int(text.replace(",", "").replace("٬", "").replace("%", "").replace("٪", "").strip())
                if percent < 0 or percent > 100:
                    raise ValueError
            except ValueError:
                await message.reply_text("❌ درصد باید عددی بین ۰ تا ۱۰۰ باشد. دوباره وارد کنید:")
                raise StopPropagation
            setting_key = state.get("setting_key")
            setting_label = state.get("setting_label") or "تنظیم مالی"
            if setting_key not in ("wallet_bonus_percent", "partner_discount_percent"):
                admin_states.pop(user_id, None)
                await message.reply_text("❌ تنظیم مالی معتبر نیست.")
                raise StopPropagation
            set_setting(setting_key, percent)
            admin_states.pop(user_id, None)
            await message.reply_text(
                f"✅ {setting_label} روی {percent}٪ ذخیره شد.\n\n{financial_settings_text()}",
                reply_markup=financial_settings_keyboard()
            )
            raise StopPropagation

        if step == "payment_card":

            config["payment_card"] = text

            admin_states[user_id] = {
                "step": "payment_name"
            }

            await message.reply_text(
                "👤 نام صاحب کارت را وارد کنید:"
            )

            raise StopPropagation

        # =====================================================
        # نام صاحب کارت
        # =====================================================

        if step == "payment_name":

            config["payment_name"] = text

            # Payment details are private operational settings, not public
            # config.json values. Persist them in the backed-up SQLite DB.
            set_setting("payment_card", config.get("payment_card", ""))
            set_setting("payment_name", config["payment_name"])
            save_config(config)

            admin_states.pop(
                user_id,
                None
            )

            await message.reply_text(
                "✅ اطلاعات پرداخت ذخیره شد.",
                reply_markup=admin_reply_menu()
            )

            raise StopPropagation

        # =====================================================
        # پیام همگانی
        # =====================================================

        if step == "broadcast":
            return  # handled by admin_broadcast_message

        if step == "svc_edit_name":

            name = text.strip()

            if len(name) < 2:

                await message.reply_text(
                    "❌ نام خیلی کوتاه است."
                )

                raise StopPropagation

            update_service(
                state["service_id"],
                name=name
            )

            admin_states.pop(user_id, None)

            await message.reply_text(
                f"✅ نام سرویس به «{name}» تغییر کرد.",
                reply_markup=admin_reply_menu()
            )

            raise StopPropagation

        if step == "svc_edit_vol":

            raw_volume = text.replace(",", "").replace("٬", "").strip()
            digit_map = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
            try:
                volume = int(raw_volume.translate(digit_map))
                if volume < 10 or volume > 10000:
                    raise ValueError
            except ValueError:
                await message.reply_text(
                    "❌ حجم باید یک عدد صحیح بین ۱۰ تا ۱۰۰۰۰ گیگابایت باشد."
                )
                raise StopPropagation

            service = get_service(state.get("service_id"))
            if not service:
                admin_states.pop(user_id, None)
                await message.reply_text("❌ سرویس موردنظر پیدا نشد؛ دوباره از فهرست انتخاب کنید.")
                raise StopPropagation

            new_name = service_name_after_volume_change(
                service.get("name"),
                service.get("volume_gb"),
                volume
            )
            update_service(
                state["service_id"],
                name=new_name,
                volume_gb=volume
            )
            updated_service = get_service(state["service_id"])

            admin_states.pop(user_id, None)

            await message.reply_text(
                "✅ مشخصات بسته به‌روزرسانی شد.\n\n"
                f"📦 نام بسته: {updated_service['name']}\n"
                f"💾 حجم جدید: {updated_service['volume_gb']}GB\n"
                f"💰 قیمت جدید: {format_price(updated_service['price'])} تومان",
                reply_markup=admin_reply_menu()
            )

            raise StopPropagation

        if step == "svc_edit_price":

            try:
                price = int(
                    text.strip()
                    .replace(",", "")
                    .replace("،", "")
                )
            except ValueError:

                await message.reply_text(
                    "❌ یک عدد معتبر بفرست."
                )

                raise StopPropagation

            if price < 0:

                await message.reply_text(
                    "❌ قیمت نامعتبر است."
                )

                raise StopPropagation

            update_service(
                state["service_id"],
                price=price
            )

            admin_states.pop(user_id, None)

            await message.reply_text(
                f"✅ قیمت به {format_price(price)} تومان تغییر کرد.",
                reply_markup=admin_reply_menu()
            )

            raise StopPropagation

        # اگر حالت مدیریتی ناشناخته بود
        admin_states.pop(
            user_id,
            None
        )

        raise StopPropagation

    # =========================================================
    # پنل اصلی
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_home$")
    )
    async def admin_home(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            await query.answer(
                "❌ دسترسی ندارید.",
                show_alert=True
            )
            return

        admin_states.pop(
            query.from_user.id,
            None
        )
        # The AliHapp panel has its own persistent text workflow namespace.
        # Returning to the main admin panel must cancel that state too.
        _ali_admin_states.pop(query.from_user.id, None)

        admin_states.pop(query.from_user.id, None)
        _ali_admin_states.pop(query.from_user.id, None)
        if _is_primary_admin(query.from_user.id, config):
            await query.message.edit_text("⚙️ پنل مدیریت — از دکمه‌های پایین استفاده کنید.")
            await query.message.reply_text("منوی مدیریت فعال است.", reply_markup=admin_reply_menu())
            await query.message.reply_text(
                "از دکمه‌های پایین صفحه برای ورود به بخش‌های مدیریت استفاده کنید.",
                reply_markup=admin_reply_menu()
            )
        else:
            await query.message.edit_text(
                "🧾 پنل بررسی پرداخت‌ها\n\nدسترسی شما فقط شامل رسید سفارش‌ها و پرداخت فاکتورهاست."
            )
            await query.message.reply_text(
                "پرداخت‌های در انتظار بررسی:",
                reply_markup=payment_admin_reply_menu()
            )
            await query.message.reply_text(
                "برای مشاهده رسیدها از دکمه پایین صفحه استفاده کنید.",
                reply_markup=payment_admin_reply_menu()
            )
        await query.answer()

    @app.on_callback_query(filters.regex("^admin_auto_approval$"))
    async def admin_auto_approval_page(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        admin_states.pop(query.from_user.id, None)
        await query.message.edit_text(
            auto_approval_text(),
            reply_markup=auto_approval_keyboard()
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_auto_approval_(manual|0|30|60|120)$"))
    async def admin_auto_approval_set(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        value = query.data.rsplit("_", 1)[1]
        if value != "manual" and not AliHappClient().configured:
            await query.answer(
                "ابتدا کلید ALIHAPP_API_KEY را در تنظیمات هاست وارد کنید.",
                show_alert=True
            )
            return
        set_setting("receipt_auto_approve_minutes", value)
        await query.message.edit_text(
            "✅ تنظیم تأیید رسید ذخیره شد.\n\n" + auto_approval_text(),
            reply_markup=auto_approval_keyboard()
        )
        await query.answer("تنظیم ذخیره شد.")

    @app.on_callback_query(filters.regex("^admin_admins$"))
    async def admin_admins_page(client, query):
        if not _is_primary_admin(query.from_user.id, config):
            await query.answer("فقط مدیر اصلی می‌تواند ادمین‌ها را مدیریت کند.", show_alert=True)
            return
        admin_states.pop(query.from_user.id, None)
        await query.message.edit_text(
            admin_management_text(config),
            reply_markup=admin_management_keyboard(config),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer()

    @app.on_callback_query(filters.regex("^admin_add_admin$"))
    async def admin_add_admin_start(client, query):
        if not _is_primary_admin(query.from_user.id, config):
            await query.answer("فقط مدیر اصلی می‌تواند ادمین اضافه کند.", show_alert=True)
            return
        admin_states[query.from_user.id] = {"step": "add_admin_id"}
        await query.message.reply_text("شناسه عددی تلگرام ادمین جدید را ارسال کنید:")
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_remove_admin_\d+$"))
    async def admin_remove_admin_prompt(client, query):
        if not _is_primary_admin(query.from_user.id, config):
            await query.answer("فقط مدیر اصلی می‌تواند ادمین‌ها را مدیریت کند.", show_alert=True)
            return
        target_id = int(query.data.rsplit("_", 1)[1])
        ids = _configured_admin_ids(config)
        if target_id not in ids or (ids and target_id == ids[0]):
            await query.answer("مدیر اصلی یا ادمین موردنظر قابل حذف نیست.", show_alert=True)
            return
        await query.message.edit_text(
            f"ادمین <code>{target_id}</code> از مدیریت ربات حذف شود؟",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ بله، حذف شود", callback_data=f"admin_remove_admin_yes_{target_id}")],
                [InlineKeyboardButton("⬅️ انصراف", callback_data="admin_admins")]
            ]),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_remove_admin_yes_\d+$"))
    async def admin_remove_admin_confirm(client, query):
        if not _is_primary_admin(query.from_user.id, config):
            await query.answer("فقط مدیر اصلی می‌تواند ادمین‌ها را مدیریت کند.", show_alert=True)
            return
        target_id = int(query.data.rsplit("_", 1)[1])
        ids = _configured_admin_ids(config)
        if target_id not in ids or (ids and target_id == ids[0]):
            await query.answer("مدیر اصلی یا ادمین موردنظر قابل حذف نیست.", show_alert=True)
            return
        config["admin_ids"] = [item for item in ids if item != target_id]
        save_config(config)
        await query.message.edit_text(
            f"✅ ادمین <code>{target_id}</code> حذف شد.\n\n" + admin_management_text(config),
            reply_markup=admin_management_keyboard(config),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer("ادمین حذف شد.")

    # =========================================================
    # سفارش‌های در انتظار
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_pending$")
    )
    async def admin_pending(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        review_text, review_markup = pending_payment_review(query.from_user.id, config)
        await query.message.edit_text(
            review_text,
            reply_markup=review_markup
        )
        await query.answer()

    # =========================================================
    # جزئیات سفارش
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^admin_order_\d+$")
    )
    async def admin_order(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        order_id = int(
            query.data.split("_")[-1]
        )

        order = get_order(order_id)

        if not order:

            await query.answer(
                "❌ سفارش پیدا نشد.",
                show_alert=True
            )

            return

        if (not _is_primary_admin(query.from_user.id, config)
                and (order.get("status") != "pending"
                     or not str(order.get("receipt_file_id") or "").strip())):
            await query.answer(
                "این سفارش رسیدِ در انتظار بررسی ندارد.",
                show_alert=True
            )
            return

        order_type = order.get(
            "order_type",
            "buy"
        )

        request_title = (
            "🛒 خرید سرویس جدید"
            if order_type == "buy"
            else "🔄 تمدید سرویس"
        )

        request_type = (
            "خرید جدید"
            if order_type == "buy"
            else "تمدید"
        )

        text = (
            f"{request_title}\n\n"
            f"📌 نوع درخواست: {request_type}\n"
            f"🆔 شماره: #{order['id']}\n"
            f"👤 شناسه کاربر: <a href=\"tg://user?id={int(order['user_id'])}\">{int(order['user_id'])}</a>\n"
            f"📦 سرویس: {html.escape(str(order.get('service_name') or '—'))}\n"
            f"👤 نام کاربری: <code>{html.escape(str(order.get('username') or '—'))}</code>\n"
        )
        coupon_code = str(order.get("coupon") or "").strip()
        if coupon_code:
            text += (
                f"💰 قیمت اصلی: {format_price(order['original_price'])} تومان\n"
                f"🎟️ کد تخفیف: <code>{html.escape(coupon_code)}</code>\n"
                f"📉 میزان تخفیف: {int(order.get('discount_percent') or 0)}٪\n"
                f"💵 مبلغ پس از تخفیف: {format_price(order['final_price'])} تومان\n"
            )
        else:
            text += f"💰 مبلغ قابل پرداخت: {format_price(order['final_price'])} تومان\n"
        text += (
            f"🔵 وضعیت: {_order_status_label(order.get('status'))}\n"
            f"🧾 رسید: {'ثبت شده' if str(order.get('receipt_file_id') or '').strip() else 'هنوز ارسال نشده'}\n"
            f"📅 تاریخ: {format_jalali_datetime(order.get('created_at'))}"
        )

        await query.message.edit_text(
            text,
            reply_markup=order_keyboard(
                order_id,
                has_receipt=bool(str(order.get("receipt_file_id") or "").strip()),
                status=order.get("status", "pending"),
                allow_delete=_is_primary_admin(query.from_user.id, config)
            ),
            parse_mode=enums.ParseMode.HTML
        )

        if order.get("receipt_file_id"):

            try:

                await client.send_photo(
                    query.from_user.id,
                    order["receipt_file_id"],
                    caption=f"🧾 رسید سفارش #{order_id}"
                )

            except Exception as e:

                print(
                    f"Receipt send error: {e}"
                )

        await query.answer()

    # =========================================================
    # تأیید پرداخت
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^admin_approve_\d+$")
    )
    async def admin_approve(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        order_id = int(
            query.data.split("_")[-1]
        )

        order = get_order(order_id)

        if not order:

            await query.answer(
                "❌ سفارش پیدا نشد.",
                show_alert=True
            )

            return

        if order["status"] != "pending":

            await query.answer(
                "⚠️ این سفارش قبلاً بررسی شده.",
                show_alert=True
            )

            return

        if not str(order.get("receipt_file_id") or "").strip():
            await query.answer("مشتری هنوز رسید این سفارش را ارسال نکرده است.", show_alert=True)
            return

        if not AliHappClient().configured:
            await query.answer(
                "⛔ اتصال سرویس برقرار نیست؛ پرداخت را فعلاً تأیید نکنید تا وجه مشتری بدون سرویس نماند.",
                show_alert=True
            )
            return

        if not approve_order(order_id, created_by=query.from_user.id):
            await query.answer("این سفارش قبلاً بررسی شده است.", show_alert=True)
            return

        try:
            await client.send_message(
                order["user_id"],
                "✅ پرداخت شما تأیید شد.\n\n"
                f"🧾 سفارش: #{order_id}\n"
                "⏳ در حال ساخت خودکار اکانت VPN و آماده‌سازی لینک اشتراک هستیم."
            )
        except Exception as e:
            print(f"Approve notification error: {e}")

        # A failed Telegram progress message must not stop provisioning after
        # the card payment has already been approved.
        try:
            await query.message.reply_text(
                f"✅ پرداخت سفارش #{order_id} تأیید شد. در حال ساخت اکانت VPN..."
            )
        except Exception as notify_error:
            print(f"Admin progress notification failed for order #{order_id}: {notify_error}")

        # Provision immediately after payment approval; no second admin click.
        # Catch unexpected preflight/database failures too, because no provider
        # mutation has started if the provisioning helper escapes unexpectedly.
        try:
            await _provision_approved_order(client, query, order_id)
        except Exception as exc:
            print(f"Unexpected provisioning preflight failure for order #{order_id}: {exc}")
            refunded = False
            try:
                if not get_subscription_by_order(order_id):
                    refunded = refund_wallet_order(
                        order_id,
                        "بازگشت اعتبار سفارش کارت‌به‌کارت به‌دلیل خطای پیش‌بررسی"
                    )
            except Exception as refund_error:
                print(f"Preflight refund failed for order #{order_id}: {refund_error}")
            try:
                await client.send_message(
                    order["user_id"],
                    (
                        "❌ فعال‌سازی انجام نشد و مبلغ به کیف پول شما برگشت داده شد.\n"
                        if refunded else
                        "⚠️ وضعیت سفارش نیاز به بررسی پشتیبانی دارد؛ لطفاً سفارش دیگری ثبت نکنید.\n"
                    ) + f"🧾 سفارش: #{order_id}"
                )
            except Exception as notify_error:
                print(f"Preflight failure customer notification failed #{order_id}: {notify_error}")
            try:
                await query.answer(
                    "مبلغ به کیف پول برگشت داده شد." if refunded
                    else "خطای پیش‌بررسی؛ بررسی دستی لازم است.",
                    show_alert=True
                )
            except Exception as notify_error:
                print(f"Preflight failure callback notification failed #{order_id}: {notify_error}")
        return


    # =========================================================
    # رد پرداخت
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^admin_reject_\d+$")
    )
    async def admin_reject(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        order_id = int(
            query.data.split("_")[-1]
        )

        order = get_order(order_id)

        if not order:

            await query.answer(
                "❌ سفارش پیدا نشد.",
                show_alert=True
            )

            return

        if order["status"] != "pending":

            await query.answer(
                "⚠️ این سفارش قبلاً بررسی شده.",
                show_alert=True
            )

            return

        if not str(order.get("receipt_file_id") or "").strip():
            await query.answer("برای رد پرداخت، ابتدا باید رسید سفارش ارسال شده باشد.", show_alert=True)
            return

        if not reject_order(order_id):
            await query.answer(
                "این سفارش در همین فاصله تغییر وضعیت داده است؛ دوباره فهرست سفارش‌ها را بررسی کنید.",
                show_alert=True
            )
            return

        try:

            await client.send_message(
                order["user_id"],
                "❌ رسید پرداخت شما رد شد.\n\n"
                f"🧾 سفارش: #{order_id}\n\n"
                "در صورت نیاز دوباره سفارش ثبت کنید."
            )

        except Exception as e:

            print(
                f"Reject notification error: {e}"
            )

        await query.message.reply_text(
            f"❌ سفارش #{order_id} رد شد."
        )

        await query.answer(
            "سفارش رد شد."
        )

    # =========================================================
    # حذف بی‌سروصدای سفارش (بدون پیام به مشتری)
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^admin_delete_silent_\d+$")
    )
    async def admin_delete_silent(client, query):

        if not admin(query.from_user.id, config):
            await query.answer("❌ دسترسی ندارید.", show_alert=True)
            return

        order_id = int(query.data.rsplit("_", 1)[1])
        order = get_order(order_id)

        if not order:
            await query.answer("❌ سفارش پیدا نشد.", show_alert=True)
            return

        if order.get("status") != "pending":
            await query.answer(
                "⚠️ فقط سفارش‌های در انتظار را می‌توان از این بخش حذف کرد.",
                show_alert=True
            )
            return

        # Intentionally do not send any message to the customer.
        if not delete_pending_order(order_id):
            await query.answer("⚠️ سفارش هم‌زمان تغییر کرده؛ فهرست را تازه‌سازی کنید.", show_alert=True)
            return

        await query.message.edit_text(
            f"🗑 سفارش #{order_id} بدون ارسال پیام به مشتری حذف شد.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⬅️ بازگشت به سفارش‌های در انتظار", callback_data="admin_pending")]
            ])
        )
        await query.answer("سفارش بدون اطلاع مشتری حذف شد.")

    # =========================================================
    # Automatic AliHapp provisioning after payment approval
    # Internal function only; no separate admin button.
    # =========================================================

    @serialize_user_order_action(lambda client, query, order_id: (get_order(order_id) or {}).get("user_id"))
    async def _provision_approved_order(client, query, order_id):

        order = get_order(order_id)

        if not order:

            await query.answer(
                "❌ سفارش پیدا نشد.",
                show_alert=True
            )

            return

        if (order.get("status") != "approved"
                or not str(order.get("receipt_file_id") or "").strip()):
            await query.answer(
                "⛔ ابتدا باید رسید سفارش ثبت و پرداخت آن تأیید شود.",
                show_alert=True
            )
            return

        if get_subscription_by_order(order_id):
            await query.answer(
                "برای این سفارش قبلاً اشتراک ثبت شده است.",
                show_alert=True
            )
            return

        # When AliHapp is configured, provision the VPN user directly.
        # All provisioning must go through AliHapp; no legacy manual fallback.
        alihapp = AliHappClient()
        if alihapp.configured:
            api_mutation_started = False
            try:
                service = get_service(order.get("service_id")) if order.get("service_id") else None
                volume_gb = int(order.get("volume_gb") or (service or {}).get("volume_gb") or 0)
                username = str(order.get("username") or "").strip()
                if volume_gb <= 0 or not username:
                    raise ValueError("حجم سرویس یا نام کاربری سفارش معتبر نیست.")

                api_mutation_started = True
                if str(order.get("order_type") or "buy").lower() == "renew":
                    api_user, subscription_url = await alihapp.renew_user(
                        username=username,
                        add_volume_gb=volume_gb,
                    )
                    group_name = "تمدید اشتراک موجود"
                else:
                    api_user = await alihapp.create_user(
                        username=username,
                        volume_gb=volume_gb,
                        note=f"Hermes order #{order_id}",
                    )
                    group_name = "اکانت جدید"
                    subscription_url = extract_subscription_url(api_user)
                if not subscription_url:
                    raise AliHappError(
                        "اکانت ساخته شد، اما لینک اشتراک در پاسخ پنل دریافت نشد. "
                        "برای جلوگیری از ساخت تکراری، این سفارش را دوباره ثبت نکنید؛ اطلاعات کاربر را در پنل بررسی کنید."
                    )

                subscription_id = save_subscription(
                    user_id=order["user_id"],
                    order_id=order["id"],
                    service_name=order["service_name"],
                    username=username,
                    subscription_url=subscription_url,
                    config_text=None,
                )
                cashback_amount = 0
                try:
                    cashback_amount = credit_order_cashback(order_id, created_by=query.from_user.id)
                except Exception as cashback_error:
                    print(f"Card purchase cashback failed for order #{order_id}: {cashback_error}")
                await record_successful_purchase(client, order["user_id"], order_id)
                try:
                    record_affiliate_commission(order["user_id"], order_id)
                except Exception as affiliate_error:
                    print(f"Affiliate commission recording failed for card order #{order_id}: {affiliate_error}")
                cashback_notice = (
                    f"🎁 پاداش خرید به کیف پول شما اضافه شد: {format_price(cashback_amount)} تومان\n"
                    f"💰 موجودی کیف پول: {format_price(get_wallet_balance(order['user_id']))} تومان\n"
                    if cashback_amount else ""
                )
                try:
                    await client.send_message(
                        order["user_id"],
                        "🎉 سرویس شما با موفقیت فعال شد!\n\n"
                        f"🧾 سفارش: #{order_id}\n"
                        f"📦 سرویس: {html.escape(str(order['service_name']))}\n"
                        f"💾 حجم: {volume_gb}GB\n"
                        f"👤 نام کاربری: <code>{html.escape(username)}</code>\n\n"
                        f"{cashback_notice}"
                        f"🔗 لینک اشتراک:\n{html.escape(str(subscription_url))}",
                        parse_mode=enums.ParseMode.HTML,
                        reply_markup=InlineKeyboardMarkup([
                            [InlineKeyboardButton("🔗 باز کردن لینک اشتراک", url=subscription_url)],
                            [InlineKeyboardButton("📱 دریافت QR Code", callback_data=f"sub_qr_{subscription_id}")],
                        ]),
                    )
                except Exception as send_error:
                    print(f"AliHapp customer notification error for order #{order_id}: {send_error}")

                try:
                    await query.message.reply_text(
                        f"✅ سرویس سفارش #{order_id} در پنل VPN ساخته و ثبت شد.\n"
                        f"🌍 گروه: {html.escape(group_name)}\n"
                        f"💾 حجم: {volume_gb}GB" + (f"\n🎁 پاداش کیف پول مشتری: {format_price(cashback_amount)} تومان" if cashback_amount else ""),
                        parse_mode=enums.ParseMode.HTML,
                    )
                except Exception as notify_error:
                    print(f"Admin provisioning success notification failed for order #{order_id}: {notify_error}")
                try:
                    await query.answer("سرویس با موفقیت ساخته شد.")
                except Exception as notify_error:
                    print(f"Admin provisioning callback acknowledgement failed for order #{order_id}: {notify_error}")
                return
            except Exception as exc:
                print(f"AliHapp provisioning error for order #{order_id}: {exc}")
                # Before sending a mutation to the provider, failure is certain.
                # After sending it, refund only an explicit 4xx rejection and
                # only after confirming that no local subscription was saved.
                safe_to_refund = (
                    not api_mutation_started or _is_definite_api_rejection(exc)
                )
                has_local_subscription = False
                if safe_to_refund and api_mutation_started:
                    # If verification fails, default to present and do not risk refunding
                    # while the provider may already have created the service.
                    has_local_subscription = True
                    try:
                        has_local_subscription = bool(get_subscription_by_order(order_id))
                    except Exception as check_error:
                        print(f"Card refund safety check failed #{order_id}: {check_error}")

                refunded = False
                if safe_to_refund and not has_local_subscription:
                    try:
                        refunded = refund_wallet_order(
                            order_id,
                            "اعتبار سفارش کارت‌به‌کارت ناموفق به کیف پول منتقل شد"
                        )
                    except Exception as refund_error:
                        print(f"Card order refund database error #{order_id}: {refund_error}")

                try:
                    if refunded:
                        await client.send_message(
                            order["user_id"],
                            "❌ فعال‌سازی سفارش انجام نشد. مبلغ پرداختی به کیف پول شما اضافه شد.\n"
                            f"🧾 سفارش: #{order_id}\n"
                            f"💰 موجودی فعلی کیف پول: {format_price(get_wallet_balance(order['user_id']))} تومان"
                        )
                    else:
                        await client.send_message(
                            order["user_id"],
                            "⚠️ نتیجه فعال‌سازی سفارش هنوز قطعی نیست. برای جلوگیری از ساخت یا پرداخت تکراری، "
                            "لطفاً سفارش دیگری ثبت نکنید؛ پشتیبانی وضعیت پرداخت و سرویس را بررسی می‌کند.\n"
                            f"🧾 سفارش: #{order_id}"
                        )
                except Exception as notify_error:
                    print(f"Card order customer notification failed #{order_id}: {notify_error}")

                try:
                    if refunded:
                        await query.message.reply_text(
                            f"❌ فعال‌سازی سفارش #{order_id} انجام نشد؛ مبلغ به کیف پول مشتری برگشت داده شد.\n"
                            f"جزئیات داخلی: <code>{html.escape(str(exc)[:900])}</code>",
                            parse_mode=enums.ParseMode.HTML,
                        )
                    else:
                        await query.message.reply_text(
                            f"⚠️ نتیجه فعال‌سازی سفارش #{order_id} هنوز قطعی نیست. "
                            "تا بررسی نهایی، سفارش را دوباره اجرا نکنید.\n"
                            f"جزئیات داخلی: <code>{html.escape(str(exc)[:900])}</code>",
                            parse_mode=enums.ParseMode.HTML,
                        )
                except Exception as notify_error:
                    print(f"Card order admin notification failed #{order_id}: {notify_error}")
                try:
                    await query.answer(
                        "مبلغ به کیف پول برگشت داده شد." if refunded
                        else "وضعیت سفارش نیاز به بررسی دارد.",
                        show_alert=True
                    )
                except Exception as notify_error:
                    print(f"Card order callback notification failed #{order_id}: {notify_error}")
                return

        await query.answer(
            "⛔ اتصال سرویس تنظیم نشده است؛ ثبت دستی کانفیگ برای سفارش‌های جدید غیرفعال است.",
            show_alert=True
        )

    # =========================================================
    # مدیریت سرویس‌ها
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_services$")
    )
    async def admin_services(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        services = get_services(False)

        await query.message.edit_text(
            "📦 مدیریت سرویس‌ها",
            reply_markup=service_admin_keyboard(
                services
            )
        )

        await query.answer()

    # =========================================================
    # فعال/غیرفعال کردن سرویس
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^admin_service_\d+$")
    )
    async def admin_service_detail(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        service_id = int(
            query.data.split("_")[-1]
        )

        service = get_service(service_id)

        if not service:

            await query.answer(
                "❌ سرویس پیدا نشد.",
                show_alert=True
            )
            return

        status = (
            "🟢 فعال"
            if service["active"]
            else "🔴 غیرفعال"
        )

        await query.message.edit_text(
            f"📦 {service['name']}\n\n"
            f"💾 حجم: {service['volume_gb']}GB\n"
            f"💰 قیمت: {format_price(service['price'])} تومان\n"
            f"وضعیت: {status}\n\n"
            "چه کاری می‌خواهید انجام دهید؟",
            reply_markup=service_detail_keyboard(
                service_id
            )
        )

        await query.answer()

    # =========================================================
    # فعال/غیرفعال سرویس
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^svc_toggle_\d+$")
    )
    async def admin_service_toggle(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        service_id = int(
            query.data.split("_")[-1]
        )

        new_state = toggle_service(service_id)
        service = get_service(service_id)

        status = (
            "🟢 فعال"
            if service["active"]
            else "🔴 غیرفعال"
        )

        await query.message.edit_text(
            f"📦 {service['name']}\n\n"
            f"💾 حجم: {service['volume_gb']}GB\n"
            f"💰 قیمت: {format_price(service['price'])} تومان\n"
            f"وضعیت: {status}",
            reply_markup=service_detail_keyboard(
                service_id
            )
        )

        await query.answer(
            "🟢 سرویس فعال شد."
            if new_state
            else "🔴 سرویس غیرفعال شد."
        )

    # =========================================================
    # ویرایش نام
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^svc_edit_name_\d+$")
    )
    async def svc_edit_name(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        service_id = int(
            query.data.split("_")[-1]
        )

        admin_states[query.from_user.id] = {
            "step": "svc_edit_name",
            "service_id": service_id
        }

        await query.message.reply_text(
            "✏️ نام جدید سرویس را بفرست:"
        )

        await query.answer()

    # =========================================================
    # ویرایش حجم
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^svc_edit_vol_\d+$")
    )
    async def svc_edit_vol(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        service_id = int(
            query.data.split("_")[-1]
        )

        admin_states[query.from_user.id] = {
            "step": "svc_edit_vol",
            "service_id": service_id
        }

        await query.message.reply_text(
            "💾 حجم جدید را به GB (عدد) بفرست:"
        )

        await query.answer()

    # =========================================================
    # ویرایش قیمت
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^svc_edit_price_\d+$")
    )
    async def svc_edit_price(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        service_id = int(
            query.data.split("_")[-1]
        )

        admin_states[query.from_user.id] = {
            "step": "svc_edit_price",
            "service_id": service_id
        }

        await query.message.reply_text(
            "💰 قیمت جدید را به تومان (عدد) بفرست:"
        )

        await query.answer()

    # =========================================================
    # حذف سرویس
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^svc_del_\d+$")
    )
    async def svc_del(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        service_id = int(
            query.data.split("_")[-1]
        )

        delete_service(service_id)

        services = get_services(False)

        await query.message.edit_text(
            "📦 مدیریت سرویس‌ها\n\n"
            "✅ سرویس حذف شد.",
            reply_markup=service_admin_keyboard(
                services
            )
        )

        await query.answer("حذف شد.")



    # =========================================================
    # افزودن سرویس
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_add_service$")
    )
    async def admin_add_service(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        admin_states[query.from_user.id] = {
            "step": "service_volume"
        }

        await query.message.reply_text(
            "➕ افزودن بسته جدید\n\n"
            "حجم بسته را به گیگابایت وارد کنید.\n"
            "نام بسته به‌صورت خودکار ساخته می‌شود؛ مثلاً با واردکردن 20، نام آن 20GB خواهد بود."
        )

        await query.answer()

    # =========================================================
    # کاربران
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_users$")
    )
    async def admin_users(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        count = get_users_count()
        page_size = 20
        users = get_users_page(0, page_size)

        lines = [
            "👥 کاربران\n",
            f"تعداد کل: {count}\n",
            "برای مشاهده جزئیات، نام کاربر را انتخاب کنید."
        ]

        rows = []
        for index in range(0, len(users), 2):
            row = []
            for u in users[index:index + 2]:
                name = u.get("first_name") or u.get("username") or "بدون نام"
                row.append(InlineKeyboardButton(
                    f"👤 {name}"[:60],
                    callback_data=f"admin_user_{u['id']}"
                ))
            rows.append(row)

        if count > page_size:
            rows.append(
                [
                    InlineKeyboardButton(
                        "بعدی ➡️",
                        callback_data=f"admin_users_page_{page_size}"
                    )
                ]
            )

        rows.append(
            [
                InlineKeyboardButton(
                    "⬅️ بازگشت",
                    callback_data="admin_home"
                )
            ]
        )

        await query.message.edit_text(
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=enums.ParseMode.HTML
        )

        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_users_page_\d+$")
    )
    async def admin_users_page(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        offset = int(query.data.split("_")[-1])
        page_size = 20
        count = get_users_count()
        users = get_users_page(offset, page_size)

        lines = [
            "👥 کاربران\n",
            f"تعداد کل: {count}\n",
            f"از کاربر {offset + 1} تا {offset + len(users)}"
        ]

        rows = []
        for index in range(0, len(users), 2):
            row = []
            for u in users[index:index + 2]:
                name = u.get("first_name") or u.get("username") or "بدون نام"
                row.append(InlineKeyboardButton(
                    f"👤 {name}"[:60],
                    callback_data=f"admin_user_{u['id']}"
                ))
            rows.append(row)

        nav = []

        if offset > 0:
            nav.append(
                InlineKeyboardButton(
                    "⬅️ قبلی",
                    callback_data=f"admin_users_page_{max(0, offset - page_size)}"
                )
            )

        if offset + page_size < count:
            nav.append(
                InlineKeyboardButton(
                    "بعدی ➡️",
                    callback_data=f"admin_users_page_{offset + page_size}"
                )
            )

        if nav:
            rows.append(nav)

        rows.append(
            [
                InlineKeyboardButton(
                    "⬅️ بازگشت",
                    callback_data="admin_home"
                )
            ]
        )

        await query.message.edit_text(
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=enums.ParseMode.HTML
        )

        await query.answer()



    @app.on_callback_query(filters.regex(r"^admin_invoice_\d+$"))
    async def admin_invoice_start(client, query):
        if not admin(query.from_user.id, config):
            return
        target_id = int(query.data.split("_")[-1])
        services = get_services(True)
        rows = [[InlineKeyboardButton(
            f"{s['name']} | {format_price(s['price'])} تومان",
            callback_data=f"admin_invoice_svc_{target_id}_{s['id']}"
        )] for s in services]
        rows.append([InlineKeyboardButton("✍️ مبلغ دلخواه", callback_data=f"admin_invoice_custom_{target_id}")])
        await query.message.reply_text("سرویس را انتخاب کنید یا فاکتور با مبلغ دلخواه بسازید:", reply_markup=InlineKeyboardMarkup(rows))
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_invoice_svc_\d+_\d+$"))
    async def admin_invoice_service(client, query):
        if not admin(query.from_user.id, config):
            return
        parts = query.data.split("_")
        target_id, service_id = int(parts[3]), int(parts[4])
        service = get_service(service_id)
        if not service or not service.get("active"):
            await query.answer("سرویس در دسترس نیست.", show_alert=True)
            return
        admin_states[query.from_user.id] = {
            "step": "invoice_description", "target_id": target_id,
            "title": service["name"], "amount": int(service["price"]),
            "service_id": service_id
        }
        await query.message.reply_text(f"سرویس {service['name']} انتخاب شد. توضیحات را وارد کنید یا - بفرستید:")
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_invoice_custom_\d+$"))
    async def admin_invoice_custom(client, query):
        if not admin(query.from_user.id, config):
            return
        target_id = int(query.data.split("_")[-1])
        admin_states[query.from_user.id] = {"step": "invoice_title", "target_id": target_id}
        await query.message.reply_text("عنوان فاکتور را وارد کنید:")
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_invoice_mode_[01]$"))
    async def admin_invoice_mode(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        state = admin_states.get(query.from_user.id)
        if not state or state.get("step") != "invoice_approval_mode":
            await query.answer("فرآیند ساخت فاکتور منقضی شده است.", show_alert=True)
            return
        state["approval_required"] = query.data.endswith("_1")
        state["step"] = "invoice_delivery"
        await query.message.reply_text(
            "روش ارسال فاکتور را انتخاب کنید:",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📨 ارسال مستقیم برای مشتری", callback_data="admin_invoice_delivery_direct")],
                [InlineKeyboardButton("📋 ساخت پیام برای فوروارد دستی", callback_data="admin_invoice_delivery_manual")]
            ])
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_invoice_delivery_(direct|manual)$"))
    async def admin_invoice_delivery(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        state = admin_states.get(query.from_user.id)
        if not state or state.get("step") != "invoice_delivery":
            await query.answer("فرآیند ساخت فاکتور منقضی شده است.", show_alert=True)
            return

        target_id = state["target_id"]
        description = state.get("description", "")
        approval_required = bool(state.get("approval_required", True))
        try:
            invoice_id = create_invoice(
                target_id, state["title"], state["amount"], description,
                service_id=state.get("service_id"), created_by=query.from_user.id,
                approval_required=approval_required
            )
        except ValueError as e:
            await query.answer(str(e), show_alert=True)
            return
        invoice = get_invoice(invoice_id)
        admin_states.pop(query.from_user.id, None)

        if approval_required:
            body = (
                "🧾 فاکتور پرداختی\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"شماره فاکتور: #{invoice_id}\n"
                f"شرح: {invoice['title']}\n"
                + (f"توضیحات: {description}\n" if description else "")
                + "━━━━━━━━━━━━━━━━━━\n"
                + f"مبلغ سرویس: {format_price(invoice['base_amount'])} تومان\n"
                + f"💰 مبلغ قابل پرداخت: {format_price(invoice['total_amount'])} تومان\n"
                + "━━━━━━━━━━━━━━━━━━\n"
                + f"💳 شماره کارت: {config.get('payment_card', 'YOUR_CARD')}\n"
                + f"👤 صاحب کارت: {config.get('payment_name', 'CARD_OWNER')}\n\n"
                + "پس از واریز، از دکمه زیر اقدام و تصویر رسید را ارسال کنید.\n"
                + "پرداخت پس از بررسی مدیریت نهایی می‌شود."
            )
            markup = InlineKeyboardMarkup([[
                InlineKeyboardButton("💳 پرداخت و ارسال رسید", callback_data=f"invoice_pay_{invoice_id}")
            ]])
        else:
            body = (
                "🧾 صورتحساب اطلاع‌رسانی\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"شماره اطلاعیه: #{invoice_id}\n"
                f"شرح: {invoice['title']}\n"
                + (f"توضیحات: {description}\n" if description else "")
                + "━━━━━━━━━━━━━━━━━━\n"
                + (f"مبلغ پایه: {format_price(invoice['base_amount'])} تومان\n" if invoice["base_amount"] else "")

                + f"جمع مورد اطلاع: {format_price(invoice['total_amount'])} تومان\n"
                + "━━━━━━━━━━━━━━━━━━\n"
                + "این پیام صرفاً جهت اطلاع از وضعیت حساب شما ارسال شده است.\n"
                + "نیازی به پرداخت از طریق این پیام، ارسال رسید یا تأیید آن نیست."
            )
            markup = None

        try:
            if query.data.endswith("_direct"):
                await client.send_message(target_id, body, reply_markup=markup)
                await query.message.reply_text(
                    f"✅ {'اطلاعیه' if not approval_required else 'فاکتور'} #{invoice_id} مستقیماً برای مشتری ارسال شد."
                )
            else:
                await client.send_message(query.from_user.id, body, reply_markup=markup)
                await query.message.reply_text(
                    "📋 پیام آماده شد و در گفت‌وگوی خودتان قرار گرفت؛ آن را برای مشتری فوروارد کنید."
                )
        except Exception as e:
            await query.message.reply_text(
                f"رکورد #{invoice_id} ساخته شد اما ارسال پیام ناموفق بود: {e}"
            )
        await query.answer("ثبت شد.")

    @app.on_callback_query(filters.regex(r"^admin_invoice_review_\d+$"))
    async def admin_invoice_review(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        invoice_id = int(query.data.rsplit("_", 1)[1])
        invoice = get_invoice(invoice_id)
        if (not invoice or invoice.get("status") != "pending"
                or not invoice.get("approval_required", 1)
                or not str(invoice.get("receipt_file_id") or "").strip()):
            await query.answer("این فاکتور رسید معتبرِ در انتظار بررسی ندارد.", show_alert=True)
            return
        remaining = max(0, int(invoice.get("total_amount") or 0) - int(invoice.get("paid_amount") or 0))
        label = "درخواست شارژ کیف پول" if invoice.get("invoice_type") == "wallet_topup" else (invoice.get("title") or "فاکتور پرداختی")
        customer = get_user(invoice["user_id"]) or {}
        customer_name = " ".join(
            part for part in (customer.get("first_name"), customer.get("last_name")) if part
        ).strip() or "نام ثبت نشده"
        customer_username = str(customer.get("username") or "").strip().lstrip("@")
        customer_link = f'<a href="tg://user?id={int(invoice["user_id"])}">{html.escape(customer_name)}</a>'
        await query.message.edit_text(
            f"💳 بررسی {'شارژ کیف پول' if invoice.get('invoice_type') == 'wallet_topup' else 'فاکتور پرداختی'} #{invoice_id}\n\n"
            f"👤 مشتری: {customer_link}\n"
            + (f"🔗 نام کاربری: @{html.escape(customer_username)}\n" if customer_username else "")
            + f"🆔 شناسه: <code>{invoice['user_id']}</code>\n"
            f"📌 نوع درخواست: {html.escape(str(label))}\n"
            f"💰 مبلغ درخواستی: {format_price(invoice.get('total_amount'))} تومان\n"
            f"✅ پرداخت قبلی ثبت‌شده: {format_price(invoice.get('paid_amount') or 0)} تومان\n"
            f"💵 مانده فاکتور: {format_price(remaining)} تومان\n"
            f"📅 تاریخ درخواست: {format_jalali_datetime(invoice.get('created_at'))}\n\n"
            "⚠️ مبلغ واریزی روی رسید بانکی را با مبلغ درخواستی بالا تطبیق دهید؛ تصویر رسید به‌تنهایی تأیید بانکی محسوب نمی‌شود.",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ تأیید پرداخت کامل", callback_data=f"admin_invoice_approve_{invoice_id}_{payment_receipt_token(invoice['receipt_file_id'])}")],
                [InlineKeyboardButton("💳 ثبت پرداخت جزئی", callback_data=f"admin_invoice_partial_{invoice_id}_{payment_receipt_token(invoice['receipt_file_id'])}")],
                [InlineKeyboardButton("❌ رد رسید و درخواست ارسال مجدد", callback_data=f"admin_invoice_reject_{invoice_id}_{payment_receipt_token(invoice['receipt_file_id'])}")],
                [InlineKeyboardButton("⬅️ بازگشت", callback_data="admin_pending")]
            ])
        )
        try:
            await client.send_photo(
                query.from_user.id,
                invoice["receipt_file_id"],
                caption=(
                    f"{'💰 درخواست شارژ کیف پول' if invoice.get('invoice_type') == 'wallet_topup' else '🧾 فاکتور پرداختی'} #{invoice_id}\n"
                    f"👤 {customer_name} | 🆔 {invoice['user_id']}\n"
                    f"💵 مبلغ درخواستی: {format_price(invoice.get('total_amount'))} تومان"
                )
            )
        except Exception as exc:
            print(f"Invoice review receipt send failed #{invoice_id}: {exc}")
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_invoice_reject_\d+_[a-f0-9]{10}$"))
    async def admin_invoice_reject(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        match = re.fullmatch(r"admin_invoice_reject_(\d+)_([a-f0-9]{10})", query.data or "")
        if not match:
            await query.answer("دکمه بررسی معتبر نیست؛ فهرست پرداخت‌ها را دوباره باز کنید.", show_alert=True)
            return
        invoice_id = int(match.group(1))
        expected_token = match.group(2)
        invoice = get_invoice(invoice_id)
        receipt_file_id = str((invoice or {}).get("receipt_file_id") or "")
        if (not invoice or invoice.get("status") != "pending"
                or not invoice.get("approval_required", 1)
                or not receipt_file_id
                or payment_receipt_token(receipt_file_id) != expected_token):
            await query.answer("این دکمه مربوط به رسید قبلی است یا فاکتور معتبر نیست.", show_alert=True)
            return
        if not reject_invoice_receipt(invoice_id, expected_file_id=receipt_file_id):
            await query.answer("رسید در همین فاصله تغییر کرده است؛ دوباره بررسی کنید.", show_alert=True)
            return
        try:
            await client.send_message(
                invoice["user_id"],
                f"❌ رسید فاکتور #{invoice_id} تأیید نشد.\n"
                "لطفاً رسید صحیح و جدید را برای همین فاکتور ارسال کنید.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("📸 ارسال رسید جدید", callback_data=f"invoice_pay_{invoice_id}")
                ]])
            )
        except Exception as exc:
            print(f"Invoice receipt rejection notification failed #{invoice_id}: {exc}")
        await query.message.reply_text(f"❌ رسید فاکتور #{invoice_id} رد شد؛ فاکتور باز ماند تا رسید جدید ارسال شود.")
        await query.answer("رسید رد شد؛ پرداخت قبلی یا فاکتور حذف نشد.")

    @app.on_callback_query(filters.regex(r"^admin_invoice_partial_\d+_[a-f0-9]{10}$"))
    async def admin_invoice_partial(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        match = re.fullmatch(r"admin_invoice_partial_(\d+)_([a-f0-9]{10})", query.data or "")
        if not match:
            await query.answer("دکمه بررسی معتبر نیست؛ فهرست پرداخت‌ها را دوباره باز کنید.", show_alert=True)
            return
        invoice_id = int(match.group(1))
        expected_token = match.group(2)
        invoice = get_invoice(invoice_id)
        receipt_file_id = str((invoice or {}).get("receipt_file_id") or "")
        if (not invoice or invoice.get("status") != "pending"
                or not invoice.get("approval_required", 1)
                or not receipt_file_id
                or payment_receipt_token(receipt_file_id) != expected_token):
            await query.answer("این دکمه مربوط به رسید قبلی است یا فاکتور معتبر نیست.", show_alert=True)
            return
        admin_states[query.from_user.id] = {
            "step": "invoice_partial_amount",
            "invoice_id": invoice_id,
            "receipt_file_id": receipt_file_id
        }
        await query.message.reply_text("مبلغی را که در این رسید پرداخت شده، به تومان وارد کنید:")
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_invoice_approve_\d+_[a-f0-9]{10}$"))
    async def admin_invoice_approve(client, query):
        if not admin(query.from_user.id, config):
            return
        match = re.fullmatch(r"admin_invoice_approve_(\d+)_([a-f0-9]{10})", query.data or "")
        if not match:
            await query.answer("دکمه بررسی معتبر نیست؛ فهرست پرداخت‌ها را دوباره باز کنید.", show_alert=True)
            return
        invoice_id = int(match.group(1))
        expected_token = match.group(2)
        invoice = get_invoice(invoice_id)
        receipt_file_id = str((invoice or {}).get("receipt_file_id") or "")
        if (not invoice or invoice.get("status") != "pending"
                or not receipt_file_id
                or payment_receipt_token(receipt_file_id) != expected_token
                or not invoice.get("approval_required", 1)):
            await query.answer("این دکمه مربوط به رسید قبلی است یا فاکتور معتبر نیست.", show_alert=True)
            return
        if not mark_invoice_paid(
            invoice_id,
            created_by=query.from_user.id,
            expected_receipt_file_id=receipt_file_id
        ):
            await query.answer("این فاکتور قبلاً بررسی شده.", show_alert=True)
            return
        if invoice.get("invoice_type") == "wallet_topup":
            amount = int(invoice.get("base_amount") or 0)
            percent = get_wallet_bonus_percent(invoice['user_id'])
            bonus = amount * percent // 100
            bonus_line = (
                f"🎁 هدیه {percent}٪: {format_price(bonus)} تومان"
                if percent > 0 else "🎁 هدیه شارژ: برای این حساب اعمال نمی‌شود."
            )
            message_text = (
                f"✅ شارژ کیف پول شما تأیید شد.\n"
                f"💵 مبلغ شارژ: {format_price(amount)} تومان\n"
                f"{bonus_line}\n"
                f"💰 موجودی جدید: {format_price(get_wallet_balance(invoice['user_id']))} تومان"
            )
        else:
            message_text = f"✅ پرداخت فاکتور #{invoice_id} تأیید شد."
        try:
            await client.send_message(invoice["user_id"], message_text)
        except Exception as e:
            print(f"Invoice approval notification error: {e}")
        await query.message.reply_text(f"✅ پرداخت فاکتور #{invoice_id} تأیید شد.")
        await query.answer("پرداخت تأیید شد.")
    @app.on_callback_query(
        filters.regex(r"^admin_user_\d+$")
    )
    async def admin_user_detail(client, query):

        if not admin(query.from_user.id, config):
            return

        target_id = int(query.data.split("_")[-1])
        user = get_user(target_id)

        if not user:
            await query.answer("❌ کاربر پیدا نشد.", show_alert=True)
            return

        orders = get_user_orders(target_id)
        subs = get_user_subscriptions(target_id, include_hidden=True)
        ref_count = get_referral_count(target_id)

        uname = user.get("username") or "—"
        name = user.get("first_name") or "—"

        text = (
            "👤 جزئیات کاربر\n\n"
            f"🚦 وضعیت دسترسی: {'🚫 مسدود' if user.get('is_blocked') else '🟢 فعال'}\n"
            f"🆔 شناسه: <code>{target_id}</code>\n"
            f"📛 نام: {html.escape(str(name))}\n"
            f"🔗 یوزرنیم تلگرام: {html.escape(str(uname))}\n"
            f"📅 عضویت: {format_jalali_datetime(user.get('joined_at'))}\n"
            f"👥 دعوت موفق: {ref_count}\n"
            f"🧾 تعداد سفارش: {len(orders)}\n"
            f"📦 تعداد اشتراک: {len(subs)}\n"
            f"💰 موجودی کیف پول: {format_price(get_wallet_balance(target_id))} تومان"
        )

        await query.message.edit_text(
            text,
            reply_markup=user_detail_keyboard(target_id, bool(user.get("is_blocked"))),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer()


    @app.on_callback_query(filters.regex(r"^admin_user_(block|unblock)_\d+$"))
    async def admin_user_block_toggle(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        action, target_text = query.data.rsplit("_", 2)[1:]
        target_id = int(target_text)
        if admin(target_id, config):
            await query.answer("امکان مسدودکردن حساب ادمین وجود ندارد.", show_alert=True)
            return
        target = get_user(target_id)
        if not target:
            await query.answer("کاربر پیدا نشد.", show_alert=True)
            return
        blocked = action == "block"
        if not set_user_blocked(target_id, blocked):
            await query.answer("تغییر وضعیت کاربر انجام نشد.", show_alert=True)
            return
        query.data = f"admin_user_{target_id}"
        await admin_user_detail(client, query)

    @app.on_callback_query(filters.regex(r"^admin_ufin_\d+_\d+$"))
    async def admin_user_financial_report(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return

        _, _, target_text, offset_text = query.data.split("_", 3)
        target_id = int(target_text)
        offset = max(0, int(offset_text))
        user = get_user(target_id)
        if not user:
            await query.answer("کاربر پیدا نشد.", show_alert=True)
            return

        page_size = 10
        summary = get_user_financial_summary(target_id)
        entries, total_entries = get_user_financial_history(
            target_id, limit=page_size, offset=offset
        )
        user_name = html.escape(str(user.get("first_name") or user.get("username") or target_id))
        history_from = offset + 1 if total_entries else 0
        history_to = min(offset + len(entries), total_entries)

        lines = [
            f"📊 <b>گزارش مالی کاربر</b>",
            f"👤 {user_name}  |  <code>{target_id}</code>",
            "",
            "━━━━━━━━━━━━━━━━━━",
            f"💳 <b>پرداخت مستقیم:</b> {format_price(summary['total_external_paid'])} تومان",
            f"   کارت‌به‌کارت {format_price(summary['card_order_total'])}  •  فاکتور {format_price(summary['invoice_paid_total'])}",
            f"🛒 <b>سفارش:</b> {summary['order_count']}  |  <b>فاکتور:</b> {summary['invoice_count']}",
            "━━━━━━━━━━━━━━━━━━",
            f"💰 <b>موجودی کیف پول:</b> {format_price(summary['balance'])} تومان",
            f"   شارژ {format_price(summary['topup_total'])}  •  خرید {format_price(summary['wallet_spent'])}"
            f"  •  برگشت {format_price(summary['refunds_total'])}",
            f"🎁 <b>پاداش کل:</b> {format_price(summary['total_rewards'])} تومان",
            f"   خرید {format_price(summary['cashback_total'])}  •  شارژ {format_price(summary['topup_bonus_total'])}",
            f"🏷️ <b>تخفیف اعمال‌شده:</b> {format_price(summary['discount_total'])} تومان",
            "━━━━━━━━━━━━━━━━━━",
            "",
            f"📜 <b>سوابق مالی ({history_from} تا {history_to} از {total_entries})</b>",
        ]

        if not entries:
            lines.append("هنوز سابقه مالی ثبت نشده است.")
        else:
            for index, item in enumerate(entries, start=offset + 1):
                entry_type = item.get("entry_type")
                amount = int(item.get("amount") or 0)
                status = str(item.get("status") or "").lower()
                title = html.escape(str(item.get("title") or "—"))
                stamp = html.escape(str(format_jalali_datetime(item.get("occurred_at"))))

                if entry_type == "order":
                    method = "کیف پول" if item.get("method") == "wallet" else "کارت‌به‌کارت"
                    state_label = {
                        "pending": "در انتظار رسید",
                        "approved": "پرداخت تأیید شد",
                        "completed": "سرویس تکمیل شد",
                        "refunded": "وجه برگشت شد",
                        "rejected": "رد شده",
                    }.get(status, "نامشخص")
                    extras = []
                    cashback = int(item.get("cashback_amount") or 0)
                    refund = int(item.get("refund_amount") or 0)
                    if cashback:
                        extras.append(f"پاداش {format_price(cashback)}")
                    if refund:
                        extras.append(f"برگشت {format_price(refund)}")
                    extra_text = f"  |  {'، '.join(extras)}" if extras else ""
                    lines.append(
                        f"{index}. 🛒 <b>{title}</b>\n"
                        f"   {format_price(amount)} تومان  •  {method}  •  {state_label}{extra_text}\n"
                        f"   <i>{stamp}</i>"
                    )
                elif entry_type == "invoice":
                    state_label = "تسویه‌شده" if status == "paid" else "در انتظار" if status == "pending" else status
                    if item.get("method") == "wallet_topup":
                        topup = int(item.get("topup_amount") or amount)
                        bonus = int(item.get("bonus_amount") or 0)
                        detail = f"شارژ {format_price(topup)}"
                        if bonus:
                            detail += f" + هدیه {format_price(bonus)}"
                        bonus_text = f"  •  هدیه {format_price(bonus)}" if bonus else ""
                        lines.append(
                            f"{index}. 💰 <b>شارژ کیف پول</b>\n"
                            f"   {format_price(topup)} تومان{bonus_text}  •  {state_label}\n"
                            f"   <i>{stamp}</i>"
                        )
                    else:
                        lines.append(
                            f"{index}. 🧾 <b>{title}</b> — {format_price(amount)} تومان"
                            f"  |  {state_label}\n   <i>{stamp}</i>"
                        )
                else:
                    sign = "+" if amount > 0 else "−" if amount < 0 else ""
                    wallet_label = {
                        "cashback": "پاداش خرید",
                        "refund": "برگشت وجه",
                        "admin_adjustment": "اصلاح موجودی",
                        "topup": "شارژ کیف پول",
                        "bonus": "هدیه شارژ",
                    }.get(status, "تراکنش کیف پول")
                    lines.append(
                        f"{index}. 💰 <b>{wallet_label}</b> — {sign}{format_price(abs(amount))} تومان"
                        f"\n   {title}  |  <i>{stamp}</i>"
                    )

        rows = []
        navigation = []
        if offset > 0:
            navigation.append(InlineKeyboardButton(
                "⬅️ قبلی", callback_data=f"admin_ufin_{target_id}_{max(0, offset - page_size)}"
            ))
        if offset + page_size < total_entries:
            navigation.append(InlineKeyboardButton(
                "بعدی ➡️", callback_data=f"admin_ufin_{target_id}_{offset + page_size}"
            ))
        if navigation:
            rows.append(navigation)
        rows.append([InlineKeyboardButton("⬅️ بازگشت به کاربر", callback_data=f"admin_user_{target_id}")])

        await query.message.edit_text(
            "\n".join(lines),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(rows)
        )
        await query.answer()

    @app.on_callback_query(
        filters.regex(r"^admin_uorders_\d+$")
    )
    async def admin_user_orders(client, query):

        if not admin(query.from_user.id, config):
            return

        target_id = int(query.data.split("_")[-1])
        orders = get_user_orders(target_id)

        if not orders:
            await query.message.edit_text(
                f"🧾 سفارشی برای کاربر <code>{target_id}</code> نیست.",
                reply_markup=user_detail_keyboard(target_id),
                parse_mode=enums.ParseMode.HTML
            )
            await query.answer()
            return

        lines = [
            f"🧾 سفارش‌های کاربر <code>{target_id}</code>\n",
            "روی هر سفارش بزنید تا مدیریت شود.\n"
        ]
        rows = []

        for o in orders[:25]:
            lines.append(
                f"#{o['id']} | {html.escape(str(o['service_name']))} | "
                f"<code>{html.escape(str(o['username']))}</code> | "
                f"{format_price(o['final_price'])} | {_order_status_label(o.get('status'))}"
            )
            rows.append(
                [
                    InlineKeyboardButton(
                        f"#{o['id']} | {_order_status_label(o.get('status'))}",
                        callback_data=f"admin_o_{o['id']}"
                    )
                ]
            )

        rows.append(
            [
                InlineKeyboardButton(
                    "⬅️ بازگشت",
                    callback_data=f"admin_user_{target_id}"
                )
            ]
        )

        await query.message.edit_text(
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_o_\d+$")
    )
    async def admin_order_manage(client, query):

        if not admin(query.from_user.id, config):
            return

        order_id = int(query.data.split("_")[-1])
        order = get_order(order_id)

        if not order:
            await query.answer("❌ سفارش پیدا نشد.", show_alert=True)
            return

        uid = order["user_id"]
        text = (
            f"🧾 مدیریت سفارش #{order_id}\n\n"
            f"👤 کاربر: <a href=\"tg://user?id={int(uid)}\">{int(uid)}</a>\n"
            f"📦 سرویس: {html.escape(str(order.get('service_name') or '—'))}\n"
            f"👤 نام کاربری: <code>{html.escape(str(order.get('username') or '—'))}</code>\n"
        )
        coupon_code = str(order.get("coupon") or "").strip()
        if coupon_code:
            text += (
                f"💰 قیمت اصلی: {format_price(order['original_price'])} تومان\n"
                f"🎟️ کد تخفیف: <code>{html.escape(coupon_code)}</code>\n"
                f"📉 میزان تخفیف: {int(order.get('discount_percent') or 0)}٪\n"
                f"💵 مبلغ پس از تخفیف: {format_price(order['final_price'])} تومان\n"
            )
        else:
            text += f"💰 مبلغ قابل پرداخت: {format_price(order['final_price'])} تومان\n"
        text += (
            f"🔵 وضعیت: {_order_status_label(order.get('status'))}\n"
            f"📅 تاریخ: {format_jalali_datetime(order.get('created_at'))}"
        )

        rows = []
        if order.get("status") == "pending":
            rows.append([
                InlineKeyboardButton(
                    "⏳ در انتظار بررسی",
                    callback_data=f"admin_ost_pending_{order_id}"
                ),
                InlineKeyboardButton(
                    "❌ رد شده",
                    callback_data=f"admin_ost_rejected_{order_id}"
                )
            ])
        rows.extend([
            [
                InlineKeyboardButton(
                    "🗑 حذف سفارش",
                    callback_data=f"admin_odel_{order_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "⬅️ بازگشت به سفارش‌ها",
                    callback_data=f"admin_uorders_{uid}"
                )
            ]
        ])

        try:
            await query.message.edit_text(
                text,
                reply_markup=InlineKeyboardMarkup(rows),
                parse_mode=enums.ParseMode.HTML
            )
        except MessageNotModified:
            # وضعیت و متن از قبل یکسان است؛ خطای بی‌ضرر تلگرام را نادیده بگیر.
            pass
        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_ost_(approved|pending|rejected)_\d+$")
    )
    async def admin_order_set_status(client, query):

        if not admin(query.from_user.id, config):
            return

        parts = query.data.split("_")
        # admin_ost_STATUS_ID
        status = parts[2]
        order_id = int(parts[3])
        order = get_order(order_id)

        if not order:
            await query.answer("❌ سفارش پیدا نشد.", show_alert=True)
            return

        if status == "approved" or order.get("status") == "approved":
            await query.answer(
                "تأیید پرداخت فقط از دکمه «تأیید پرداخت» در سفارشِ دارای رسید انجام می‌شود تا اکانت سرویس خودکار ساخته شود.",
                show_alert=True
            )
            return

        updated = update_order_status(order_id, status)
        if not updated:
            await query.answer(
                "تغییر وضعیت انجام نشد؛ ممکن است ظرفیت کد تخفیف تمام شده باشد یا سفارش دیگر قابل تغییر نباشد.",
                show_alert=True
            )
            return

        order = get_order(order_id)
        if not order:
            await query.answer("سفارش پیدا نشد.", show_alert=True)
            return

        uid = order["user_id"]

        await query.answer(f"وضعیت → {status}")
        # refresh detail
        query.data = f"admin_o_{order_id}"
        await admin_order_manage(client, query)


    @app.on_callback_query(
        filters.regex(r"^admin_odel_\d+$")
    )
    async def admin_order_delete(client, query):

        if not admin(query.from_user.id, config):
            return

        order_id = int(query.data.split("_")[-1])
        order = get_order(order_id)

        if not order:
            await query.answer("❌ سفارش پیدا نشد.", show_alert=True)
            return

        uid = order["user_id"]

        linked_sub = get_subscription_by_order(order_id)
        has_live_subscription = bool(
            linked_sub and str(linked_sub.get("status") or "").lower() != "deleted"
        )
        warning = (
            "\n\nاشتراک VPN فعال حذف نمی‌شود و در فهرست Hermes باقی می‌ماند؛ "
            "فقط سابقه سفارش پاک می‌شود و مبلغ آن به کیف پول برنمی‌گردد."
            if has_live_subscription else ""
        )
        await query.message.edit_text(
            f"🗑 حذف سفارش #{order_id}؟\n\nاین عمل قابل برگشت نیست.{warning}",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "✅ بله حذف کن",
                            callback_data=f"admin_odelok_{order_id}"
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            "❌ انصراف",
                            callback_data=f"admin_o_{order_id}"
                        )
                    ]
                ]
            )
        )
        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_odelok_\d+$")
    )
    @serialize_user_order_action(_order_callback_user_id)
    async def admin_order_delete_ok(client, query):

        if not admin(query.from_user.id, config):
            return

        order_id = int(query.data.split("_")[-1])
        order = get_order(order_id)
        uid = order["user_id"] if order else 0

        if order:
            linked_sub = get_subscription_by_order(order_id)
            has_linked_subscription = bool(linked_sub)
            has_live_subscription = bool(
                linked_sub and str(linked_sub.get("status") or "").lower() != "deleted"
            )

            username = str(order.get("username") or "").strip()
            # An approved order without any linked Hermes subscription may be
            # awaiting provisioning, so verify its provider account before
            # deleting or refunding it. The customer-level lock above ensures
            # a live provisioning action has finished before this check.
            if not has_live_subscription and order.get("status") == "approved":
                if not username:
                    await query.answer(
                        "نام کاربری سفارش موجود نیست؛ حذف و بازپرداخت خودکار امن نیست.",
                        show_alert=True
                    )
                    return
                alihapp = AliHappClient()
                if not alihapp.configured:
                    await query.answer(
                        "برای حذف امن این سفارش، ابتدا اتصال سرویس را فعال کنید.",
                        show_alert=True
                    )
                    return
                try:
                    remote_user = await alihapp.get_user(username)
                    if remote_user:
                        await query.answer(
                            "این نام کاربری هنوز در سرویس وجود دارد؛ ابتدا اکانت را از سرویس حذف کنید.",
                            show_alert=True
                        )
                        return
                except AliHappError as exc:
                    if "404" not in str(exc) and "not found" not in str(exc).lower():
                        await query.answer(
                            "وضعیت اکانت در سرویس مشخص نشد؛ برای جلوگیری از حذف اشتباه، سفارش نگه داشته شد.",
                            show_alert=True
                        )
                        return

            # Any linked subscription (including an account later marked
            # deleted) proves that provisioning succeeded previously. Refund
            # only approved orders with no historical linked subscription.
            if order.get("status") == "approved" and not has_linked_subscription:
                if not refund_wallet_order(
                    order_id,
                    "بازگشت وجه به کیف پول پس از تأیید نبود اکانت سرویس و حذف سفارش توسط مدیریت"
                ):
                    await query.answer(
                        "بازپرداخت ثبت نشد؛ سفارش برای بررسی دستی نگه داشته شد.",
                        show_alert=True
                    )
                    return

            if not delete_order(order_id):
                await query.answer("سفارش حذف نشد یا قبلاً حذف شده است.", show_alert=True)
                return

        await query.answer("حذف شد.")
        # back to orders list
        if uid:
            query.data = f"admin_uorders_{uid}"
            await admin_user_orders(client, query)
        else:
            await query.message.edit_text(
                "✅ سفارش حذف شد.",
                reply_markup=back_admin_keyboard()
            )


    @app.on_callback_query(
        filters.regex(r"^admin_usubs_\d+$")
    )
    async def admin_user_subs(client, query):

        if not admin(query.from_user.id, config):
            return

        target_id = int(query.data.split("_")[-1])
        subs = get_user_subscriptions(target_id, include_hidden=True)

        if not subs:
            await query.message.edit_text(
                f"📦 اشتراکی برای کاربر <code>{target_id}</code> نیست.",
                reply_markup=user_detail_keyboard(target_id),
                parse_mode=enums.ParseMode.HTML
            )
            await query.answer()
            return

        lines = [
            f"📦 اشتراک‌های کاربر <code>{target_id}</code>\n",
            "روی هر اشتراک بزنید تا مدیریت شود.\n"
        ]
        rows = []

        for s in subs[:25]:
            lines.append(
                f"#{s['id']} | {s['service_name']} | "
                f"<code>{s['username']}</code> | {s['status']}"
            )
            rows.append(
                [
                    InlineKeyboardButton(
                        f"#{s['id']} | {s['service_name'][:20]}",
                        callback_data=f"admin_s_{s['id']}"
                    )
                ]
            )

        rows.append(
            [
                InlineKeyboardButton(
                    "⬅️ بازگشت",
                    callback_data=f"admin_user_{target_id}"
                )
            ]
        )

        await query.message.edit_text(
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_s_\d+$")
    )
    async def admin_sub_manage(client, query):

        if not admin(query.from_user.id, config):
            return

        sub_id = int(query.data.split("_")[-1])
        sub = get_subscription(sub_id)

        if not sub:
            await query.answer("❌ اشتراک پیدا نشد.", show_alert=True)
            return

        uid = sub["user_id"]
        cfg = str(sub.get("config_text") or "—")
        if len(cfg) > 200:
            cfg = cfg[:200] + "..."
        status_label = {
            "active": "فعال",
            "inactive": "غیرفعال",
            "disabled": "غیرفعال",
            "expired": "منقضی‌شده",
        }.get(str(sub.get("status") or "").lower(), str(sub.get("status") or "نامشخص"))

        text = (
            f"📦 مدیریت اشتراک #{sub_id}\n\n"
            f"👤 کاربر: <code>{uid}</code>\n"
            f"📦 سرویس: {html.escape(str(sub.get('service_name') or '—'))}\n"
            f"👤 نام کاربری: <code>{html.escape(str(sub.get('username') or '—'))}</code>\n"
            f"🔵 وضعیت: {html.escape(status_label)}\n"
            f"📅 ایجاد: {format_jalali_datetime(sub.get('created_at'))}\n\n"
            f"⚙️ کانفیگ:\n<code>{html.escape(cfg)}</code>\n"
        )
        api = AliHappClient()
        if api.configured and sub.get("username"):
            try:
                raw = await api.get_user(sub["username"])
                api_user = extract_user_data(raw)
                limit = int(api_user.get("data_limit") or 0)
                used = int(api_user.get("used_traffic") or 0)
                def _bytes_label(value):
                    value = float(max(0, int(value or 0)))
                    for unit in ("B", "KB", "MB", "GB", "TB"):
                        if value < 1024 or unit == "TB":
                            return f"{value:.2f} {unit}"
                        value /= 1024
                    return f"{value:.2f} TB"
                text += (
                    "\n🌐 وضعیت سرویس: " + str(api_user.get("status") or "نامشخص")
                    + "\n💾 حجم کل: " + ("نامحدود" if limit <= 0 else _bytes_label(limit))
                    + "\n📤 مصرف‌شده: " + _bytes_label(used)
                    + "\n📥 باقی‌مانده: " + ("نامحدود" if limit <= 0 else _bytes_label(max(0, limit-used)))
                    + "\n📅 انقضا: " + str(api_user.get("expire") or "نامحدود")
                )
                api_url = extract_subscription_url(raw)
                if api_url:
                    text += f"\n🔗 لینک سرویس:\n{html.escape(api_url)}"
            except Exception as api_error:
                text += f"\n⚠️ دریافت اطلاعات سرویس ناموفق بود: {html.escape(str(api_error))}"
        saved_url = str(sub.get("subscription_url") or "").strip()
        if saved_url.startswith(("https://", "http://")):
            text += f"\n🔗 لینک ذخیره‌شده:\n{html.escape(saved_url)}"

        # AliHapp is authoritative for live account state. Do not expose
        # local-only status or username/config edits that could desynchronize it.
        rows = [
            [
                InlineKeyboardButton("♻️ ریست مصرف حجم", callback_data=f"admin_api_reset_{sub_id}")
            ],
            [
                InlineKeyboardButton("▶️ اجرای مجدد سرویس", callback_data=f"admin_api_status_active_{sub_id}"),
                InlineKeyboardButton("⏸ توقف سرویس", callback_data=f"admin_api_status_disabled_{sub_id}")
            ],
            [
                InlineKeyboardButton("🗑 حذف اکانت از سرویس", callback_data=f"admin_api_delete_{sub_id}")
            ],
            [
                InlineKeyboardButton(
                    "🗑 حذف از فهرست Hermes",
                    callback_data=f"admin_sdel_{sub_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "⬅️ بازگشت به اشتراک‌ها",
                    callback_data=f"admin_usubs_{uid}"
                )
            ]
        ]

        await query.message.edit_text(
            text,
            reply_markup=InlineKeyboardMarkup(rows),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer()


    @app.on_callback_query(filters.regex(r"^admin_api_reset_\d+$"))
    async def admin_api_reset_usage(client, query):
        if not admin(query.from_user.id, config):
            return
        sub_id = int(query.data.rsplit("_", 1)[1])
        sub = get_subscription(sub_id)
        if not sub:
            await query.answer("اشتراک پیدا نشد.", show_alert=True)
            return
        try:
            await AliHappClient().reset_user(sub["username"])
            clear_subscription_alerts(sub_id)
            await query.answer("مصرف حجم در سرویس ریست شد.")
            query.data = f"admin_s_{sub_id}"
            await admin_sub_manage(client, query)
        except Exception as exc:
            await query.answer(f"خطا: {str(exc)[:180]}", show_alert=True)

    @app.on_callback_query(filters.regex(r"^admin_api_status_(active|disabled)_\d+$"))
    async def admin_api_set_status(client, query):
        if not admin(query.from_user.id, config):
            return
        parts = query.data.split("_")
        status = parts[3]
        sub_id = int(parts[4])
        sub = get_subscription(sub_id)
        if not sub:
            await query.answer("اشتراک پیدا نشد.", show_alert=True)
            return
        try:
            await AliHappClient().update_user(sub["username"], status=status)
            update_subscription_status(sub_id, status)
            await query.answer("وضعیت اکانت در سرویس تغییر کرد.")
            query.data = f"admin_s_{sub_id}"
            await admin_sub_manage(client, query)
        except Exception as exc:
            await query.answer(f"خطا: {str(exc)[:180]}", show_alert=True)

    @app.on_callback_query(filters.regex(r"^admin_api_delete_\d+$"))
    async def admin_api_delete_prompt(client, query):
        if not admin(query.from_user.id, config):
            return
        sub_id = int(query.data.rsplit("_", 1)[1])
        sub = get_subscription(sub_id)
        if not sub:
            await query.answer("اشتراک پیدا نشد.", show_alert=True)
            return
        await query.message.edit_text(
            f"⚠️ اکانت <code>{html.escape(str(sub['username']))}</code> از پنل سرویس حذف شود؟\n"
            "این کار دسترسی VPN را قطع می‌کند و قابل برگشت نیست.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("بله، حذف اکانت", callback_data=f"admin_api_delete_yes_{sub_id}")],
                [InlineKeyboardButton("انصراف", callback_data=f"admin_s_{sub_id}")]
            ]),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_api_delete_yes_\d+$"))
    async def admin_api_delete_confirm(client, query):
        if not admin(query.from_user.id, config):
            return
        sub_id = int(query.data.rsplit("_", 1)[1])
        sub = get_subscription(sub_id)
        if not sub:
            await query.answer("اشتراک پیدا نشد.", show_alert=True)
            return
        try:
            try:
                await AliHappClient().delete_user(sub["username"])
            except AliHappError as exc:
                error_text = str(exc).lower()
                # A remote 404 means the account is already absent; synchronize
                # the local record instead of leaving a stale active entry.
                if "404" not in error_text and "not found" not in error_text:
                    raise
            update_subscriptions_status_by_username(sub["username"], "deleted")
            await query.message.edit_text("🗑 اکانت از سرویس حذف شد؛ سابقه سفارش در Hermes باقی ماند.")
            await query.answer("اکانت حذف شد یا از قبل وجود نداشت.")
        except Exception as exc:
            await query.answer(f"خطا: {str(exc)[:180]}", show_alert=True)

    @app.on_callback_query(filters.regex(r"^admin_sst_(active|inactive)_\d+$"))
    async def admin_sub_set_status(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        await query.answer(
            "این عملیات دستی غیرفعال است؛ اطلاعات سرویس فقط از سرویس مدیریت می‌شود.",
            show_alert=True
        )


    @app.on_callback_query(filters.regex(r"^admin_seditcfg_\d+$"))
    async def admin_sub_edit_cfg(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        await query.answer(
            "این عملیات دستی غیرفعال است؛ اطلاعات سرویس فقط از سرویس مدیریت می‌شود.",
            show_alert=True
        )


    @app.on_callback_query(filters.regex(r"^admin_sedituser_\d+$"))
    async def admin_sub_edit_user(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        await query.answer(
            "این عملیات دستی غیرفعال است؛ اطلاعات سرویس فقط از سرویس مدیریت می‌شود.",
            show_alert=True
        )


    @app.on_callback_query(filters.regex(r"^admin_seditname_\d+$"))
    async def admin_sub_edit_name(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        await query.answer(
            "این عملیات دستی غیرفعال است؛ اطلاعات سرویس فقط از سرویس مدیریت می‌شود.",
            show_alert=True
        )


    @app.on_callback_query(
        filters.regex(r"^admin_sdel_\d+$")
    )
    async def admin_sub_delete(client, query):

        if not admin(query.from_user.id, config):
            return

        sub_id = int(query.data.split("_")[-1])
        sub = get_subscription(sub_id)

        if not sub:
            await query.answer("❌ اشتراک پیدا نشد.", show_alert=True)
            return

        await query.message.edit_text(
            f"🗑 حذف اشتراک #{sub_id} از فهرست Hermes؟\n\nاکانت VPN در سرویس حذف نمی‌شود و همچنان فعال می‌ماند. برای قطع سرویس، از دکمه «حذف اکانت از سرویس» استفاده کنید.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "✅ بله حذف کن",
                            callback_data=f"admin_sdelok_{sub_id}"
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            "❌ انصراف",
                            callback_data=f"admin_s_{sub_id}"
                        )
                    ]
                ]
            )
        )
        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_sdelok_\d+$")
    )
    async def admin_sub_delete_ok(client, query):

        if not admin(query.from_user.id, config):
            return

        sub_id = int(query.data.split("_")[-1])
        sub = get_subscription(sub_id)
        uid = sub["user_id"] if sub else 0

        if sub:
            # Keep order linkage and financial history; hide it from the
            # customer-facing list just like the customer's own hide action.
            delete_subscription(sub_id, user_id=uid)

        await query.answer("از فهرست Hermes پنهان شد.")
        if uid:
            query.data = f"admin_usubs_{uid}"
            await admin_user_subs(client, query)
        else:
            await query.message.edit_text(
                "✅ اشتراک حذف شد.",
                reply_markup=back_admin_keyboard()
            )


    @app.on_callback_query(
        filters.regex(r"^admin_ureset_\d+$")
    )
    async def admin_user_reset(client, query):

        if not admin(query.from_user.id, config):
            return

        target_id = int(query.data.split("_")[-1])

        await query.message.edit_text(
            f"♻️ ریست اطلاعات کاربر <code>{target_id}</code>\n\n"
            "این کار اشتراک‌ها و شمارنده‌های دعوت را پاک می‌کند.\n"
            "سفارش‌ها برای تاریخچه نگه داشته می‌شوند.\n\n"
            "مطمئن هستید؟",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "✅ بله، ریست کن",
                            callback_data=f"admin_uresetok_{target_id}"
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            "❌ انصراف",
                            callback_data=f"admin_user_{target_id}"
                        )
                    ]
                ]
            ),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_uresetok_\d+$")
    )
    async def admin_user_reset_ok(client, query):

        if not admin(query.from_user.id, config):
            return

        target_id = int(query.data.split("_")[-1])
        active_remote = [
            item for item in get_user_subscriptions(target_id, include_hidden=True)
            if str(item.get("status") or "").lower() != "deleted"
        ]
        if active_remote:
            await query.answer(
                "برای جلوگیری از باقی‌ماندن اکانت فعال، ابتدا هر اشتراک را از دکمه «حذف اکانت از سرویس» حذف کنید؛ سپس ریست را انجام دهید.",
                show_alert=True
            )
            return

        reset_user_info(target_id)

        await query.message.edit_text(
            f"✅ اطلاعات کاربر <code>{target_id}</code> ریست شد.",
            reply_markup=user_detail_keyboard(target_id),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer("ریست شد.")


    @app.on_callback_query(filters.regex(r"^admin_uaddsub_\d+$"))
    async def admin_user_addsub(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        await query.answer(
            "این عملیات دستی غیرفعال است؛ اطلاعات سرویس فقط از سرویس مدیریت می‌شود.",
            show_alert=True
        )


    @app.on_callback_query(filters.regex(r"^admin_wallet_\d+$"))
    async def admin_wallet_detail(client, query):
        if not primary_admin(query.from_user.id, config):
            await query.answer("فقط مدیر اصلی به مدیریت کیف پول کاربران دسترسی دارد.", show_alert=True)
            return
        target_id = int(query.data.rsplit("_", 1)[1])
        user = get_user(target_id) or {}
        balance = get_wallet_balance(target_id)
        transactions = get_wallet_transactions(target_id, 8)
        display_name = html.escape(str(user.get("first_name") or "بدون نام"))
        username = html.escape("@" + str(user.get("username"))) if user.get("username") else "ندارد"
        lines = [
            "💼 <b>مدیریت کیف پول</b>",
            "━━━━━━━━━━━━━━━━━━",
            f"👤 مشتری: <b>{display_name}</b>",
            f"🆔 شناسه تلگرام: <code>{target_id}</code>",
            f"🔗 نام کاربری: {username}",
            "━━━━━━━━━━━━━━━━━━",
            f"💰 <b>موجودی قابل استفاده: {format_price(balance)} تومان</b>",
            "",
            "📚 <b>۸ تراکنش اخیر</b>",
        ]
        type_labels = {
            "topup": "شارژ کیف پول",
            "bonus": "هدیه شارژ",
            "cashback": "پاداش خرید",
            "debit": "پرداخت سفارش",
            "refund": "بازگشت وجه",
            "admin_adjustment": "اصلاح دستی مدیریت",
        }
        if transactions:
            for index, item in enumerate(transactions, start=1):
                amount = int(item.get("amount") or 0)
                sign = "+" if amount > 0 else "−"
                kind = type_labels.get(str(item.get("transaction_type") or ""), "تراکنش")
                reference = ""
                if item.get("reference_type") and item.get("reference_id"):
                    reference = f" · مرجع {html.escape(str(item['reference_type']))} #{int(item['reference_id'])}"
                actor = f" · ثبت‌کننده <code>{int(item['created_by'])}</code>" if item.get("created_by") else ""
                description = html.escape(str(item.get("description") or kind))
                lines.extend([
                    f"\n<b>{index}. {kind}</b>",
                    f"💵 {sign}{format_price(abs(amount))} تومان",
                    f"🧾 {description}{reference}{actor}",
                    f"🕒 {html.escape(str(format_jalali_datetime(item.get('created_at'))))}",
                ])
        else:
            lines.append("هنوز تراکنشی برای این کیف پول ثبت نشده است.")
        lines.extend(["", "━━━━━━━━━━━━━━━━━━", "هر اصلاح دستی با دلیل و شناسه مدیر در سوابق مالی ذخیره می‌شود."])
        await query.message.edit_text(
            "\n".join(lines),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("➕➖ اصلاح موجودی با پیش‌نمایش", callback_data=f"admin_wallet_adjust_{target_id}")],
                [InlineKeyboardButton("⬅️ بازگشت به پروفایل مشتری", callback_data=f"admin_user_{target_id}")]
            ])
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_wallet_adjust_\d+$"))
    async def admin_wallet_adjust_start(client, query):
        if not primary_admin(query.from_user.id, config):
            await query.answer("فقط مدیر اصلی می‌تواند موجودی را دستی تغییر دهد.", show_alert=True)
            return
        target_id = int(query.data.rsplit("_", 1)[1])
        admin_states[query.from_user.id] = {
            "step": "wallet_adjust_amount",
            "target_id": target_id,
        }
        await query.message.reply_text(
            "مبلغ تغییر موجودی را به تومان وارد کنید.\n"
            "برای افزایش عدد مثبت و برای کسر عدد منفی بفرستید.\n"
            "مثال: 50000 یا -20000"
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_wallet_adjust_(confirm|cancel)$"))
    async def admin_wallet_adjust_confirm(client, query):
        user_id = query.from_user.id
        if not primary_admin(user_id, config):
            await query.answer("فقط مدیر اصلی می‌تواند موجودی را تغییر دهد.", show_alert=True)
            return
        state = admin_states.get(user_id) or {}
        if state.get("step") != "wallet_adjust_confirm":
            await query.answer("این پیش‌نمایش منقضی شده است؛ دوباره شروع کنید.", show_alert=True)
            return
        if query.data.endswith("_cancel"):
            admin_states.pop(user_id, None)
            await query.message.edit_text("❌ اصلاح موجودی لغو شد؛ هیچ تغییری در کیف پول انجام نشد.")
            await query.answer("لغو شد.")
            return
        target_id = int(state["target_id"])
        amount = int(state["amount"])
        reason = str(state.get("reason") or "")
        try:
            adjust_wallet_balance(target_id, amount, reason, user_id)
        except Exception as exc:
            admin_states.pop(user_id, None)
            await query.answer(f"ثبت تغییر انجام نشد: {exc}", show_alert=True)
            return
        admin_states.pop(user_id, None)
        balance = get_wallet_balance(target_id)
        await query.message.edit_text(
            "✅ <b>اصلاح موجودی ثبت شد.</b>\n\n"
            f"👤 مشتری: <code>{target_id}</code>\n"
            f"💸 تغییر: {'افزایش' if amount > 0 else 'کسر'} {format_price(abs(amount))} تومان\n"
            f"📝 دلیل: {html.escape(reason)}\n"
            f"💰 موجودی جدید: <b>{format_price(balance)} تومان</b>",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("💼 مشاهده کیف پول", callback_data=f"admin_wallet_{target_id}")
            ]])
        )
        try:
            await client.send_message(
                target_id,
                f"💰 کیف پول شما به‌روزرسانی شد.\n"
                f"مبلغ: {format_price(abs(amount))} تومان ({'افزایش' if amount > 0 else 'کسر'})\n"
                f"موجودی فعلی: {format_price(balance)} تومان"
            )
        except Exception as exc:
            print(f"Wallet adjustment notification failed for {target_id}: {exc}")
        await query.answer("تغییر موجودی ثبت شد.")

    @app.on_message(filters.private & filters.text, group=-10)
    async def admin_wallet_adjust_input(client, message):
        user_id = message.from_user.id
        if not primary_admin(user_id, config):
            return
        state = admin_states.get(user_id) or {}
        step = state.get("step")
        if step not in ("wallet_adjust_amount", "wallet_adjust_reason"):
            return

        text = (message.text or "").strip()
        if step == "wallet_adjust_amount":
            try:
                amount = int(text.replace(",", "").replace("٬", "").replace("تومان", "").strip())
                if amount == 0:
                    raise ValueError
            except ValueError:
                await message.reply_text("❌ مبلغ معتبر نیست. عدد مثبت برای افزایش یا منفی برای کسر وارد کنید.")
                raise StopPropagation
            state["amount"] = amount
            state["step"] = "wallet_adjust_reason"
            admin_states[user_id] = state
            await message.reply_text("📝 دلیل این تغییر موجودی را بنویسید. این توضیح در سوابق مالی ثبت می‌شود:")
            raise StopPropagation

        reason = text.strip()
        if len(reason) < 3:
            await message.reply_text("❌ دلیل باید حداقل ۳ نویسه باشد. دوباره بنویسید:")
            raise StopPropagation
        target_id = int(state["target_id"])
        amount = int(state["amount"])
        current_balance = get_wallet_balance(target_id)
        new_balance = current_balance + amount
        if new_balance < 0:
            await message.reply_text(
                f"❌ این تغییر باعث منفی شدن موجودی می‌شود. موجودی فعلی: {format_price(current_balance)} تومان. "
                "مبلغ کسر را اصلاح کنید."
            )
            state["step"] = "wallet_adjust_amount"
            admin_states[user_id] = state
            raise StopPropagation
        state["reason"] = reason
        state["step"] = "wallet_adjust_confirm"
        admin_states[user_id] = state
        await message.reply_text(
            "🔎 <b>پیش‌نمایش اصلاح موجودی</b>\n\n"
            f"👤 مشتری: <code>{target_id}</code>\n"
            f"💰 موجودی فعلی: <b>{format_price(current_balance)} تومان</b>\n"
            f"💸 تغییر: <b>{'+' if amount > 0 else '−'}{format_price(abs(amount))} تومان</b>\n"
            f"💰 موجودی پس از ثبت: <b>{format_price(new_balance)} تومان</b>\n"
            f"📝 دلیل: {html.escape(reason)}\n\n"
            "فقط در صورت درست بودن مبلغ و مشتری، ثبت نهایی را بزنید.",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ ثبت نهایی تغییر", callback_data="admin_wallet_adjust_confirm")],
                [InlineKeyboardButton("❌ لغو عملیات", callback_data="admin_wallet_adjust_cancel")],
            ])
        )
        raise StopPropagation

    @app.on_callback_query(
        filters.regex(r"^admin_msg_\d+$")
    )
    async def admin_msg_user(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        target_id = int(query.data.split("_")[-1])

        admin_states[query.from_user.id] = {
            "step": "message_user",
            "target_id": target_id
        }

        await query.message.reply_text(
            f"✉️ پیام خود را برای کاربر <code>{target_id}</code> بنویسید:",
            parse_mode=enums.ParseMode.HTML
        )

        await query.answer()


    # =========================================================
    # آمار
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_stats$")
    )
    async def admin_stats(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        users = get_users_count()
        orders = get_orders_count()
        pending = len(
            get_pending_orders()
        )
        services = len(
            get_services(True)
        )

        await query.message.edit_text(
            "📊 آمار ربات\n\n"
            f"👥 کاربران: {users}\n"
            f"🧾 کل سفارش‌ها: {orders}\n"
            f"⏳ سفارش‌های در انتظار: {pending}\n"
            f"📦 سرویس‌های فعال: {services}",
            reply_markup=back_admin_keyboard()
        )

        await query.answer()

    # =========================================================
    # کد تخفیف
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_coupon$")
    )
    async def admin_coupon(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        admin_states[
            query.from_user.id
        ] = {
            "step": "coupon"
        }

        await query.message.reply_text(
            "🎟️ ساخت کد تخفیف\n\n"
            "فرمت:\n"
            "CODE PERCENT MAX_USES\n\n"
            "مثال:\n"
            "HERMES20 20 100\n\n"
            "برای استفاده نامحدود، عدد 0 را بزنید."
        )

        await query.answer()

    # =========================================================
    # پاداش دعوت
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_rewards$")
    )
    async def admin_rewards(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        rewards = get_pending_rewards()

        if not rewards:

            await query.message.edit_text(
                "🎁 پاداش در انتظاری وجود ندارد.",
                reply_markup=back_admin_keyboard()
            )

            await query.answer()
            return

        rows = []

        for reward in rewards:

            rows.append(
                [
                    InlineKeyboardButton(
                        f"🎁 #{reward['id']} | "
                        f"کاربر {reward['user_id']} | 10GB",
                        callback_data=f"admin_reward_{reward['id']}"
                    )
                ]
            )

        rows.append(
            [
                InlineKeyboardButton(
                    "⬅️ بازگشت",
                    callback_data="admin_home"
                )
            ]
        )

        await query.message.edit_text(
            "🎁 پاداش‌های در انتظار:",
            reply_markup=InlineKeyboardMarkup(rows)
        )

        await query.answer()

    # =========================================================
    # اعمال پاداش
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^admin_reward_\d+$")
    )
    async def admin_reward(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        reward_id = int(
            query.data.split("_")[-1]
        )

        mark_reward_applied(
            reward_id
        )

        await query.answer(
            "پاداش ثبت شد."
        )

        await query.message.reply_text(
            "✅ پاداش به عنوان اعمال‌شده ثبت شد.\n\n"
            "⚠️ پاداش ۱۰GB هنوز خودکار به سرویس منتقل نمی‌شود و باید در پنل سرویس برای کاربر اعمال شود."
        )

    # =========================================================
    # پیام همگانی
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_broadcast$")
    )
    async def admin_broadcast(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        admin_states[
            query.from_user.id
        ] = {
            "step": "broadcast"
        }

        await query.message.reply_text(
            "📢 پیام همگانی را ارسال کنید.\n\nمی‌توانید متن، عکس همراه کپشن، ویدیو یا فایل بفرستید:"
        )

        await query.answer()

    # =========================================================
    # تنظیمات دکمه‌ها
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_buttons$")
    )
    async def admin_buttons(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        await query.message.edit_text(
            "⚙️ تنظیمات دکمه‌های کاربر",
            reply_markup=buttons_keyboard(config)
        )

        await query.answer()

    # =========================================================
    # روشن/خاموش کردن دکمه
    # =========================================================

    @app.on_callback_query(
        filters.regex(r"^admin_toggle_.+$")
    )
    async def admin_toggle(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        key = query.data.replace(
            "admin_toggle_",
            "",
            1
        )

        allowed_keys = {
            "buy_enabled", "renew_enabled", "subscriptions_enabled",
            "status_enabled", "referral_enabled", "coupon_enabled",
            "order_history_enabled", "account_enabled", "support_enabled",
            "tutorial_enabled", "free_test_enabled", "festival_enabled",
        }
        if key not in allowed_keys or key not in config:
            await query.answer(
                "❌ این تنظیم دکمه معتبر نیست.",
                show_alert=True
            )
            return

        previous = config.get(key, False)
        config[key] = not bool(previous)
        try:
            save_config(config)
        except Exception as exc:
            config[key] = previous
            print(f"Admin button setting save failed for {key}: {exc}")
            await query.answer(
                "❌ ذخیره تنظیم انجام نشد؛ وضعیت قبلی حفظ شد.",
                show_alert=True
            )
            return

        await query.message.edit_text(
            "⚙️ تنظیمات دکمه‌های کاربر",
            reply_markup=buttons_keyboard(config)
        )

        await query.answer(
            "✅ تنظیمات تغییر کرد."
        )

    @app.on_callback_query(filters.regex("^admin_finance_settings$"))
    async def admin_finance_settings(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        admin_states.pop(query.from_user.id, None)
        await query.message.edit_text(
            financial_settings_text(),
            reply_markup=financial_settings_keyboard()
        )
        await query.answer()

    @app.on_callback_query(filters.regex("^admin_fin_toggle_(wallet|partner)$"))
    async def admin_fin_toggle(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        section = query.data.rsplit("_", 1)[1]
        setting_key = "wallet_bonus_enabled" if section == "wallet" else "partner_discount_enabled"
        current = _financial_switch_enabled(setting_key, True)
        set_setting(setting_key, "0" if current else "1")
        await query.message.edit_text(
            financial_settings_text(),
            reply_markup=financial_settings_keyboard()
        )
        await query.answer("تنظیم ذخیره شد.")

    @app.on_callback_query(filters.regex("^admin_fin_percent_(wallet|partner)$"))
    async def admin_fin_percent(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        section = query.data.rsplit("_", 1)[1]
        if section == "wallet":
            setting_key, setting_label = "wallet_bonus_percent", "درصد پاداش کیف پول"
            current = _financial_setting_percent(setting_key, 10)
        else:
            setting_key, setting_label = "partner_discount_percent", "درصد تخفیف همکار"
            current = _financial_setting_percent(setting_key, 15)
        admin_states[query.from_user.id] = {
            "step": "financial_percent",
            "setting_key": setting_key,
            "setting_label": setting_label,
        }
        await query.message.reply_text(
            f"✏️ {setting_label} فعلی: {current}٪\n\nدرصد جدید را از ۰ تا ۱۰۰ ارسال کنید."
        )
        await query.answer()

    # =========================================================
    # تنظیمات پرداخت
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_payment$")
    )
    async def admin_payment(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        admin_states[
            query.from_user.id
        ] = {
            "step": "payment_card"
        }

        await query.message.reply_text(
            "💳 شماره کارت جدید را وارد کنید:"
        )

        await query.answer()


    # =========================================================
    # مدیریت آموزش‌ها
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_tutorials$")
    )
    async def admin_tutorials(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        tutorials = get_tutorials(False)

        await query.message.edit_text(
            "📚 مدیریت آموزش‌ها\n\n"
            "روی هر مورد بزنید تا متن، فایل نصب یا ویدیو را تنظیم کنید.\n"
            "با «➕ افزودن دکمه آموزش» می‌توانید دکمه جدید بسازید.",
            reply_markup=admin_tutorials_keyboard(tutorials)
        )

        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_tut_\d+$")
    )
    async def admin_tut_item(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            return

        tutorial_id = int(query.data.split("_")[-1])
        item = get_tutorial(tutorial_id)

        if not item:
            await query.answer("❌ پیدا نشد.", show_alert=True)
            return

        status = "فعال" if item["active"] else "غیرفعال"
        has_file = "دارد" if item.get("file_id") else "ندارد"
        has_video = "دارد" if item.get("video_file_id") else "ندارد"
        body_preview = (item.get("body_text") or "")[:120]

        await query.message.edit_text(
            f"📚 {item['title']}\n\n"
            f"وضعیت: {status}\n"
            f"فایل نصب: {has_file}\n"
            f"ویدیو: {has_video}\n\n"
            f"متن:\n{body_preview}",
            reply_markup=admin_tutorial_item_keyboard(tutorial_id)
        )

        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_tut_text_\d+$")
    )
    async def admin_tut_text(client, query):

        if not admin(query.from_user.id, config):
            return

        tutorial_id = int(query.data.split("_")[-1])

        admin_states[query.from_user.id] = {
            "step": "tut_text",
            "tutorial_id": tutorial_id
        }

        await query.message.reply_text(
            "✏️ متن کامل این آموزش را ارسال کنید:\n\n"
            "همین متن وقتی کاربر روی دکمه بزند نمایش داده می‌شود."
        )

        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_tut_file_\d+$")
    )
    async def admin_tut_file(client, query):

        if not admin(query.from_user.id, config):
            return

        tutorial_id = int(query.data.split("_")[-1])

        admin_states[query.from_user.id] = {
            "step": "tut_file",
            "tutorial_id": tutorial_id
        }

        await query.message.reply_text(
            "📎 فایل نصب (APK یا هر فایل دیگر) را همینجا ارسال کنید.\n"
            "برای پاک کردن فایل، کلمه clear را بفرستید."
        )

        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_tut_video_\d+$")
    )
    async def admin_tut_video(client, query):

        if not admin(query.from_user.id, config):
            return

        tutorial_id = int(query.data.split("_")[-1])

        admin_states[query.from_user.id] = {
            "step": "tut_video",
            "tutorial_id": tutorial_id
        }

        await query.message.reply_text(
            "🎬 ویدیو آموزشی را همینجا ارسال کنید.\n"
            "برای پاک کردن، کلمه clear را بفرستید."
        )

        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^admin_tut_toggle_\d+$")
    )
    async def admin_tut_toggle(client, query):

        if not admin(query.from_user.id, config):
            return

        tutorial_id = int(query.data.split("_")[-1])
        new_state = toggle_tutorial(tutorial_id)

        tutorials = get_tutorials(False)

        await query.message.edit_text(
            "📚 مدیریت آموزش‌ها",
            reply_markup=admin_tutorials_keyboard(tutorials)
        )

        await query.answer(
            "🟢 فعال شد." if new_state else "🔴 غیرفعال شد."
        )


    @app.on_callback_query(
        filters.regex(r"^admin_tut_del_\d+$")
    )
    async def admin_tut_del(client, query):

        if not admin(query.from_user.id, config):
            return

        tutorial_id = int(query.data.split("_")[-1])
        delete_tutorial(tutorial_id)

        tutorials = get_tutorials(False)

        await query.message.edit_text(
            "📚 مدیریت آموزش‌ها\n\nآیتم حذف شد.",
            reply_markup=admin_tutorials_keyboard(tutorials)
        )

        await query.answer("حذف شد.")


    @app.on_callback_query(
        filters.regex("^admin_tut_add$")
    )
    async def admin_tut_add(client, query):

        if not admin(query.from_user.id, config):
            return

        admin_states[query.from_user.id] = {
            "step": "tut_add_title"
        }

        await query.message.reply_text(
            "➕ عنوان دکمه آموزش جدید را بنویسید:\n\n"
            "مثال: آموزش اتصال در مک"
        )

        await query.answer()



    # =========================================================
    # پشتیبان‌گیری
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_backup$")
    )
    async def admin_backup(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            await query.answer(
                "❌ دسترسی ندارید.",
                show_alert=True
            )
            return

        await query.answer(
            "در حال ساخت بکاپ..."
        )

        try:

            zip_path = create_backup(config)

            await client.send_document(
                query.from_user.id,
                zip_path,
                caption=(
                    "💾 بکاپ کامل Hermes VPN\n\n"
                    "این فایل شامل دیتابیس کاربران، "
                    "سفارش‌ها، اشتراک‌ها و تنظیمات است.\n\n"
                    "حتماً آن را در Saved Messages "
                    "یا جای امن ذخیره کنید.\n"
                    "اگر Infrlo قطع شد، با همین فایل "
                    "می‌توانید همه چیز را برگردانید."
                )
            )

            await query.message.reply_text(
                "✅ بکاپ ساخته شد و برایتان ارسال گردید.",
                reply_markup=admin_reply_menu()
            )

        except Exception as e:

            await query.message.reply_text(
                f"❌ خطا در ساخت بکاپ:\n{e}",
                reply_markup=admin_reply_menu()
            )

    # =========================================================
    # شروع بازگردانی
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_restore$")
    )
    async def admin_restore(client, query):

        if not admin(
            query.from_user.id,
            config
        ):
            await query.answer(
                "❌ دسترسی ندارید.",
                show_alert=True
            )
            return

        admin_states[
            query.from_user.id
        ] = {
            "step": "restore_backup"
        }

        await query.message.reply_text(
            "♻️ بازگردانی بکاپ\n\n"
            "فایل zip بکاپ را همینجا ارسال کنید.\n\n"
            "⚠️ با تأیید نهایی، اطلاعات فعلی "
            "با اطلاعات داخل بکاپ جایگزین می‌شود.\n"
            "قبل از جایگزینی، یک کپی از دیتابیس فعلی "
            "به صورت خودکار نگه داشته می‌شود."
        )

        await query.answer()

    # =========================================================
    # دریافت فایل بکاپ
    # =========================================================

    @app.on_message(
        filters.private & filters.document,
        group=-1
    )
    async def admin_restore_file(client, message):

        user_id = message.from_user.id

        if not primary_admin(user_id, config):
            return

        state = admin_states.get(user_id)

        if not state or state.get("step") != "restore_backup":
            return

        doc = message.document

        file_name = (doc.file_name or "").lower()

        if not file_name.endswith(".zip"):

            await message.reply_text(
                "❌ فقط فایل zip بکاپ قبول است."
            )

            raise StopPropagation

        if doc.file_size and doc.file_size > 20 * 1024 * 1024:

            await message.reply_text(
                "❌ حجم فایل بیش از ۲۰ مگابایت است."
            )

            raise StopPropagation

        os.makedirs("data/backups", exist_ok=True)

        saved = await client.download_media(
            message.document,
            file_name="data/backups/incoming_restore.zip"
        )

        info = inspect_backup(saved)

        if not info.get("ok"):

            await message.reply_text(
                f"❌ {info.get('message', 'بکاپ نامعتبر است.')}"
            )

            raise StopPropagation

        admin_states[user_id] = {
            "step": "restore_confirm",
            "zip_path": saved
        }

        config_text = (
            "بله"
            if info.get("has_config")
            else "خیر"
        )

        await message.reply_text(
            "📦 مشخصات بکاپ:\n\n"
            f"👥 کاربران: {info['users']}\n"
            f"🧾 سفارش‌ها: {info['orders']}\n"
            f"📦 سرویس‌ها: {info['services']}\n"
            f"🔗 اشتراک‌ها: {info['subscriptions']}\n"
            f"⚙️ فایل تنظیمات: {config_text}\n\n"
            "اگر مورد تأیید است، بازگردانی را تأیید کنید.",
            reply_markup=restore_confirm_keyboard()
        )

        raise StopPropagation

    # =========================================================
    # تأیید بازگردانی
    # =========================================================

    @app.on_callback_query(
        filters.regex("^admin_restore_confirm$")
    )
    async def admin_restore_confirm(client, query):

        user_id = query.from_user.id

        if not admin(user_id, config):
            await query.answer(
                "❌ دسترسی ندارید.",
                show_alert=True
            )
            return

        state = admin_states.get(user_id)

        if not state or state.get("step") != "restore_confirm":
            await query.answer(
                "❌ درخواست بازگردانی منقضی شده.",
                show_alert=True
            )
            return

        zip_path = state.get("zip_path")

        result = restore_backup(zip_path, config)

        admin_states.pop(user_id, None)

        if not result.get("ok"):

            await query.message.reply_text(
                f"❌ {result.get('message', 'بازگردانی ناموفق بود.')}",
                reply_markup=admin_reply_menu()
            )

            await query.answer()
            return

        await query.message.reply_text(
            "✅ بکاپ با موفقیت بازگردانی شد.\n\n"
            f"👥 کاربران: {result.get('users', 0)}\n"
            f"🧾 سفارش‌ها: {result.get('orders', 0)}\n"
            f"📦 سرویس‌ها: {result.get('services', 0)}\n"
            f"🔗 اشتراک‌ها: {result.get('subscriptions', 0)}\n\n"
            "اطلاعات قبلی در پوشه data با پسوند "
            "before_restore نگه داشته شد.",
            reply_markup=admin_reply_menu()
        )

        await query.answer(
            "بازگردانی انجام شد."
        )

    @app.on_message(
        filters.private & (
            filters.document | filters.video | filters.animation
        ),
        group=-3
    )
    async def admin_media(client, message):

        user_id = message.from_user.id

        if not primary_admin(user_id, config):
            return

        state = admin_states.get(user_id)

        if not state:
            return

        step = state.get("step")

        if step not in ("tut_file", "tut_video", "restore_backup"):
            return

        if step == "restore_backup":
            # leave to restore handler if document zip
            if message.document and (message.document.file_name or "").lower().endswith(".zip"):
                return
            return

        tutorial_id = state["tutorial_id"]

        file_id = None

        if message.document:
            file_id = message.document.file_id
        elif message.video:
            file_id = message.video.file_id
        elif message.animation:
            file_id = message.animation.file_id

        if not file_id:

            await message.reply_text("❌ فایل معتبر نیست.")
            raise StopPropagation

        # Keep a durable copy inside the dedicated Telegram files channel.
        stored = await store_media_message(message)

        if stored and stored.get("file_id"):
            file_id = stored["file_id"]

        field = "file_id" if step == "tut_file" else "video_file_id"

        update_tutorial_field(
            tutorial_id,
            field,
            file_id
        )

        admin_states.pop(user_id, None)

        label = "فایل نصب" if step == "tut_file" else "ویدیو"

        await message.reply_text(
            f"✅ {label} ذخیره شد.\n"
            "وقتی کاربر این آموزش را بزند، این فایل برایش ارسال می‌شود.",
            reply_markup=admin_reply_menu()
        )

        raise StopPropagation




    async def _auto_approval_worker():
        while True:
            try:
                mode = _auto_approval_value()
                if mode != "manual" and AliHappClient().configured:
                    delay = int(mode)
                    due_orders = get_due_receipt_orders(delay, limit=30)
                    for order in due_orders:
                        order_id = int(order["id"])
                        if not approve_order(order_id, created_by=0):
                            continue
                        recipients = _configured_admin_ids(config)
                        for admin_id in recipients:
                            try:
                                await app.send_message(
                                    admin_id,
                                    "⏱️ سفارش با تنظیم تأیید خودکار تأیید شد.\n"
                                    f"🧾 سفارش: #{order_id}\n"
                                    f"👤 کاربر: {order.get('user_id')}\n"
                                    f"💰 مبلغ: {format_price(order.get('final_price') or 0)} تومان\n"
                                    "در حال ساخت سرویس در AliHapp..."
                                )
                            except Exception as notify_error:
                                print(f"Auto approval admin notification failed #{order_id}: {notify_error}")

                        async def _reply_to_admins(message_text, **kwargs):
                            for admin_id in recipients:
                                try:
                                    await app.send_message(admin_id, message_text, **kwargs)
                                except Exception as notify_error:
                                    print(f"Auto approval result notification failed #{order_id} for {admin_id}: {notify_error}")

                        async def _answer_auto(*args, **kwargs):
                            return None

                        auto_query = SimpleNamespace(
                            from_user=SimpleNamespace(id=0),
                            message=SimpleNamespace(reply_text=_reply_to_admins),
                            answer=_answer_auto,
                        )
                        try:
                            await _provision_approved_order(app, auto_query, order_id)
                        except Exception as provision_error:
                            print(f"Auto-approved order provisioning failed #{order_id}: {provision_error}")
            except asyncio.CancelledError:
                raise
            except Exception as worker_error:
                print(f"Auto approval worker error: {worker_error}")
            await asyncio.sleep(5)


    global _AUTO_APPROVAL_TASK
    if _AUTO_APPROVAL_TASK is None or _AUTO_APPROVAL_TASK.done():
        _AUTO_APPROVAL_TASK = asyncio.create_task(_auto_approval_worker())

