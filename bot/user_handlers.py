import html
import secrets
from datetime import datetime, timezone
from pyrogram import filters, enums, StopPropagation
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from bot.database import (
    add_or_update_user,
    get_user,
    is_user_blocked,
    get_services,
    get_service,
    create_order,
    get_order,
    set_receipt,
    get_user_orders,
    get_user_subscriptions,
    get_subscription,
    delete_subscription,
    get_referral_count,
    get_referral_reward_count,
    get_coupon,
    reset_low_volume_warning,
    get_tutorials,
    get_tutorial,
    get_invoice,
    set_invoice_receipt,
    mark_invoice_paid,
    get_user_invoices,
    get_setting,
    create_wallet_topup_invoice,
    get_wallet_balance,
    get_wallet_transactions,
    create_wallet_order,
    refund_wallet_order,
    get_wallet_bonus_percent,
    get_partner_discount_percent,
    is_affiliate_limited_customer,
    save_subscription,
    get_subscription_by_order,
    claim_free_test, complete_free_test, release_free_test_claim,
    is_free_test_username
)

from bot.helpers import (
    admin,
    primary_admin,
    calc,
    referral_link,
    normalize_username,
    valid_username,
    format_price,
    format_jalpanel_datetime,
    payment_receipt_token
)

from bot.keyboards import (
    main_menu,
    join_keyboard,
    services_reply_keyboard,
    confirm_reply_keyboard,
    confirm_order_keyboard,
    payment_reply_keyboard,
    subscriptions_reply_keyboard,
    tutorials_reply_keyboard
)

from bot.remote_storage import store_media_message

from bot.hermes_panel import (
    HermesPanelClient, HermesPanelError, extract_user_data, extract_subscription_url, find_available_username
)

from bot.referrals import record_successful_purchase
from bot.affiliate import get_affiliate_by_code, attribute_customer, record_affiliate_commission
from bot.qr import subscription_qr_file

def _api_user_data(payload):
    return extract_user_data(payload)


def _order_status_label(status):
    return {
        "pending": "در انتظار بررسی ⏳",
        "approved": "تأیید پرداخت‌شده ✅",
        "rejected": "رد شده ❌",
        "completed": "تکمیل‌شده ✅",
        "refunded": "وجه برگشت داده شد 💰",
    }.get(str(status or "").lower(), "نامشخص")


def _is_definite_api_rejection(exc):
    # Only explicit client-side rejection responses are safe to refund
    # automatically. Timeouts and server errors may have completed remotely.
    message = str(exc)
    return any(f"({status})" in message for status in (400, 401, 403, 404, 422))

def _format_traffic(value):
    try: amount = max(0, int(value or 0))
    except (TypeError, ValueError): return 'نامشخص'
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if amount < 1024 or unit == 'TB': return f'{amount:.2f} {unit}'
        amount /= 1024
    return f'{amount:.2f} TB'

def _format_api_expire(value):
    if value in (None, '', 0, '0'): return 'نامحدود'
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            dt = datetime.fromtimestamp(int(value), tz=timezone.utc)
        else:
            dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return dt.astimezone().strftime('%Y/%m/%d %H:%M')
    except (ValueError, TypeError, OSError, OverflowError): return str(value)

def _api_status_label(status):
    return {'active':'فعال 🟢','disabled':'غیرفعال 🔴','on_hold':'متوقف موقت 🟠','limited':'اتمام حجم ⚠️','expired':'منقضی‌شده ⛔'}.get(str(status or '').lower(), str(status or 'نامشخص'))

def _subscription_delivery_keyboard(subscription_id, url, *, include_delete=False):
    rows = []
    if url:
        rows.append([InlineKeyboardButton("🔗 باز کردن لینک اشتراک", url=url)])
        rows.append([InlineKeyboardButton("📱 دریافت QR Code", callback_data=f"sub_qr_{int(subscription_id)}")])
    if include_delete:
        rows.append([InlineKeyboardButton("🗑 حذف از فهرست ربات", callback_data=f"user_delete_sub_{int(subscription_id)}")])
    return InlineKeyboardMarkup(rows) if rows else None


async def _live_subscription_details(sub):
    username = str(sub.get('username') or '').strip()
    if not username: return None, None, 'نام کاربری این اشتراک ثبت نشده است.'
    api = HermesPanelClient()
    if not api.configured: return None, None, 'اتصال سرویس در دسترس نیست.'
    try:
        raw = await api.get_user(username)
        user = _api_user_data(raw)
        if not user: return None, None, 'اطلاعات اشتراک دریافت نشد.'
        limit = int(user.get('data_limit') or 0)
        used = int(user.get('used_traffic') or 0)
        left = max(0, limit - used) if limit > 0 else None
        lines = [
            f"📦 سرویس: {html.escape(str(sub.get('service_name') or 'VPN'))}",
            f"👤 نام کاربری: <code>{html.escape(username)}</code>",
            f"🔵 وضعیت: {_api_status_label(user.get('status'))}",
            f"💾 حجم کل: {'نامحدود' if limit <= 0 else _format_traffic(limit)}",
            f"📤 مصرف‌شده: {_format_traffic(used)}",
            f"📥 باقی‌مانده: {'نامحدود' if left is None else _format_traffic(left)}",
            f"📅 انقضا: {_format_api_expire(user.get('expire'))}",
        ]
        if user.get('online_at'): lines.append(f"🟢 آخرین اتصال: {_format_api_expire(user.get('online_at'))}")
        if user.get('created_at'): lines.append(f"🗓 ایجاد اکانت: {_format_api_expire(user.get('created_at'))}")
        url = extract_subscription_url(raw) or str(sub.get('subscription_url') or '').strip()
        if not url.startswith(('https://', 'http://')):
            url = ''
        return '\n'.join(lines), url, None
    except HermesPanelError as exc: return None, None, "خطای موقت هنگام دریافت وضعیت اشتراک."
    except Exception as exc:
        print(f"HermesPanel status lookup error for {username}: {exc}")
        return None, None, 'خطای موقت هنگام دریافت وضعیت اشتراک.'

from bot.order_locks import serialize_user_order_action

from bot.messages import (
    welcome,
    join_required,
    payment,
    order_text,
    custom_volume_quote_lines,
    order_created,
    receipt_received,
    no_services
)


from bot.state_store import PersistentStateMap

user_states = PersistentStateMap("user", ttl_seconds=7 * 24 * 60 * 60)
# Receipt targets are independent from the customer's current menu/workflow state.
# This lets a customer start another order without losing older unpaid orders.
receipt_targets = PersistentStateMap("user_receipt_targets", ttl_seconds=7 * 24 * 60 * 60)
# Keep invoice receipt selection separate from the menu/order workflow.
invoice_receipt_targets = PersistentStateMap("user_invoice_receipt_targets", ttl_seconds=7 * 24 * 60 * 60)


def _admin_recipient_ids(config):
    result = []
    for value in config.get("admin_ids", []):
        try:
            admin_id = int(value)
        except (TypeError, ValueError):
            continue
        if admin_id > 0 and admin_id not in result:
            result.append(admin_id)
    return result


def _wallet_bonus_percent(user_id=None):
    return get_wallet_bonus_percent(user_id)


def _partner_discount_percent(user_id):
    return get_partner_discount_percent(user_id)


def _wallet_home_text(balance, user_id=None):
    bonus_percent = _wallet_bonus_percent(user_id)
    bonus_text = (
        f"🎁 پاداش شارژ کیف پول و خرید کارت‌به‌کارت: {bonus_percent}٪ پس از تأیید پرداخت/فعال‌سازی موفق به کیف پول اضافه می‌شود. خرید با موجودی کیف پول شامل پاداش نیست."
        if bonus_percent > 0
        else (
            "🎁 برای این حساب پاداش شارژ و بازگشت وجه اعمال نمی‌شود."
            if user_id is not None and is_affiliate_limited_customer(user_id)
            else "🎁 پاداش شارژ و بازگشت وجه کیف پول در حال حاضر غیرفعال است."
        )
    )
    return (
        "💰 کیف پول Hermes\n\n"
        f"💵 موجودی قابل استفاده: <b>{format_price(balance)} تومان</b>\n\n"
        f"{bonus_text}\n\n"
        "برای مشاهده گردش مالی و جزئیات هر پرداخت، بخش تراکنش‌ها را باز کنید."
    )


def _wallet_home_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ شارژ کیف پول", callback_data="wallet_topup_start")],
        [InlineKeyboardButton("📜 مشاهده تراکنش‌ها", callback_data="wallet_transactions_page_0")],
        [InlineKeyboardButton("⬅️ منوی اصلی", callback_data="user_home")],
    ])


def _wallet_transactions_keyboard(offset, has_more):
    rows = []
    navigation = []
    if offset > 0:
        navigation.append(InlineKeyboardButton("⬅️ قبلی", callback_data=f"wallet_transactions_page_{max(0, offset - 8)}"))
    if has_more:
        navigation.append(InlineKeyboardButton("بعدی ➡️", callback_data=f"wallet_transactions_page_{offset + 8}"))
    if navigation:
        rows.append(navigation)
    rows.append([InlineKeyboardButton("➕ شارژ کیف پول", callback_data="wallet_topup_start")])
    rows.append([InlineKeyboardButton("↩️ بازگشت به کیف پول", callback_data="wallet_home")])
    return InlineKeyboardMarkup(rows)


def _wallet_transactions_text(entries, offset):
    if not entries:
        return "📜 <b>تراکنش‌های کیف پول</b>\n\nهنوز تراکنشی برای کیف پول شما ثبت نشده است."

    type_labels = {
        "topup": "شارژ کیف پول",
        "bonus": "هدیه شارژ",
        "cashback": "پاداش خرید",
        "debit": "پرداخت سفارش",
        "refund": "بازگشت وجه",
        "admin_adjustment": "اصلاح موجودی توسط مدیریت",
    }
    lines = ["📜 <b>تراکنش‌های کیف پول</b>", ""]
    for index, item in enumerate(entries, start=offset + 1):
        amount = int(item.get("amount") or 0)
        sign = "+" if amount >= 0 else "−"
        transaction_type = type_labels.get(
            str(item.get("transaction_type") or ""),
            "تراکنش"
        )
        reference = ""
        if item.get("reference_type") == "invoice" and item.get("reference_id"):
            reference = f" | فاکتور #{int(item['reference_id'])}"
        elif item.get("reference_type") == "order" and item.get("reference_id"):
            reference = f" | سفارش #{int(item['reference_id'])}"
        description = html.escape(str(item.get("description") or transaction_type))
        lines.append(
            f"<b>{index}. {html.escape(transaction_type)}</b>\n"
            f"💰 مبلغ: <b>{sign}{format_price(abs(amount))} تومان</b>\n"
            f"🧾 {description}{reference}\n"
            f"📅 {html.escape(str(format_jalpanel_datetime(item.get('created_at'))))}"
        )
        if index < offset + len(entries):
            lines.append("")
    return "\n".join(lines)


def _menu(config, user_id):
    return main_menu(
        config,
        is_admin=primary_admin(user_id, config)
    )


def _workflow_feature_key(state):
    """Return the feature toggle that owns an active customer workflow."""
    if not state:
        return None
    step = state.get("step")
    if step in ("coupon", "coupon_saved"):
        return "coupon_enabled"
    if step == "pick_tutorial":
        return "tutorial_enabled"
    if step == "pick_sub":
        return "subscriptions_enabled"
    if step in ("pick_renew_sub", "renew_confirm", "renew_username"):
        return "renew_enabled"
    if step in ("pick_service", "username", "custom_volume", "confirm"):
        return "renew_enabled" if state.get("order_type") == "renew" else "buy_enabled"
    return None


def _workflow_sales_gate_key(state):
    """Return the open/closed sales gate for an active purchase/renewal flow."""
    if not state:
        return None
    step = state.get("step")
    # Renewal selection/confirmation states are renewal-only even in
    # legacy workflow records that predate the explicit order_type field.
    if step in ("pick_renew_sub", "renew_confirm", "renew_username"):
        return "renew_open"
    if step not in ("pick_service", "username", "custom_volume", "confirm"):
        return None
    return "renew_open" if state.get("order_type") == "renew" else "purchase_open"


USER_NAVIGATION_TEXTS = {
    "🛒 خرید سرویس", "🔄 تمدید", "💰 کیف پول", "📦 اشتراک‌های من",
    "📊 وضعیت اشتراک", "👥 دعوت دوستان", "🎟️ کد تخفیف",
    "📜 تاریخچه سفارش‌ها", "👤 حساب من", "☎️ پشتیبانی",
    "📚 آموزش", "⚙️ پنل مدیریت", "⏸ کنترل فروش", "🎁 تست رایگان",
    "🎉 جشنواره", "🏠 منوی اصلی", "⬅️ بازگشت",
    "❌ لغو سفارش", "🏠 منوی کاربر",
}


def _remember_receipt_target(user_id, order_id):
    waiting = [
        item for item in get_user_orders(user_id)
        if item.get("status") == "pending"
        and not str(item.get("receipt_file_id") or "").strip()
    ]
    if len(waiting) == 1:
        receipt_targets[user_id] = {"order_id": order_id}
    else:
        # More than one order needs a receipt: force an explicit order choice.
        receipt_targets.pop(user_id, None)


def _order_confirmation_markup(state):
    if state.get("step") == "renew_confirm":
        return InlineKeyboardMarkup([
            [InlineKeyboardButton("💳 پرداخت کارت‌به‌کارت", callback_data="confirm_renew")],
            [InlineKeyboardButton("💰 پرداخت با کیف پول", callback_data="confirm_wallet_renew")],
            [InlineKeyboardButton("❌ لغو", callback_data="user_home")],
        ])
    return confirm_order_keyboard()


async def _reconfirm_if_price_changed(query, user_id, state, service, discount, final_price, order_type, coupon=None):
    quoted_price = state.get("quoted_final_price")
    # Missing snapshots belong to workflows created by an older bot version;
    # they must be shown once more before a payment can be accepted.
    if quoted_price is not None and int(quoted_price) == int(final_price):
        return False

    # The confirmed amount must remain the amount the customer saw. Clear any
    # wallet in-flight marker and require a fresh click for the new amount.
    state.pop("wallet_processing", None)
    state["discount"] = int(discount or 0)
    state["coupon"] = coupon
    state["quoted_final_price"] = int(final_price)
    user_states[user_id] = state
    await query.message.reply_text(
        order_text(
            service, state.get("username"), discount, final_price,
            order_type, coupon=coupon
        ),
        reply_markup=_order_confirmation_markup(state)
    )
    await query.answer(
        "مبلغ یا تخفیف سفارش تغییر کرده است؛ لطفاً مبلغ جدید را دوباره تأیید کنید.",
        show_alert=True
    )
    return True


async def _finish_wallet_order(client, query, user_id, state, order_type, config):
    if state.get("wallet_processing"):
        await query.answer("پرداخت شما در حال پردازش است.", show_alert=True)
        return
    state["wallet_processing"] = True
    user_states[user_id] = state
    if not HermesPanelClient().configured:
        state.pop("wallet_processing", None)
        user_states[user_id] = state
        await query.answer("پرداخت کیف پول تا زمان فعال بودن اتصال سرویس در دسترس نیست.", show_alert=True)
        return
    if order_type == "renew":
        try:
            remote_payload = await HermesPanelClient().get_user(str(state.get("username") or "").strip())
            remote_user = extract_user_data(remote_payload)
            if not remote_user or not remote_user.get("username"):
                raise HermesPanelError("اکانت در سرویس پیدا نشد.")
        except Exception as exc:
            state.pop("wallet_processing", None)
            user_states[user_id] = state
            await query.answer(
                "این اشتراک در سرویس وجود ندارد یا وضعیت آن قابل تأیید نیست؛ هیچ مبلغی از کیف پول کسر نشد.",
                show_alert=True
            )
            print(f"HermesPanel wallet renewal pre-check failed for {user_id}: {exc}")
            return

    service = (
        {"id": None, "name": state.get("service_name"), "volume_gb": int(state.get("volume_gb") or 0),
         "price": int(state.get("total_price") or 0)}
        if state.get("volume_gb") else get_service(state.get("service_id"))
    )
    if not service or (service.get("id") and not service.get("active")):
        state.pop("wallet_processing", None)
        user_states[user_id] = state
        await query.answer("سرویس پیدا نشد یا غیرفعال شده است.", show_alert=True)
        return
    # Recalculate partner eligibility at the moment of payment. Never retain
    # a discount from an earlier quote after a partner was deactivated.
    discount = _partner_discount_percent(user_id)
    coupon = state.get("coupon")
    if coupon:
        coupon_obj = get_coupon(coupon)
        if not coupon_obj:
            coupon = None
        else:
            discount = max(discount, int(coupon_obj["percent"]))
    _, final_price = calc(service["price"], discount)
    if await _reconfirm_if_price_changed(
        query, user_id, state, service, discount, final_price, order_type, coupon
    ):
        return
    try:
        order_id = create_wallet_order(
            user_id=user_id, service_id=service.get("id"),
            service_name=service["name"], order_type=order_type,
            username=state["username"], original_price=service["price"],
            discount_percent=discount, final_price=final_price, coupon=coupon,
            volume_gb=state.get("volume_gb") or service.get("volume_gb")
        )
    except ValueError as exc:
        state.pop("wallet_processing", None)
        user_states[user_id] = state
        await query.answer(str(exc), show_alert=True)
        return
    except Exception as exc:
        state.pop("wallet_processing", None)
        user_states[user_id] = state
        print(f"Wallet order database error for user {user_id}: {exc}")
        await query.answer(
            "ثبت پرداخت با خطا روبه‌رو شد و ساخت سرویس آغاز نشد. موجودی کیف پول را بررسی کنید؛ "
            "اگر مبلغی کسر شده، پیش از تلاش دوباره با پشتیبانی تماس بگیرید.",
            show_alert=True
        )
        return

    state["step"] = "wallet_processing"
    state["processing_order_id"] = order_id
    user_states[user_id] = state
    # Telegram UI failures must never interrupt a paid order before provisioning.
    try:
        await query.answer("پرداخت از کیف پول انجام شد.")
    except Exception as notify_error:
        print(f"Wallet payment callback notification failed #{order_id}: {notify_error}")
    try:
        await query.message.reply_text(
            f"✅ پرداخت سفارش #{order_id} انجام شد. در حال ساخت سرویس..."
        )
    except Exception as notify_error:
        print(f"Wallet order progress notification failed #{order_id}: {notify_error}")

    order = None
    api_mutation_started = False
    try:
        order = get_order(order_id)
        if not order:
            raise RuntimeError(f"Wallet order #{order_id} disappeared after debit.")
        hermes_panel = HermesPanelClient()
        username = str(order.get("username") or "").strip()
        volume_gb = int(order.get("volume_gb") or 0)
        if not username or volume_gb <= 0:
            raise ValueError("اطلاعات سفارش برای فعال‌سازی معتبر نیست.")
        api_mutation_started = True
        if order_type == "renew":
            api_user, subscription_url = await hermes_panel.renew_user(
                username=username, add_volume_gb=volume_gb
            )
        else:
            api_user = await hermes_panel.create_user(
                username=username, volume_gb=volume_gb,
                note=f"Hermes wallet order #{order_id}"
            )
            subscription_url = extract_subscription_url(api_user)
        if not subscription_url:
            raise HermesPanelError("لینک اشتراک از سرویس دریافت نشد.")
        subscription_id = save_subscription(
            user_id=user_id, order_id=order_id, service_name=order["service_name"],
            username=username, subscription_url=subscription_url, config_text=None
        )
        await record_successful_purchase(client, user_id, order_id)
        try:
            record_affiliate_commission(user_id, order_id)
        except Exception as affiliate_error:
            print(f"Affiliate commission recording failed for wallet order #{order_id}: {affiliate_error}")
        wallet_notice = (
            "🎉 ساخت سرویس با پرداخت کیف پول با موفقیت انجام شد.\n\n"
            f"🧾 سفارش: #{order_id}\n"
            f"👤 شناسه کاربر: {user_id}\n"
            f"📦 سرویس: {order.get('service_name') or '—'}\n"
            f"💾 حجم: {volume_gb}GB\n"
            f"👤 نام کاربری سرویس: {username}\n"
            f"💰 مبلغ پرداختی: {format_price(order.get('final_price') or 0)} تومان"
        )
        for admin_id in _admin_recipient_ids(config):
            try:
                await client.send_message(admin_id, wallet_notice)
            except Exception as notify_error:
                print(f"Wallet success admin notification failed #{order_id} for {admin_id}: {notify_error}")
        try:
            await client.send_message(
                user_id,
                "🎉 سرویس شما با موفقیت فعال شد!\n\n"
            f"🧾 سفارش: #{order_id}\n📦 سرویس: {html.escape(str(order['service_name']))}\n"
            f"💾 حجم: {volume_gb}GB\n👤 نام کاربری: <code>{html.escape(username)}</code>\n\n"
            f"🔗 لینک اشتراک:\n{html.escape(str(subscription_url))}",
                parse_mode=enums.ParseMode.HTML,
                reply_markup=_subscription_delivery_keyboard(subscription_id, subscription_url)
            )
        except Exception as notify_error:
            print(f"Wallet order notification failed #{order_id}: {notify_error}")
    except Exception as exc:
        print(f"Wallet order provisioning needs review #{order_id}: {exc}")
        # A definitive API rejection means provisioning was refused before
        # mutation. If no local subscription exists, reverse the wallet debit.
        refunded = False
        # Before the provider mutation starts, failure is unambiguous and the
        # wallet debit can be reversed. After a request is sent, refund only
        # on an explicit provider rejection and only when no local subscription exists.
        safe_to_refund = not api_mutation_started or _is_definite_api_rejection(exc)
        has_local_subscription = False
        if safe_to_refund and api_mutation_started:
            # If verification fails, default to present and do not risk refunding
            # while the provider may already have created the service.
            has_local_subscription = True
            try:
                has_local_subscription = bool(get_subscription_by_order(order_id))
            except Exception as check_error:
                print(f"Wallet refund safety check failed #{order_id}: {check_error}")
        if safe_to_refund and not has_local_subscription:
            try:
                refunded = refund_wallet_order(
                    order_id, "بازگشت خودکار وجه به‌دلیل ناموفق بودن فعال‌سازی"
                )
            except Exception as refund_error:
                print(f"Wallet refund database error #{order_id}: {refund_error}")
        try:
            if refunded:
                await client.send_message(
                    user_id,
                    "❌ فعال‌سازی سفارش انجام نشد. مبلغ پرداختی به کیف پول شما برگشت داده شد.\n"
                    f"🧾 سفارش: #{order_id}\n"
                    f"💰 موجودی فعلی کیف پول: {format_price(get_wallet_balance(user_id))} تومان"
                )
            else:
                await client.send_message(
                    user_id,
                    "⚠️ نتیجه نهایی فعال‌سازی سفارش هنوز مشخص نیست. برای جلوگیری از ساخت یا شارژ تکراری، "
                    "لطفاً سفارش دیگری ثبت نکنید؛ پشتیبانی وضعیت پرداخت و سرویس را بررسی می‌کند.\n"
                    f"🧾 سفارش: #{order_id}"
                )
        except Exception as notify_error:
            print(f"Wallet order customer notification failed #{order_id}: {notify_error}")
        for admin_id in _admin_recipient_ids(config):
            try:
                await client.send_message(
                    int(admin_id),
                    ("✅ مبلغ سفارش کیف پول به کیف پول مشتری برگشت داده شد.\n" if refunded
                     else "⚠️ بررسی دستی سفارش کیف پول لازم است؛ نتیجه API قطعی نیست.\n")
                    + f"🧾 سفارش: #{order_id}\n"
                    + f"👤 کاربر: <code>{user_id}</code>\n"
                    + f"🔑 نام کاربری: <code>{html.escape(str((order or {}).get('username') or ''))}</code>\n"
                    + f"جزئیات داخلی: <code>{html.escape(str(exc)[:900])}</code>",
                    parse_mode=enums.ParseMode.HTML
                )
            except Exception as notify_error:
                print(f"Wallet provisioning admin alert failed: {notify_error}")
    current_state = user_states.get(user_id)
    if current_state and current_state.get("processing_order_id") == order_id:
        user_states.pop(user_id, None)


def register(app, config):

    # Blocked customers are stopped before any user command or callback runs.
    @app.on_message(filters.private, group=-90)
    async def reject_blocked_customer_messages(client, message):
        user = getattr(message, "from_user", None)
        if not user or admin(user.id, config) or not is_user_blocked(user.id):
            return
        await message.reply_text("⛔ دسترسی شما به این ربات مسدود شده است.")
        raise StopPropagation

    @app.on_callback_query(
        filters.create(
            lambda _, __, query: bool(
                query.message
                and query.message.chat
                and query.message.chat.type in (enums.ChatType.PRIVATE, enums.ChatType.BOT)
            )
        ),
        group=-90,
    )
    async def reject_blocked_customer_callbacks(client, query):
        user = getattr(query, "from_user", None)
        if not user or admin(user.id, config) or not is_user_blocked(user.id):
            return
        await query.answer("⛔ دسترسی شما به این ربات مسدود شده است.", show_alert=True)
        raise StopPropagation

    async def is_joined(client, user_id):
        if not config.get("join_required_enabled", True):
            return True

        channel = config.get("channel_username", "")

        if not channel or "YOUR_CHANNEL" in channel:
            return True

        try:
            member = await client.get_chat_member(
                channel,
                user_id
            )

            return member.status not in (
                "left",
                "kicked"
            )

        except Exception:
            return False

    # Membership must be enforced on every private entry point, not only
    # /start; otherwise users can bypass the join gate by sending callbacks or
    # purchase commands directly.
    @app.on_message(
        filters.private & ~filters.command("start"),
        group=-21
    )
    async def membership_message_gate(client, message):
        user_id = message.from_user.id
        if admin(user_id, config):
            return
        if not await is_joined(client, user_id):
            await message.reply_text(
                join_required(config.get("channel_username", "@YOUR_CHANNEL")),
                reply_markup=join_keyboard(config.get("channel_username", "@YOUR_CHANNEL"))
            )
            raise StopPropagation

    @app.on_callback_query(
        ~filters.regex(r"^check_join$"),
        group=-21
    )
    async def membership_callback_gate(client, query):
        user_id = query.from_user.id
        if admin(user_id, config):
            return
        if not await is_joined(client, user_id):
            await query.answer(
                "برای استفاده از ربات ابتدا عضو کانال شوید.",
                show_alert=True
            )
            raise StopPropagation

    async def show_home(message):
        await message.reply_text(
            welcome(
                message.from_user.first_name or "دوست من"
            ),
            reply_markup=main_menu(
                config,
                is_admin=primary_admin(message.from_user.id, config)
            )
        )

    @app.on_message(
        filters.private & filters.command("start")
    )
    async def start_handler(client, message):

        user_id = message.from_user.id

        referral_by = None
        affiliate_code = None

        if message.command and len(message.command) > 1:
            arg = message.command[1]
            if arg.startswith("ref_"):
                try:
                    ref_id = int(arg.replace("ref_", ""))
                    if ref_id != user_id:
                        referral_by = ref_id
                except ValueError:
                    pass
            elif arg.startswith("aff_"):
                affiliate_code = arg

        old_user = get_user(user_id)
        if old_user:
            referral_by = old_user.get("referral_by")

        add_or_update_user(
            user_id,
            message.from_user.username,
            message.from_user.first_name,
            referral_by
        )

        # Affiliate attribution is assigned only on a genuinely new bot user.
        # Existing referral attribution and the legacy 5-invite reward remain untouched.
        if not old_user and affiliate_code:
            affiliate = get_affiliate_by_code(affiliate_code)
            if affiliate:
                attribute_customer(user_id, affiliate["user_id"])

        if not await is_joined(client, user_id):

            await message.reply_text(
                join_required(
                    config.get(
                        "channel_username",
                        "@YOUR_CHANNEL"
                    )
                ),
                reply_markup=join_keyboard(
                    config.get(
                        "channel_username",
                        "@YOUR_CHANNEL"
                    )
                )
            )

            return

        await show_home(message)

    @app.on_callback_query(
        filters.regex("^check_join$")
    )
    async def check_join(client, query):

        if await is_joined(
            client,
            query.from_user.id
        ):
            await query.message.edit_text(
                "✅ عضویت شما تأیید شد.\n\n"
                "حالا می‌توانید از منوی اصلی استفاده کنید."
            )

            await query.message.reply_text(
                "🏠 منوی اصلی",
                reply_markup=_menu(config, query.from_user.id)
            )
            await query.answer()

        else:
            await query.answer(
                "❌ هنوز عضو کانال نشده‌اید.",
                show_alert=True
            )

    @app.on_message(
        filters.private & filters.text
    )
    async def user_text(client, message):

        user_id = message.from_user.id

        add_or_update_user(
            user_id,
            message.from_user.username,
            message.from_user.first_name
        )

        text = message.text.strip()

        state = user_states.get(user_id)

        # A main-menu tap cancels an unfinished text prompt instead of leaving
        # an old input step armed. Preserve saved coupons and unpaid receipt flow.
        if (
            text in USER_NAVIGATION_TEXTS
            and state
            and state.get("step") not in ("waiting_receipt", "coupon_saved")
        ):
            user_states.pop(user_id, None)
            state = None

        # Re-check feature switches while the user is inside an already-open
        # text workflow. A menu item may have been disabled after the list was sent.
        state_feature_key = _workflow_feature_key(state)
        if state_feature_key == "coupon_enabled" and not config.get("coupon_enabled", True):
            user_states.pop(user_id, None)
            state = None
        elif (
            state_feature_key
            and text not in USER_NAVIGATION_TEXTS
            and not config.get(state_feature_key, True)
        ):
            user_states.pop(user_id, None)
            await message.reply_text(
                "⛔ این بخش در حال حاضر توسط مدیریت غیرفعال شده است.",
                reply_markup=_menu(config, user_id)
            )
            return

        sales_gate_key = _workflow_sales_gate_key(state)
        if (
            sales_gate_key
            and text not in USER_NAVIGATION_TEXTS
            and not config.get(sales_gate_key, True)
        ):
            user_states.pop(user_id, None)
            gate_label = "تمدید" if sales_gate_key == "renew_open" else "فروش"
            await message.reply_text(
                f"⛔ {gate_label} در حال حاضر بسته است.",
                reply_markup=_menu(config, user_id)
            )
            return

        # Hiding a menu button is not access control: enforce feature toggles
        # on manually typed button labels as well.
        feature_by_text = {
            "📦 اشتراک‌های من": "subscriptions_enabled",
            "📊 وضعیت اشتراک": "status_enabled",
            "👥 دعوت دوستان": "referral_enabled",
            "🎟️ کد تخفیف": "coupon_enabled",
            "📜 تاریخچه سفارش‌ها": "order_history_enabled",
            "👤 حساب من": "account_enabled",
            "☎️ پشتیبانی": "support_enabled",
            "📚 آموزش": "tutorial_enabled",
            "🎁 تست رایگان": "free_test_enabled",
            "🎉 جشنواره": "festival_enabled",
        }
        feature_key = feature_by_text.get(text)
        if feature_key and not config.get(feature_key, True):
            if state and _workflow_feature_key(state) == feature_key:
                user_states.pop(user_id, None)
                state = None
            await message.reply_text(
                "⛔ این بخش فعلاً توسط مدیریت غیرفعال شده است.",
                reply_markup=_menu(config, user_id)
            )
            return

        if text == "🛒 خرید سرویس":

            if not config.get("buy_enabled", True):
                user_states.pop(user_id, None)
                await message.reply_text("⛔ گزینه خرید سرویس فعلاً غیرفعال است.", reply_markup=_menu(config, user_id))
                return
            if not HermesPanelClient().configured:
                await message.reply_text("⛔ اتصال سرویس فعال نیست؛ تا زمان برقراری اتصال، امکان ثبت سفارش جدید وجود ندارد.", reply_markup=_menu(config, user_id))
                return

            services = [s for s in get_services(True) if int(s.get("volume_gb") or 0) >= 10]

            services_map = {}

            for s in services:
                label = (
                    f"📦 {s['name']} | {s['volume_gb']}GB"
                )
                services_map[label] = s["id"]

            prev = user_states.get(user_id) or {}

            user_states[user_id] = {
                "step": "pick_service",
                "services_map": services_map,
                "order_type": "buy",
                "discount": _partner_discount_percent(user_id)
            }

            if prev.get("coupon") and not is_affiliate_limited_customer(user_id):
                user_states[user_id]["coupon"] = prev["coupon"]
                user_states[user_id]["discount"] = prev.get(
                    "discount",
                    0
                )

            await message.reply_text(
                "🛒 سرویس موردنظر را انتخاب کنید:\n\n",
                reply_markup=services_reply_keyboard(services, include_custom=True)
            )

            return

        if text == "🔄 تمدید":

            if not config.get("renew_enabled", True):
                user_states.pop(user_id, None)
                await message.reply_text("⛔ گزینه تمدید فعلاً غیرفعال است.", reply_markup=_menu(config, user_id))
                return

            subscriptions = get_user_subscriptions(user_id)
            if not subscriptions:
                await message.reply_text(
                    "📦 هنوز اشتراکی برای تمدید ندارید. ابتدا یک سرویس تهیه کنید.",
                    reply_markup=_menu(config, user_id)
                )
                return

            sub_map = {}
            renewable_subscriptions = []
            for sub in subscriptions:
                username = str(sub.get("username") or "").strip()
                if not username or is_free_test_username(username):
                    continue
                renewable_subscriptions.append(sub)
                label = f"🔄 {sub['service_name']} | @{username} | #{sub['id']}"
                sub_map[label] = sub["id"]

            if not sub_map:
                await message.reply_text(
                    "⛔ اشتراک قابل تمدیدی در حساب شما پیدا نشد.",
                    reply_markup=_menu(config, user_id)
                )
                return

            user_states[user_id] = {
                "step": "pick_renew_sub",
                "order_type": "renew",
                "sub_map": sub_map
            }
            await message.reply_text(
                "🔄 یکی از اشتراک‌های قبلی خود را برای تمدید انتخاب کنید:",
                reply_markup=subscriptions_reply_keyboard(renewable_subscriptions, "🔄", include_id=True)
            )
            return

        if text == "📦 اشتراک‌های من":

            subscriptions = get_user_subscriptions(user_id)

            if not subscriptions:
                await message.reply_text(
                    "📦 هنوز اشتراکی برای شما ثبت نشده.",
                    reply_markup=_menu(config, user_id)
                )
                return

            sub_map = {}

            for sub in subscriptions:
                username = sub.get("username") or "بدون نام کاربری"
                label = (
                    f"📦 {sub['service_name']} | "
                    f"@{username}"
                )
                sub_map[label] = sub["id"]

            user_states[user_id] = {
                "step": "pick_sub",
                "sub_map": sub_map
            }

            await message.reply_text(
                "📦 اشتراک‌های شما — یکی را انتخاب کنید:",
                reply_markup=subscriptions_reply_keyboard(
                    subscriptions,
                    "📦"
                )
            )

            return

        if text == "📊 وضعیت اشتراک":

            subscriptions = get_user_subscriptions(user_id)
            if not subscriptions:
                await message.reply_text("📊 اشتراک فعالی ندارید.")
                return
            if not HermesPanelClient().configured:
                await message.reply_text("⛔ دریافت وضعیت لحظه‌ای فعلاً در دسترس نیست.", reply_markup=_menu(config, user_id))
                return
            await message.reply_text("⏳ در حال دریافت وضعیت اشتراک‌ها...")
            for sub in subscriptions:
                details, url, error = await _live_subscription_details(sub)
                if error:
                    body = f"📦 {html.escape(str(sub.get('service_name') or 'VPN'))}\n👤 <code>{html.escape(str(sub.get('username') or ''))}</code>\n❌ دریافت اطلاعات ناموفق بود: {html.escape(error)}"
                else:
                    body = details
                subscription_id = int(sub.get("id") or 0)
                markup = _subscription_delivery_keyboard(subscription_id, url) if subscription_id and url else None
                await message.reply_text(body, parse_mode=enums.ParseMode.HTML, reply_markup=markup)
            return

        if text == "👥 دعوت دوستان":

            count = get_referral_count(user_id)
            rewards = get_referral_reward_count(user_id)

            username = (await client.get_me()).username

            link = referral_link(
                username,
                user_id
            )

            await message.reply_text(
                "👥 دعوت دوستان\n\n"
                f"👤 دعوت‌های موفق: {count}\n"
                f"🎁 پاداش‌های ثبت‌شده: {rewards}\n\n"
                "به ازای هر ۵ خرید موفق از طریق لینک شما، "
                "۱۰GB هدیه برای شما ثبت می‌شود.\n\n"
                f"🔗 لینک دعوت شما:\n{link}"
            )

            return

        if text == "🎟️ کد تخفیف":

            user_states[user_id] = {
                "step": "coupon"
            }

            await message.reply_text(
                "🎟️ کد تخفیف را ارسال کنید:"
            )

            return

        if text == "📜 تاریخچه سفارش‌ها":

            orders = get_user_orders(user_id)

            if not orders:
                await message.reply_text(
                    "📜 هنوز سفارشی ندارید."
                )
                return

            lines = ["📜 تاریخچه سفارش‌ها:\n"]

            for order in orders[:20]:
                lines.append(
                    f"🧾 #{order['id']}\n"
                    f"📦 {order['service_name']}\n"
                    f"💰 {format_price(order['final_price'])} تومان\n"
                    f"🔵 {_order_status_label(order.get('status'))}\n"
                    f"📅 {format_jalpanel_datetime(order.get('created_at'))}\n"
                )

            await message.reply_text(
                "\n".join(lines)
            )

            return

        if text == "💰 کیف پول":
            balance = get_wallet_balance(user_id)
            await message.reply_text(
                _wallet_home_text(balance, user_id),
                parse_mode=enums.ParseMode.HTML,
                reply_markup=_wallet_home_keyboard()
            )
            return

        if text == "👤 حساب من":
            user = get_user(user_id) or {}
            lines = [
                "👤 حساب شما",
                "",
                f"🆔 شناسه: {user_id}",
                f"👤 نام کاربری: {user.get('username') or 'ندارد'}",
                f"📅 عضویت: {format_jalpanel_datetime(user.get('joined_at'))}",
            ]
            invoices = get_user_invoices(user_id, 10)
            pending = [x for x in invoices if x.get("status") == "pending"]
            if pending:
                lines.extend(["", "🧾 فاکتورهای پرداخت‌نشده:"])
                rows = []
                for invoice in pending:
                    lines.append(
                        f"#{invoice['id']} {invoice['title']} — "
                        f"{format_price(max(0, int(invoice['total_amount']) - int(invoice.get('paid_amount') or 0)))} تومان مانده"
                    )
                    rows.append([InlineKeyboardButton(
                        f"💳 پرداخت فاکتور #{invoice['id']}",
                        callback_data=f"invoice_pay_{invoice['id']}"
                    )])
                await message.reply_text(
                    "\n".join(lines),
                    reply_markup=InlineKeyboardMarkup(rows)
                )
            else:
                await message.reply_text("\n".join(lines))
            return

        if text == "☎️ پشتیبانی":

            support = config.get(
                "support_username",
                "@hermes_vpn1"
            )

            support = str(support).strip()

            if not support.startswith("@"):
                support = f"@{support}"

            username = support.replace("@", "")

            await message.reply_text(
                "☎️ پشتیبانی\n\n"
                "برای ارتباط مستقیم با پشتیبانی "
                "روی دکمه زیر بزنید:\n"
                f"👤 {support}",
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton(
                                "💬 چت با پشتیبانی",
                                url=f"https://t.me/{username}"
                            )
                        ]
                    ]
                )
            )

            return

        if text == "📚 آموزش":

            tutorials = get_tutorials(True)

            if not tutorials:
                await message.reply_text(
                    "📚 هنوز آموزشی ثبت نشده است.",
                    reply_markup=_menu(config, user_id)
                )
                return

            tut_map = {
                t["title"]: t["id"]
                for t in tutorials
            }

            user_states[user_id] = {
                "step": "pick_tutorial",
                "tut_map": tut_map
            }

            await message.reply_text(
                "📚 آموزش اتصال و استفاده\n\n"
                "پلتفرم موردنظر خود را انتخاب کنید:",
                reply_markup=tutorials_reply_keyboard(tutorials)
            )

            return

        if text == "🎁 تست رایگان":
            if not config.get("free_test_enabled", True):
                await message.reply_text("⛔ دریافت تست رایگان فعلاً غیرفعال است.", reply_markup=_menu(config, user_id))
                return
            if not HermesPanelClient().configured:
                await message.reply_text("⛔ سرویس تست در حال حاضر در دسترس نیست؛ لطفاً بعداً تلاش کنید.", reply_markup=_menu(config, user_id))
                return
            trial_username = f"trial_{user_id}_{secrets.randbelow(90000) + 10000}"
            expires_at = int(datetime.now(timezone.utc).timestamp()) + 3600
            if not claim_free_test(user_id, trial_username, expires_at):
                await message.reply_text("🎁 شما قبلاً اشتراک تست خود را دریافت کرده‌اید. هر کاربر فقط یک بار امکان دریافت تست دارد.", reply_markup=_menu(config, user_id))
                return
            api = HermesPanelClient()
            trial_subscription_id = None
            try:
                payload = await api.create_user(
                    username=trial_username,
                    data_limit_bytes=500 * 1024 ** 2,
                    expire=expires_at,
                    note=f"Hermes one-time 500MB trial for Telegram user {user_id}"
                )
                trial_url = extract_subscription_url(payload)
                if not trial_url:
                    raise HermesPanelError("لینک اشتراک تست دریافت نشد.")
                trial_subscription_id = save_subscription(
                    user_id=user_id, order_id=None,
                    service_name="اشتراک تست ۵۰۰ مگابایتی",
                    username=trial_username, subscription_url=trial_url,
                    config_text=None
                )
                if not complete_free_test(user_id, trial_subscription_id):
                    raise RuntimeError("ثبت نهایی سهمیه تست ناموفق بود.")
            except Exception as exc:
                print(f"Hermes free trial provisioning failed for {user_id}: {exc}")
                # Creation may have timed out after the panel accepted it. Try
                # deleting the deterministic username before releasing the claim.
                try:
                    try:
                        await api.delete_user(trial_username)
                    except HermesPanelError as cleanup_error:
                        cleanup_message = str(cleanup_error).lower()
                        if '404' not in cleanup_message and 'not found' not in cleanup_message:
                            raise
                    released = release_free_test_claim(user_id, trial_subscription_id)
                    if not released:
                        raise RuntimeError('رزرو تست رایگان برای آزادسازی پیدا نشد.')
                except Exception as cleanup_error:
                    print(f"Trial cleanup needs review for {trial_username}: {cleanup_error}")
                    await message.reply_text("⚠️ ساخت تست به مشکل خورد و وضعیت آن در حال بررسی است؛ لطفاً دوباره درخواست ندهید.")
                    return
                await message.reply_text("❌ ساخت اشتراک تست ناموفق بود. سهمیه تست شما مصرف نشده؛ لطفاً کمی بعد دوباره تلاش کنید.", reply_markup=_menu(config, user_id))
                return

            sub_id = trial_subscription_id
            await message.reply_text(
                "🎉 اشتراک تست شما فعال شد!\n\n"
                "💾 حجم: ۵۰۰ مگابایت\n⏱ مدت اعتبار: ۱ ساعت\n"
                "⚠️ پس از پایان زمان، کانفیگ به‌طور کامل حذف می‌شود.\n"
                "این تست فقط یک بار قابل دریافت است. تمدید ندارد.\n\n"
                f"🔗 لینک اشتراک:\n{html.escape(str(trial_url))}",
                parse_mode=enums.ParseMode.HTML,
                reply_markup=_subscription_delivery_keyboard(sub_id, trial_url)
            )
            return

        if text == "🎉 جشنواره":

            await message.reply_text(
                "🎉 در حال حاضر جشنواره فعالی وجود ندارد."
            )

            return

        # Cancel an unsubmitted order explicitly; navigating home must not
        # discard the in-memory link to a receipt the customer still intends to send.
        if text in ("⬅️ بازگشت", "🏠 منوی اصلی", "❌ لغو سفارش"):

            if text == "❌ لغو سفارش":
                if state and state.get("step") == "waiting_receipt":
                    order_id = state.get("order_id")
                    order = get_order(order_id) if order_id else None
                    if (order and order.get("user_id") == user_id
                            and order.get("status") == "pending"):
                        from bot.database import delete_pending_order
                        delete_pending_order(order_id, user_id=user_id)
                        target = receipt_targets.get(user_id) or {}
                        if target.get("order_id") == order_id:
                            receipt_targets.pop(user_id, None)
                user_states.pop(user_id, None)

            elif not (state and state.get("step") == "waiting_receipt"):
                user_states.pop(user_id, None)

            await message.reply_text(
                "🏠 منوی اصلی",
                reply_markup=_menu(config, user_id)
            )

            return

        # انتخاب سرویس از کیبورد پایین
        if state and state.get("step") == "pick_service":

            services_map = state.get("services_map") or {}

            if text == "✏️ انتخاب حجم دلخواه":
                user_states[user_id] = {
                    "step": "custom_volume", "order_type": state.get("order_type", "buy"),
                    "username": state.get("username"), "discount": state.get("discount", 0),
                    "coupon": state.get("coupon")
                }
                await message.reply_text("💾 حجم دلخواه را به گیگابایت وارد کنید.\nحداقل خرید یا تمدید: ۱۰ گیگابایت")
                return

            if text not in services_map:
                await message.reply_text("لطفاً یکی از بسته‌ها یا «انتخاب حجم دلخواه» را انتخاب کنید.")
                return

            service_id = services_map[text]
            service = get_service(service_id)

            if not service:

                await message.reply_text(
                    "❌ سرویس پیدا نشد.",
                    reply_markup=_menu(config, user_id)
                )

                user_states.pop(user_id, None)
                return

            discount = _partner_discount_percent(user_id)
            coupon = None

            saved = user_states.get(user_id) or {}

            if saved.get("step") == "coupon_saved" or saved.get("coupon"):
                # preserve coupon if was set before buy - actually pick_service overwrites state
                pass

            # اگر قبلاً کد تخفیف ذخیره شده بود از بین می‌رود چون state عوض شد؛
            # کاربر باید اول خرید بعد کد بزند یا برعکس. برای حفظ:
            # (اختیاری) — ساده نگه می‌داریم

            new_state = {
                "step": "username",
                "service_id": service_id,
                "order_type": state.get("order_type", "buy")
            }

            if state.get("coupon"):
                new_state["coupon"] = state["coupon"]
                new_state["discount"] = max(
                    int(state.get("discount", 0) or 0),
                    _partner_discount_percent(user_id)
                )
            elif _partner_discount_percent(user_id):
                new_state["discount"] = _partner_discount_percent(user_id)

            # اگر از تمدید آمده و نام کاربری از قبل هست، مستقیم برو تأیید
            if state.get("username") and state.get("order_type") == "renew":
                new_state["username"] = state["username"]
                new_state["step"] = "confirm"

                discount = new_state.get("discount", 0)
                _, final_price = calc(service["price"], discount)
                new_state["quoted_final_price"] = int(final_price)

                user_states[user_id] = new_state

                await message.reply_text(
                    order_text(
                        service,
                        new_state["username"],
                        discount,
                        final_price,
                        "renew",
                        coupon=new_state.get("coupon")
                    ),
                    reply_markup=confirm_reply_keyboard()
                )
                return

            user_states[user_id] = new_state

            await message.reply_text(
                f"📦 سرویس: {service['name']}\n"
                f"💾 حجم: {service['volume_gb']}GB\n"
                f"💰 قیمت: {format_price(calc(service['price'], new_state.get('discount', 0))[1])} تومان" + (f"\n🤝 تخفیف همکار: {int(new_state.get('discount') or 0)}٪" if new_state.get("discount") else "") + "\n"

                "👤 حالا نام کاربری دلخواه خود را ارسال کنید:\n"
                "(بدون @ — یا «❌ لغو سفارش»)",
                reply_markup=payment_reply_keyboard(
                    admin(user_id, config)
                )
            )

            return

        # انتخاب اشتراک قبلی برای تمدید
        if state and state.get("step") == "pick_renew_sub":
            sub_map = state.get("sub_map") or {}
            if text not in sub_map:
                await message.reply_text("لطفاً یکی از اشتراک‌های فهرست را انتخاب کنید.")
                return

            sub = get_subscription(sub_map[text])
            if not sub or int(sub.get("user_id") or 0) != user_id:
                user_states.pop(user_id, None)
                await message.reply_text("❌ اشتراک انتخاب‌شده معتبر نیست.", reply_markup=_menu(config, user_id))
                return

            username = str(sub.get("username") or "").strip()
            if not username or is_free_test_username(username):
                await message.reply_text("⛔ این اشتراک قابل تمدید نیست.")
                return

            if not HermesPanelClient().configured:
                await message.reply_text("⛔ سرویس تمدید موقتاً در دسترس نیست؛ بعداً دوباره تلاش کنید.")
                return
            try:
                remote_payload = await HermesPanelClient().get_user(username)
                remote_user = extract_user_data(remote_payload)
                if not remote_user or not remote_user.get("username"):
                    await message.reply_text("❌ این اشتراک در حال حاضر قابل تمدید نیست.")
                    return
            except Exception as exc:
                print(f"Renewal pre-check failed for user {user_id}: {exc}")
                await message.reply_text("⚠️ امکان بررسی اشتراک وجود ندارد. لطفاً کمی بعد دوباره تلاش کنید.")
                return

            services = [s for s in get_services(True) if int(s.get("volume_gb") or 0) >= 10]
            if not services:
                await message.reply_text("⛔ در حال حاضر بسته‌ای برای تمدید موجود نیست.")
                return

            services_map = {
                f"📦 {s['name']} | {s['volume_gb']}GB": s["id"]
                for s in services
            }
            user_states[user_id] = {
                "step": "pick_service",
                "order_type": "renew",
                "username": username,
                "subscription_id": sub["id"],
                "services_map": services_map,
                "discount": _partner_discount_percent(user_id)
            }
            await message.reply_text(
                f"✅ اشتراک انتخاب‌شده: @{username}\n\n"
                "📦 حجم موردنظر برای تمدید را انتخاب کنید یا حجم دلخواه را بزنید:",
                reply_markup=services_reply_keyboard(services, include_custom=True)
            )
            return

        # انتخاب اشتراک برای مشاهده
        if state and state.get("step") == "pick_sub":

            sub_map = state.get("sub_map") or {}

            if text not in sub_map:

                await message.reply_text(
                    "یکی از اشتراک‌های لیست را انتخاب کنید."
                )

                return

            sub = get_subscription(sub_map[text])

            user_states.pop(user_id, None)

            if not sub:

                await message.reply_text(
                    "❌ اشتراک پیدا نشد.",
                    reply_markup=_menu(config, user_id)
                )

                return

            live_text, live_url, live_error = await _live_subscription_details(sub)
            if live_error:
                text_out = (
                    f"📦 {html.escape(str(sub['service_name']))}\n"
                    f"👤 <code>{html.escape(str(sub['username']))}</code>\n"
                    f"⚠️ دریافت وضعیت اشتراک ناموفق بود: {html.escape(live_error)}"
                )
            else:
                text_out = live_text
            url = live_url or sub.get('subscription_url')
            await message.reply_text(
                text_out,
                reply_markup=_subscription_delivery_keyboard(sub["id"], url, include_delete=True),
                parse_mode=enums.ParseMode.HTML
            )


        if state and state.get("step") == "renew_username":
            user_states.pop(user_id, None)
            await message.reply_text(
                "برای تمدید، از منوی اصلی گزینه «🔄 تمدید» را بزنید و اشتراک قبلی خود را انتخاب کنید.",
                reply_markup=_menu(config, user_id)
            )
            return

        if state and state.get("step") == "wallet_amount":
            try:
                amount = int(text.replace(",", "").replace("٬", "").replace("تومان", "").strip())
                if amount <= 0:
                    raise ValueError
            except ValueError:
                await message.reply_text(
                    "❌ مبلغ معتبر نیست. مبلغ کامل را به تومان وارد کنید؛ "
                    "مثلاً برای ۴۵۰ هزار تومان عدد ۴۵۰۰۰۰ را بنویسید (نه ۴۵۰):"
                )
                return
            bonus_percent = _wallet_bonus_percent(user_id)
            bonus = amount * bonus_percent // 100
            user_states[user_id] = {
                "step": "wallet_amount_confirm",
                "amount": amount,
            }
            bonus_line = (
                f"🎁 هدیه احتمالی ({bonus_percent}٪): <b>{format_price(bonus)} تومان</b>"
                if bonus_percent > 0
                else "🎁 هدیه شارژ: برای این حساب اعمال نمی‌شود."
            )
            await message.reply_text(
                "🔎 <b>تأیید مبلغ شارژ کیف پول</b>\n\n"
                f"💵 مبلغی که وارد کرده‌اید: <b>{format_price(amount)} تومان</b>\n"
                f"{bonus_line}\n"
                f"💰 مجموع اعتبار پس از تأیید پرداخت: <b>{format_price(amount + bonus)} تومان</b>\n\n"
                "لطفاً مبلغ را با دقت بررسی کنید.\n"
                "مثلاً ۴۵۰٬۰۰۰ تومان را باید به‌شکل <code>450000</code> وارد کنید؛ "
                "<code>450</code> یعنی فقط چهارصد و پنجاه تومان.\n\n"
                "اگر مبلغ درست است، تأیید کنید؛ در غیر این صورت اصلاح مبلغ را بزنید.",
                parse_mode=enums.ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("✅ تأیید مبلغ و ادامه", callback_data="wallet_topup_confirm")],
                    [InlineKeyboardButton("✏️ اصلاح مبلغ", callback_data="wallet_topup_edit")],
                    [InlineKeyboardButton("❌ لغو", callback_data="user_home")],
                ])
            )
            return

        # دریافت حجم دلخواه؛ حداقل ۱۰ گیگابایت
        if state and state.get("step") == "custom_volume":
            try:
                volume_gb = int(text.replace(",", "").replace("٬", "").strip())
                if volume_gb < 10 or volume_gb > 100000:
                    raise ValueError
            except ValueError:
                await message.reply_text("❌ حجم باید عدد صحیح و بین ۱۰ تا ۱۰۰٬۰۰۰ گیگابایت باشد.")
                return
            unit_price = int(get_setting("price_per_gb", "7000") or 7000)
            if unit_price <= 0:
                await message.reply_text("⛔ قیمت هر گیگ توسط مدیریت تنظیم نشده است.")
                return
            total = volume_gb * unit_price
            service = {"id": None, "name": f"حجم دلخواه {volume_gb}GB", "volume_gb": volume_gb, "price": total}
            if is_affiliate_limited_customer(user_id):
                state.pop("coupon", None)
                state["discount"] = 0
            partner_percent = _partner_discount_percent(user_id)
            if partner_percent:
                state["discount"] = max(int(state.get("discount", 0) or 0), partner_percent)
            state.update({"volume_gb": volume_gb, "unit_price": unit_price, "total_price": total, "service_name": service["name"]})
            state["step"] = "confirm" if state.get("order_type") == "renew" else "username"
            user_states[user_id] = state
            if state.get("order_type") == "renew":
                discount = int(state.get("discount", 0))
                _, final_price = calc(total, discount)
                state["quoted_final_price"] = int(final_price)
                user_states[user_id] = state
                await message.reply_text(order_text(service, state.get("username"), discount, final_price, "renew", coupon=state.get("coupon")), reply_markup=confirm_order_keyboard())
            else:
                discount = int(state.get("discount", 0) or 0)
                discount = max(discount, _partner_discount_percent(user_id))
                coupon = state.get("coupon")
                if coupon:
                    coupon_obj = get_coupon(coupon)
                    if coupon_obj:
                        discount = max(discount, int(coupon_obj["percent"]))
                    else:
                        coupon = None
                        state.pop("coupon", None)
                state["discount"] = discount
                state["coupon"] = coupon
                price_lines = custom_volume_quote_lines(
                    volume_gb, unit_price, discount
                )
                user_states[user_id] = state
                await message.reply_text(
                    "\n".join(price_lines) + "\n\n👤 حالا نام کاربری دلخواه خود را ارسال کنید (بدون @):",
                    reply_markup=payment_reply_keyboard(admin(user_id, config))
                )
            return

        # انتخاب آموزش
        if state and state.get("step") == "pick_tutorial":

            tut_map = state.get("tut_map") or {}

            if text not in tut_map:

                await message.reply_text(
                    "یکی از آموزش‌های لیست را انتخاب کنید."
                )

                return

            item = get_tutorial(tut_map[text])
            user_states.pop(user_id, None)

            if not item or not item.get("active"):

                await message.reply_text(
                    "❌ این آموزش فعال نیست.",
                    reply_markup=_menu(config, user_id)
                )

                return

            body = (item.get("body_text") or "").strip()

            if body:
                await message.reply_text(
                    f"{item['title']}\n\n{body}",
                    reply_markup=_menu(config, user_id)
                )
            else:
                await message.reply_text(
                    item["title"],
                    reply_markup=_menu(config, user_id)
                )

            if item.get("file_id"):
                try:
                    await client.send_document(
                        user_id,
                        item["file_id"],
                        caption="📎 فایل نصب / برنامه"
                    )
                except Exception as e:
                    print(f"Tutorial file error: {e}")

            if item.get("video_file_id"):
                try:
                    await client.send_video(
                        user_id,
                        item["video_file_id"],
                        caption="🎬 ویدیو آموزشی"
                    )
                except Exception:
                    try:
                        await client.send_document(
                            user_id,
                            item["video_file_id"],
                            caption="🎬 ویدیو آموزشی"
                        )
                    except Exception as e:
                        print(f"Tutorial video error: {e}")

            return

        # تأیید سفارش از کیبورد پایین
        if state and state.get("step") == "confirm":

            if text == "✅ تأیید سفارش":

                service = (
                    {"id": None, "name": state.get("service_name"), "volume_gb": int(state.get("volume_gb") or 0), "price": int(state.get("total_price") or 0)}
                    if state.get("volume_gb") else get_service(state.get("service_id"))
                )

                if not service:

                    await message.reply_text(
                        "❌ سرویس پیدا نشد.",
                        reply_markup=_menu(config, user_id)
                    )

                    user_states.pop(user_id, None)
                    return

                discount = _partner_discount_percent(user_id)
                coupon = state.get("coupon")
                if coupon:
                    coupon_obj = get_coupon(coupon)
                    if not coupon_obj:
                        coupon = None
                    else:
                        discount = max(discount, int(coupon_obj["percent"]))

                _, final_price = calc(
                    service["price"],
                    discount
                )

                try:
                    order_id = create_order(
                        user_id=user_id,
                        service_id=service["id"],
                        service_name=service["name"],
                        order_type=state.get("order_type", "buy"),
                        username=state["username"],
                        original_price=service["price"],
                        discount_percent=discount,
                        final_price=final_price,
                        coupon=coupon,
                        volume_gb=state.get("volume_gb") or service.get("volume_gb")
                    )
                except ValueError as e:
                    await message.reply_text(f"⛔ {e}")
                    return

                user_states[user_id] = {
                    "step": "waiting_receipt",
                    "order_id": order_id
                }
                _remember_receipt_target(user_id, order_id)

                await message.reply_text(
                    order_created(
                        order_id,
                        state.get("order_type", "buy")
                    ),
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton(
                            f"📸 ارسال رسید سفارش #{order_id}",
                            callback_data=f"receipt_order_{order_id}"
                        )
                    ]])
                )

                await message.reply_text(
                    payment(
                        config.get("payment_card", "YOUR_CARD"),
                        config.get("payment_name", "CARD_OWNER")
                    ),
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=payment_reply_keyboard(
                        admin(user_id, config)
                    )
                )

                return

            await message.reply_text(
                "لطفاً از دکمه‌های زیر پیام سفارش استفاده کنید."
            )

            return

        if state and state.get("step") == "coupon":

            if is_affiliate_limited_customer(user_id):
                user_states.pop(user_id, None)
                await message.reply_text(
                    "⛔ برای حساب‌هایی که از طریق لینک همکاری در فروش معرفی شده‌اند، تخفیف یا کد تخفیف اعمال نمی‌شود."
                )
                return

            code = text.upper()

            coupon = get_coupon(code)

            if not coupon:
                await message.reply_text(
                    "❌ کد تخفیف معتبر نیست."
                )
                return

            if (
                coupon["max_uses"] > 0
                and coupon["used_count"] >= coupon["max_uses"]
            ):
                await message.reply_text(
                    "❌ ظرفیت استفاده از این کد تمام شده."
                )
                return

            user_states[user_id] = {
                "step": "coupon_saved",
                "coupon": code,
                "discount": coupon["percent"]
            }

            await message.reply_text(
                f"✅ کد تخفیف ثبت شد.\n\n"
                f"🎟️ تخفیف: {coupon['percent']}%\n\n"
                "حالا از «🛒 خرید سرویس» استفاده کنید."
            )

            return

        if state and state.get("step") == "username":

            base_username = normalize_username(text).lower()

            if not valid_username(base_username) or len(base_username) < 6 or len(base_username) > 30:
                await message.reply_text(
                    "❌ نام کاربری نامعتبر است.\n\n"
                    "فقط حروف انگلیسی، عدد و _ مجاز است و نام باید بین ۶ تا ۳۰ کاراکتر باشد."
                )
                return

            hermes_panel = HermesPanelClient()
            if not hermes_panel.configured:
                await message.reply_text(
                    "❌ اتصال سرویس تنظیم نشده است؛ فعلاً امکان ثبت نام کاربری و خرید وجود ندارد."
                )
                return

            try:
                # Keep the exact name when available; only if occupied, try
                # randomized two-digit suffixes (00-99).
                username = await find_available_username(hermes_panel, base_username)
            except HermesPanelError as exc:
                print(f"HermesPanel username availability check failed: {exc}")
                error_text = str(exc).casefold()
                if "تمام پسوندهای دورقمی" in error_text:
                    await message.reply_text(
                        "⚠️ این نام کاربری قبلاً استفاده شده و تمام حالت‌های افزودن دو رقم هم اشغال هستند. لطفاً نام دیگری انتخاب کنید."
                    )
                else:
                    await message.reply_text(
                        "⚠️ امکان بررسی یکتابودن نام کاربری در سرویس وجود ندارد. کمی بعد دوباره تلاش کنید."
                    )
                return
            except Exception as exc:
                print(f"HermesPanel username availability check failed: {exc}")
                await message.reply_text(
                    "⚠️ ارتباط با سرویس برای بررسی نام کاربری برقرار نشد. کمی بعد دوباره تلاش کنید."
                )
                return

            state["username"] = username
            state["step"] = "confirm"

            service = (
                {"id": None, "name": state.get("service_name"), "volume_gb": int(state.get("volume_gb") or 0), "price": int(state.get("total_price") or 0)}
                if state.get("volume_gb") else get_service(state.get("service_id"))
            )

            discount = state.get(
                "discount",
                0
            )

            _, final_price = calc(
                service["price"],
                discount
            )
            state["quoted_final_price"] = int(final_price)
            user_states[user_id] = state

            await message.reply_text(
                order_text(
                    service,
                    username,
                    discount,
                    final_price,
                    coupon=state.get("coupon")
                ),
                reply_markup=confirm_order_keyboard()
            )

            return

        await message.reply_text(
            "لطفاً از دکمه‌های منوی پایین استفاده کنید.",
            reply_markup=_menu(config, user_id)
        )

    @app.on_callback_query(
        filters.regex(r"^service_\d+$")
    )
    async def service_selected(client, query):

        user_id = query.from_user.id

        service_id = int(
            query.data.split("_")[1]
        )

        if not config.get("buy_enabled", True):
            await query.answer("⛔ گزینه خرید سرویس فعلاً غیرفعال است.", show_alert=True)
            return
        if not config.get("purchase_open", True):
            await query.answer("⛔ فروش فعلاً بسته است.", show_alert=True)
            return

        service = get_service(service_id)

        if not service or not service["active"]:
            await query.answer(
                "❌ این سرویس فعال نیست.",
                show_alert=True
            )
            return

        partner_discount = _partner_discount_percent(user_id)
        user_states[user_id] = {
            "step": "username",
            "service_id": service_id,
            "discount": partner_discount
        }

        await query.message.reply_text(
            f"📦 سرویس انتخاب شد: {service['name']}\n"
            f"💾 حجم: {service['volume_gb']}GB\n"
            f"💰 قیمت: {format_price(calc(service['price'], partner_discount)[1])} تومان" + (f"\n🤝 تخفیف همکار: {partner_discount}٪" if partner_discount else "") + "\n"

            "👤 حالا نام کاربری دلخواه خود را ارسال کنید:"
        )

        await query.answer()

    @app.on_callback_query(
        filters.regex("^confirm_wallet_order$")
    )
    @serialize_user_order_action(lambda client, query: query.from_user.id)
    async def confirm_wallet_order(client, query):
        user_id = query.from_user.id
        state = user_states.get(user_id)
        if not state or state.get("step") != "confirm":
            await query.answer("سفارش منقضی شده است.", show_alert=True)
            return
        order_type = state.get("order_type", "buy")
        visibility_key = "renew_enabled" if order_type == "renew" else "buy_enabled"
        gate_key = "renew_open" if order_type == "renew" else "purchase_open"
        if not config.get(visibility_key, True) or not config.get(gate_key, True):
            await query.answer("ثبت سفارش از این نوع فعلاً غیرفعال یا بسته است.", show_alert=True)
            return
        await _finish_wallet_order(client, query, user_id, state, order_type, config)

    @app.on_callback_query(
        filters.regex("^confirm_order$")
    )
    @serialize_user_order_action(lambda client, query: query.from_user.id)
    async def confirm_order(client, query):

        user_id = query.from_user.id

        state = user_states.get(user_id)

        if not state or state.get("step") != "confirm":
            await query.answer(
                "❌ سفارش منقضی شده.",
                show_alert=True
            )
            return

        order_type = state.get("order_type", "buy")
        visibility_key = "renew_enabled" if order_type == "renew" else "buy_enabled"
        if not config.get(visibility_key, True):
            await query.answer("⛔ ثبت این نوع سفارش فعلاً غیرفعال است.", show_alert=True)
            return

        gate_key = "renew_open" if order_type == "renew" else "purchase_open"
        if not config.get(gate_key, True):
            await query.answer(
                "⛔ ثبت سفارش از این نوع فعلاً بسته است.",
                show_alert=True
            )
            return

        service = (
            {
                "id": None,
                "name": state.get("service_name"),
                "volume_gb": int(state.get("volume_gb") or 0),
                "price": int(state.get("total_price") or 0),
            }
            if state.get("volume_gb")
            else get_service(state.get("service_id"))
        )

        if not service or (service.get("id") and not service.get("active")):
            await query.answer(
                "❌ سرویس پیدا نشد یا غیرفعال شده است.",
                show_alert=True
            )
            return

        # The current partner status/rate is authoritative at confirmation.
        discount = _partner_discount_percent(user_id)
        coupon = state.get("coupon")
        if coupon:
            coupon_obj = get_coupon(coupon)
            if not coupon_obj:
                coupon = None
            else:
                discount = max(discount, int(coupon_obj["percent"]))

        _, final_price = calc(
            service["price"],
            discount
        )

        if coupon:
            coupon_obj = get_coupon(coupon)

            if not coupon_obj:
                discount = _partner_discount_percent(user_id)
                coupon = None
            else:
                discount = max(discount, int(coupon_obj["percent"]))

        _, final_price = calc(service["price"], discount)
        if await _reconfirm_if_price_changed(
            query, user_id, state, service, discount, final_price, order_type, coupon
        ):
            return

        order_id = None
        try:
            order_id = create_order(
                user_id=user_id,
                service_id=service["id"],
                service_name=service["name"],
                order_type=order_type,
                username=state["username"],
                original_price=service["price"],
                discount_percent=discount,
                final_price=final_price,
                coupon=coupon,
                volume_gb=service["volume_gb"]
            )
        except ValueError as e:
            await query.answer(str(e), show_alert=True)
            return
        except Exception as exc:
            print(f"Card order creation failed for user {user_id}: {exc}")
            await query.answer(
                "ثبت سفارش با خطا روبه‌رو شد؛ هنوز رسیدی برای این سفارش دریافت نشده است. دوباره تلاش کنید.",
                show_alert=True
            )
            return

        user_states[user_id] = {
            "step": "waiting_receipt",
            "order_id": order_id
        }
        _remember_receipt_target(user_id, order_id)

        await query.message.edit_text(
            order_created(order_id, order_type),
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    f"📸 ارسال رسید سفارش #{order_id}",
                    callback_data=f"receipt_order_{order_id}"
                )
            ]])
        )

        order = get_order(order_id)
        payable = int(order.get("final_price", final_price)) if order else int(final_price)
        await query.message.reply_text(
            f"💰 مبلغ قابل پرداخت: {format_price(payable)} تومان\n\n"
            + payment(
                config.get("payment_card", "YOUR_CARD"),
                config.get("payment_name", "CARD_OWNER")
            ),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=payment_reply_keyboard(admin(user_id, config))
        )

        await query.answer()

    @app.on_callback_query(
        filters.regex("^payment_info$")
    )
    async def payment_info(client, query):

        await query.message.reply_text(
            payment(
                config.get("payment_card", "YOUR_CARD"),
                config.get("payment_name", "CARD_OWNER")
            ),
            parse_mode=enums.ParseMode.HTML
        )

        await query.answer()

    @app.on_message(
        filters.private & filters.photo
    )
    async def receipt_handler(client, message):

        user_id = message.from_user.id

        state = user_states.get(user_id)

        invoice_target = invoice_receipt_targets.get(user_id) or {}
        invoice_id = invoice_target.get("invoice_id")
        if invoice_id:
            invoice = get_invoice(invoice_id)
            if not invoice or invoice["user_id"] != user_id or invoice["status"] != "pending":
                await message.reply_text("این فاکتور معتبر یا در انتظار پرداخت نیست.")
                return
            stored = await store_media_message(message)
            receipt_id = stored.get("file_id") if stored and stored.get("file_id") else message.photo.file_id
            if not set_invoice_receipt(
                invoice_id, receipt_id, message.photo.file_unique_id
            ):
                await message.reply_text("⛔ این رسید قبلاً در ربات ثبت شده یا فاکتور دیگر در انتظار پرداخت نیست. برای هر پرداخت باید رسید مستقل ارسال کنید.")
                return
            invoice_receipt_targets.pop(user_id, None)
            if not invoice.get("approval_required", 1):
                if mark_invoice_paid(invoice_id):
                    try:
                        await message.reply_text(
                            f"✅ رسید فاکتور #{invoice_id} ثبت شد و پرداخت به‌صورت خودکار تأیید شد.",
                            reply_markup=_menu(config, user_id)
                        )
                    except Exception:
                        pass
                else:
                    await message.reply_text("ثبت پرداخت انجام نشد؛ لطفاً با پشتیبانی تماس بگیرید.")
                return

            notified = False
            invoice_remaining = max(
                0,
                int(invoice["total_amount"]) - int(invoice.get("paid_amount") or 0)
            )
            # Include the customer's Telegram identity; a numeric ID alone is
            # not enough for an administrator to identify the payer.
            telegram_user = message.from_user
            customer_name = " ".join(
                part for part in (
                    getattr(telegram_user, "first_name", None),
                    getattr(telegram_user, "last_name", None),
                ) if part
            ).strip() or "نام ثبت نشده"
            customer_username = getattr(telegram_user, "username", None)
            customer_line = (
                f'👤 مشتری: <a href="tg://user?id={user_id}">{html.escape(customer_name)}</a>\n'
                + (f"🔗 نام کاربری: @{html.escape(customer_username)}\n" if customer_username else "")
                + f"🆔 شناسه: <code>{user_id}</code>"
            )
            invoice_heading = (
                "💰 درخواست شارژ کیف پول"
                if invoice.get("invoice_type") == "wallet_topup"
                else "🧾 رسید فاکتور پرداختی"
            )
            for admin_id in _admin_recipient_ids(config):
                try:
                    await client.send_photo(
                        admin_id, message.photo.file_id,
                        caption=(
                            f"{invoice_heading} #{invoice_id}\n"
                            f"{customer_line}\n"
                            f"💵 مبلغ کل فاکتور: {format_price(invoice['total_amount'])} تومان\n"
                            f"💳 پرداخت قبلی: {format_price(invoice.get('paid_amount') or 0)} تومان\n"
                            f"📌 مانده قابل پرداخت: {format_price(invoice_remaining)} تومان"
                        ),
                        parse_mode=enums.ParseMode.HTML,
                        reply_markup=InlineKeyboardMarkup([
                            [InlineKeyboardButton("✅ تأیید پرداخت کامل", callback_data=f"admin_invoice_approve_{invoice_id}_{payment_receipt_token(receipt_id)}")],
                            [InlineKeyboardButton("💳 ثبت پرداخت جزئی", callback_data=f"admin_invoice_partial_{invoice_id}_{payment_receipt_token(receipt_id)}")],
                            [InlineKeyboardButton("❌ رد رسید و درخواست ارسال مجدد", callback_data=f"admin_invoice_reject_{invoice_id}_{payment_receipt_token(receipt_id)}")]
                        ])
                    )
                    notified = True
                except Exception as e:
                    print(f"Invoice receipt notify error: {e}")
            await message.reply_text(
                "رسید فاکتور دریافت شد و برای مدیریت ارسال شد." if notified
                else "رسید ثبت شد، اما ارسال اعلان به مدیریت ناموفق بود؛ لطفاً به پشتیبانی اطلاع دهید.",
                reply_markup=_menu(config, user_id)
            )
            return

        target = receipt_targets.get(user_id) or {}
        order_id = target.get("order_id")

        # If only one order is awaiting a receipt, safely select it. If several
        # are open, require the customer to tap that order's own receipt button.
        if not order_id:
            waiting_orders = [
                item for item in get_user_orders(user_id)
                if item.get("status") == "pending"
                and not str(item.get("receipt_file_id") or "").strip()
            ]
            if len(waiting_orders) == 1:
                order_id = waiting_orders[0]["id"]
                receipt_targets[user_id] = {"order_id": order_id}
            elif len(waiting_orders) > 1:
                rows = [[InlineKeyboardButton(
                    f"📸 رسید سفارش #{item['id']} — {item['service_name']}",
                    callback_data=f"receipt_order_{item['id']}"
                )] for item in waiting_orders[:20]]
                await message.reply_text(
                    "برای جلوگیری از ثبت رسید روی سفارش اشتباه، سفارش مربوطه را انتخاب کنید:",
                    reply_markup=InlineKeyboardMarkup(rows)
                )
                return

        if not order_id:
            await message.reply_text("❌ سفارش در انتظاری برای این رسید پیدا نشد.")
            return

        order = get_order(order_id)

        if (not order or order.get("user_id") != user_id
                or order["status"] != "pending"):

            receipt_targets.pop(user_id, None)
            await message.reply_text(
                "❌ این سفارش متعلق به شما نیست یا دیگر در انتظار بررسی نیست."
            )

            return

        # Keep a durable copy of the receipt in the dedicated files channel.
        stored_receipt = await store_media_message(message)
        receipt_file_id = (
            stored_receipt.get("file_id")
            if stored_receipt and stored_receipt.get("file_id")
            else message.photo.file_id
        )

        if not set_receipt(
            order_id, receipt_file_id, message.photo.file_unique_id
        ):
            await message.reply_text(
                "⛔ این رسید قبلاً در ربات ثبت شده یا سفارش دیگر در انتظار پرداخت نیست. برای هر پرداخت باید رسید مستقل ارسال کنید."
            )
            return

        receipt_targets.pop(user_id, None)
        current_state = user_states.get(user_id) or {}
        if (current_state.get("step") == "waiting_receipt"
                and current_state.get("order_id") == order_id):
            user_states.pop(user_id, None)

        for admin_id in _admin_recipient_ids(config):

            try:

                order_type = order.get(
                    "order_type",
                    "buy"
                )

                request_title = (
                    "🛒 درخواست خرید سرویس جدید"
                    if order_type == "buy"
                    else "🔄 درخواست تمدید سرویس"
                )

                request_type = (
                    "خرید جدید"
                    if order_type == "buy"
                    else "تمدید"
                )

                coupon_code = str(order.get("coupon") or "").strip()
                receipt_lines = [
                    request_title,
                    "",
                    f"📌 نوع درخواست: {request_type}",
                    f"🧾 سفارش: #{order['id']}",
                    f"👤 کاربر: <a href=\"tg://user?id={int(user_id)}\">{int(user_id)}</a>",
                    f"📦 سرویس: {html.escape(str(order.get('service_name') or '—'))}",
                    f"👤 نام کاربری سرویس: <code>{html.escape(str(order.get('username') or '—'))}</code>",
                ]
                if coupon_code:
                    receipt_lines.extend([
                        f"🎟️ کد تخفیف: <code>{html.escape(coupon_code)}</code>",
                        f"قیمت قبل از تخفیف: {format_price(order['original_price'])} تومان",
                        f"تخفیف: {int(order.get('discount_percent') or 0)}٪",
                        f"💰 مبلغ پس از تخفیف: {format_price(order['final_price'])} تومان",
                    ])
                else:
                    receipt_lines.append(
                        f"💰 مبلغ پرداختی: {format_price(order['final_price'])} تومان"
                    )
                receipt_lines.extend([
                    f"🔵 وضعیت: {_order_status_label(order.get('status'))}",
                    f"📅 تاریخ: {format_jalpanel_datetime(order.get('created_at'))}",
                ])

                await client.send_photo(
                    admin_id,
                    message.photo.file_id,
                    caption="\n".join(receipt_lines),
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup(
                        [
                            [
                                InlineKeyboardButton(
                                    "✅ تأیید پرداخت",
                                    callback_data=f"admin_approve_{order['id']}"
                                ),
                                InlineKeyboardButton(
                                    "❌ رد پرداخت",
                                    callback_data=f"admin_reject_{order['id']}"
                                )
                            ]
                        ]
                    )
                )

            except Exception as e:
                print(
                    f"Admin receipt error: {e}"
                )

        await message.reply_text(
            receipt_received(),
            reply_markup=_menu(config, user_id)
        )

    @app.on_callback_query(filters.regex(r"^receipt_order_\d+$"))
    async def select_receipt_order(client, query):
        user_id = query.from_user.id
        order_id = int(query.data.rsplit("_", 1)[1])
        order = get_order(order_id)
        if (not order or order.get("user_id") != user_id
                or order.get("status") != "pending"
                or str(order.get("receipt_file_id") or "").strip()):
            await query.answer(
                "این سفارش متعلق به شما نیست یا دیگر منتظر رسید نیست.",
                show_alert=True
            )
            return
        receipt_targets[user_id] = {"order_id": order_id}
        await query.answer("سفارش انتخاب شد.")
        await query.message.reply_text(
            f"📸 حالا عکس رسید پرداخت سفارش #{order_id} را ارسال کنید."
        )

    @app.on_callback_query(filters.regex(r"^wallet_home$"))
    async def wallet_home(client, query):
        if query.from_user.id != query.message.chat.id:
            await query.answer("این گزینه فقط برای صاحب حساب است.", show_alert=True)
            return
        await query.message.edit_text(
            _wallet_home_text(get_wallet_balance(query.from_user.id), query.from_user.id),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=_wallet_home_keyboard()
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^wallet_transactions_page_\d+$"))
    async def wallet_transactions_page(client, query):
        if query.from_user.id != query.message.chat.id:
            await query.answer("این بخش فقط برای صاحب حساب است.", show_alert=True)
            return
        offset = int(query.data.rsplit("_", 1)[1])
        entries = get_wallet_transactions(query.from_user.id, limit=9, offset=offset)
        has_more = len(entries) > 8
        visible_entries = entries[:8]
        if not visible_entries and offset > 0:
            offset = max(0, offset - 8)
            entries = get_wallet_transactions(query.from_user.id, limit=9, offset=offset)
            has_more = len(entries) > 8
            visible_entries = entries[:8]
        await query.message.edit_text(
            _wallet_transactions_text(visible_entries, offset),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=_wallet_transactions_keyboard(offset, has_more)
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^wallet_topup_start$"))
    async def wallet_topup_start(client, query):
        if query.from_user.id != query.message.chat.id:
            await query.answer("این گزینه فقط برای صاحب حساب است.", show_alert=True)
            return
        user_states[query.from_user.id] = {"step": "wallet_amount"}
        await query.message.reply_text("💳 مبلغ موردنظر برای شارژ کیف پول را به تومان وارد کنید:")
        await query.answer()

    @app.on_callback_query(filters.regex("^wallet_topup_(confirm|edit)$"))
    async def wallet_topup_confirm(client, query):
        if query.from_user.id != query.message.chat.id:
            await query.answer("این گزینه فقط برای صاحب حساب است.", show_alert=True)
            return
        user_id = query.from_user.id
        state = user_states.get(user_id) or {}
        if state.get("step") != "wallet_amount_confirm":
            await query.answer("درخواست شارژ منقضی شده است؛ دوباره شروع کنید.", show_alert=True)
            return
        if query.data == "wallet_topup_edit":
            user_states[user_id] = {"step": "wallet_amount"}
            await query.message.reply_text("💳 مبلغ کامل شارژ را به تومان وارد کنید؛ مثلاً 450000 برای چهارصد و پنجاه هزار تومان:")
            await query.answer()
            return
        amount = int(state.get("amount") or 0)
        if amount <= 0:
            user_states.pop(user_id, None)
            await query.answer("مبلغ درخواست معتبر نیست؛ دوباره تلاش کنید.", show_alert=True)
            return
        try:
            invoice_id = create_wallet_topup_invoice(user_id, amount)
        except ValueError as exc:
            await query.answer(str(exc), show_alert=True)
            return
        user_states.pop(user_id, None)
        invoice_snapshot = get_invoice(invoice_id) or {}
        bonus_percent = max(0, min(100, int(invoice_snapshot.get("bonus_percent") or 0)))
        bonus = amount * bonus_percent // 100
        bonus_notice = (
            f"🎁 هدیه پس از تأیید پرداخت ({bonus_percent}٪): {format_price(bonus)} تومان\n\n"
            if bonus_percent > 0 else (
                "🎁 هدیه شارژ: برای این حساب اعمال نمی‌شود.\n\n"
                if is_affiliate_limited_customer(user_id)
                else "🎁 هدیه شارژ کیف پول در حال حاضر غیرفعال است.\n\n"
            )
        )
        await query.message.reply_text(
            f"💰 درخواست شارژ کیف پول #{invoice_id} ثبت شد.\n"
            f"مبلغ واریزی: {format_price(amount)} تومان\n"
            + bonus_notice
            + f"💳 شماره کارت: {config.get('payment_card', 'YOUR_CARD')}\n"
            + f"👤 صاحب کارت: {config.get('payment_name', 'CARD_OWNER')}\n\n"
            + "پس از واریز، دکمه زیر را بزنید و عکس رسید را ارسال کنید. "
            + "مبلغ شارژ و هدیه بعد از تأیید مدیریت به کیف پول اضافه می‌شود.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("📸 ارسال رسید شارژ", callback_data=f"invoice_pay_{invoice_id}")
            ]])
        )
        await query.answer("فاکتور شارژ ساخته شد.")

    @app.on_callback_query(filters.regex("^invoice_pay_[0-9]+$"))
    async def invoice_pay(client, query):
        invoice_id = int(query.data.split("_")[-1])
        invoice = get_invoice(invoice_id)
        if not invoice or invoice["user_id"] != query.from_user.id:
            await query.answer("این فاکتور متعلق به شما نیست.", show_alert=True)
            return
        if invoice["status"] != "pending":
            await query.answer("این فاکتور قبلاً تعیین تکلیف شده است.", show_alert=True)
            return
        if int(invoice.get("total_amount") or 0) == 0:
            if mark_invoice_paid(invoice_id):
                await query.message.reply_text("✅ فاکتور بدون مبلغ قابل پرداخت تکمیل شد.")
                await query.answer("فاکتور تکمیل شد.")
            else:
                await query.answer("تکمیل پرداخت فاکتور انجام نشد؛ با پشتیبانی تماس بگیرید.", show_alert=True)
            return
        remaining_amount = max(0, int(invoice["total_amount"]) - int(invoice.get("paid_amount") or 0))
        invoice_receipt_targets[query.from_user.id] = {"invoice_id": invoice_id}
        await query.message.reply_text(
            f"💰 مبلغ باقی‌مانده قابل پرداخت: {format_price(remaining_amount)} تومان\n"
            f"💳 شماره کارت: {config.get('payment_card', 'YOUR_CARD')}\n"
            f"👤 صاحب کارت: {config.get('payment_name', 'CARD_OWNER')}\n\n"
            "پس از پرداخت، عکس رسید همین فاکتور را ارسال کنید.\n"
            "برای پرداخت فاکتور دیگر، از بخش حساب من آن را انتخاب کنید.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("❌ لغو انتخاب این فاکتور", callback_data=f"invoice_cancel_{invoice_id}")
            ]])
        )
        await query.answer()

    @app.on_callback_query(filters.regex("^invoice_cancel_[0-9]+$"))
    async def invoice_cancel_payment(client, query):
        invoice_id = int(query.data.rsplit("_", 1)[1])
        invoice = get_invoice(invoice_id)
        if not invoice or invoice.get("user_id") != query.from_user.id:
            await query.answer("این فاکتور متعلق به شما نیست.", show_alert=True)
            return
        target = invoice_receipt_targets.get(query.from_user.id) or {}
        if target.get("invoice_id") == invoice_id:
            invoice_receipt_targets.pop(query.from_user.id, None)
        await query.answer("انتخاب پرداخت این فاکتور لغو شد.")
        await query.message.reply_text("✅ انتخاب این فاکتور لغو شد؛ فاکتورهای دیگر شما تغییری نکردند.")

    @app.on_callback_query(
        filters.regex(r"^sub_\d+$")
    )
    async def subscription_selected(client, query):

        if not config.get("subscriptions_enabled", True):
            await query.answer("⛔ بخش اشتراک‌های من فعلاً غیرفعال است.", show_alert=True)
            return

        sub_id = int(
            query.data.split("_")[1]
        )

        sub = get_subscription(sub_id)

        if not sub or sub["user_id"] != query.from_user.id:
            await query.answer(
                "❌ این اشتراک متعلق به شما نیست.",
                show_alert=True
            )
            return

        text, live_url, live_error = await _live_subscription_details(sub)
        if live_error:
            text = (
                '📦 اطلاعات اشتراک\n\n'
                f"📦 سرویس: {html.escape(str(sub.get('service_name') or 'VPN'))}\n"
                f"👤 نام کاربری: <code>{html.escape(str(sub.get('username') or ''))}</code>\n"
                f"⚠️ دریافت وضعیت اشتراک ناموفق بود: {html.escape(live_error)}"
            )
        url = live_url or sub.get('subscription_url')
        await query.message.reply_text(
            text,
            reply_markup=_subscription_delivery_keyboard(sub_id, url, include_delete=True),
            parse_mode=enums.ParseMode.HTML
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^sub_qr_\d+$"))
    async def subscription_qr(client, query):
        if not config.get("subscriptions_enabled", True):
            await query.answer("⛔ بخش اشتراک‌های من فعلاً غیرفعال است.", show_alert=True)
            return
        sub_id = int(query.data.rsplit("_", 1)[1])
        sub = get_subscription(sub_id)
        if not sub or int(sub["user_id"]) != query.from_user.id:
            await query.answer("این اشتراک متعلق به شما نیست.", show_alert=True)
            return

        await query.answer("در حال آماده‌سازی QR Code...")
        _, live_url, _ = await _live_subscription_details(sub)
        url = live_url or sub.get("subscription_url")
        if not url:
            await query.message.reply_text(
                "دریافت لینک این اشتراک ممکن نشد. لطفاً کمی بعد دوباره تلاش کنید."
            )
            return
        try:
            qr_file = subscription_qr_file(url)
            await query.message.reply_photo(
                photo=qr_file,
                caption=f"📱 QR Code اشتراک {html.escape(str(sub.get('username') or ''))}\nبرای افزودن اشتراک، این تصویر را در برنامه VPN اسکن کنید.",
                parse_mode=enums.ParseMode.HTML
            )
        except Exception as exc:
            print(f"Subscription QR generation failed for #{sub_id}: {exc}")
            await query.message.reply_text("ساخت QR Code ناموفق بود. لطفاً دوباره تلاش کنید.")

    @app.on_callback_query(
        filters.regex(r"^user_delete_sub_\d+$")
    )
    async def user_delete_subscription_prompt(client, query):
        if not config.get("subscriptions_enabled", True):
            await query.answer("⛔ بخش اشتراک‌های من فعلاً غیرفعال است.", show_alert=True)
            return
        sub_id = int(query.data.rsplit("_", 1)[1])
        sub = get_subscription(sub_id)
        if not sub or int(sub["user_id"]) != query.from_user.id:
            await query.answer("❌ این اشتراک متعلق به شما نیست.", show_alert=True)
            return

        await query.message.reply_text(
            "⚠️ مطمئنید می‌خواهید این اشتراک را از فهرست خود حذف کنید؟",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("✅ بله، حذف شود", callback_data=f"user_delete_sub_yes_{sub_id}"),
                    InlineKeyboardButton("❌ انصراف", callback_data="user_delete_sub_cancel")
                ]
            ])
        )
        await query.answer()

    @app.on_callback_query(
        filters.regex(r"^user_delete_sub_yes_\d+$")
    )
    async def user_delete_subscription_confirm(client, query):
        if not config.get("subscriptions_enabled", True):
            await query.answer("⛔ بخش اشتراک‌های من فعلاً غیرفعال است.", show_alert=True)
            return
        sub_id = int(query.data.rsplit("_", 1)[1])
        if not delete_subscription(sub_id, user_id=query.from_user.id):
            await query.answer("❌ اشتراک پیدا نشد یا قبلاً حذف شده است.", show_alert=True)
            return

        await query.message.edit_text("🗑 اشتراک از فهرست شما حذف شد.")
        await query.answer("اشتراک حذف شد.")

    @app.on_callback_query(
        filters.regex(r"^user_delete_sub_cancel$")
    )
    async def user_delete_subscription_cancel(client, query):
        await query.message.edit_text("عملیات حذف لغو شد.")
        await query.answer()

    @app.on_callback_query(
        filters.regex(r"^renew_\d+$")
    )
    async def renew_selected(client, query):

        sub_id = int(
            query.data.split("_")[1]
        )

        sub = get_subscription(sub_id)

        if not config.get("renew_enabled", True):
            await query.answer("⛔ تمدید فعلاً غیرفعال است.", show_alert=True)
            return
        if not config.get("renew_open", True):
            await query.answer("⛔ تمدید فعلاً بسته است.", show_alert=True)
            return

        if not sub or sub["user_id"] != query.from_user.id:
            await query.answer(
                "❌ اشتراک پیدا نشد.",
                show_alert=True
            )
            return

        # Legacy-provider subscriptions are not renewable through HermesPanel.
        # Confirm that the exact username still exists in HermesPanel before
        # showing either card or wallet renewal options.
        hermes_panel = HermesPanelClient()
        if not hermes_panel.configured:
            await query.answer("اتصال سرویس در دسترس نیست؛ تمدید ممکن نیست.", show_alert=True)
            return
        try:
            remote_payload = await hermes_panel.get_user(str(sub.get("username") or "").strip())
            remote_user = extract_user_data(remote_payload)
            if not remote_user or not remote_user.get("username"):
                await query.answer("این اشتراک در سرویس پیدا نشد و قابل تمدید نیست.", show_alert=True)
                return
        except HermesPanelError as exc:
            message = str(exc).lower()
            if "404" in message or "not found" in message:
                await query.answer("این اشتراک متعلق به سرویس قبلی است یا در سرویس وجود ندارد؛ تمدید آن ممکن نیست.", show_alert=True)
            else:
                await query.answer("وضعیت اشتراک در سرویس مشخص نشد؛ لطفاً بعداً دوباره تلاش کنید.", show_alert=True)
            return
        except Exception as exc:
            print(f"HermesPanel renewal pre-check failed: {exc}")
            await query.answer("ارتباط با سرویس برقرار نشد؛ تمدید فعلاً ممکن نیست.", show_alert=True)
            return

        service_name = sub["service_name"]

        services = get_services(True)

        service = next(
            (
                x for x in services
                if x["name"] == service_name
            ),
            None
        )
        custom_volume = None
        if not service:
            previous_order = get_order(sub.get("order_id")) if sub.get("order_id") else None
            previous_volume = int((previous_order or {}).get("volume_gb") or 0)
            if previous_volume >= 10:
                unit_price = int(get_setting("price_per_gb", "7000") or 7000)
                custom_volume = previous_volume
                service = {
                    "id": None,
                    "name": f"حجم دلخواه {custom_volume}GB",
                    "volume_gb": custom_volume,
                    "price": custom_volume * unit_price,
                }

        if not service:
            await query.answer(
                "❌ بسته قبلی دیگر فعال نیست و حجم آن برای تمدید قابل تشخیص نیست.",
                show_alert=True
            )
            return

        partner_discount = _partner_discount_percent(query.from_user.id)
        state = {
            "step": "renew_confirm",
            "subscription_id": sub_id,
            "service_id": service.get("id"),
            "username": sub["username"],
            "discount": partner_discount
        }
        if custom_volume:
            state.update({
                "volume_gb": custom_volume,
                "service_name": service["name"],
                "total_price": service["price"],
            })
        state["quoted_final_price"] = calc(service["price"], partner_discount)[1]
        user_states[query.from_user.id] = state

        await query.message.reply_text(
            "🔄 تمدید اشتراک\n\n"
            f"📦 سرویس: {service['name']}\n"
            f"💾 حجم: {service['volume_gb']}GB\n"
            f"👤 نام کاربری: {sub['username']}\n"
            f"💰 مبلغ: {format_price(calc(service['price'], partner_discount)[1])} تومان"
            + (f"\n🤝 تخفیف همکار: {partner_discount}٪" if partner_discount else "")
            + "\n\nبرای ادامه، روش پرداخت موردنظر را انتخاب کنید:",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "💳 پرداخت کارت‌به‌کارت",
                            callback_data="confirm_renew"
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            "💰 پرداخت با کیف پول",
                            callback_data="confirm_wallet_renew"
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            "❌ لغو",
                            callback_data="user_home"
                        )
                    ]
                ]
            )
        )

        await query.answer()

    @app.on_callback_query(
        filters.regex("^confirm_wallet_renew$")
    )
    @serialize_user_order_action(lambda client, query: query.from_user.id)
    async def confirm_wallet_renew(client, query):
        user_id = query.from_user.id
        state = user_states.get(user_id)
        if not state or state.get("step") != "renew_confirm":
            await query.answer("درخواست تمدید منقضی شده است.", show_alert=True)
            return
        if not config.get("renew_enabled", True) or not config.get("renew_open", True):
            await query.answer("تمدید فعلاً غیرفعال یا بسته است.", show_alert=True)
            return
        await _finish_wallet_order(client, query, user_id, state, "renew", config)

    @app.on_callback_query(
        filters.regex("^confirm_renew$")
    )
    @serialize_user_order_action(lambda client, query: query.from_user.id)
    async def confirm_renew(client, query):

        user_id = query.from_user.id

        state = user_states.get(user_id)

        if not state or state.get("step") != "renew_confirm":
            await query.answer(
                "❌ درخواست منقضی شده.",
                show_alert=True
            )
            return

        if not config.get("renew_enabled", True):
            await query.answer("⛔ گزینه تمدید فعلاً غیرفعال است.", show_alert=True)
            return
        if not config.get("renew_open", True):
            await query.answer("⛔ تمدید فعلاً بسته است.", show_alert=True)
            return

        service = (
            {
                "id": None,
                "name": state.get("service_name"),
                "volume_gb": int(state.get("volume_gb") or 0),
                "price": int(state.get("total_price") or 0),
            }
            if state.get("volume_gb")
            else get_service(state.get("service_id"))
        )

        if not service or (service.get("id") and not service.get("active")):
            await query.answer(
                "❌ سرویس پیدا نشد یا غیرفعال شده است.",
                show_alert=True
            )
            return

        discount = _partner_discount_percent(user_id)
        _, renew_price = calc(service["price"], discount)
        if await _reconfirm_if_price_changed(
            query, user_id, state, service, discount, renew_price, "renew", coupon=None
        ):
            return
        try:
            order_id = create_order(
                user_id=user_id,
                service_id=service["id"],
                service_name=service["name"],
                order_type="renew",
                username=state["username"],
                original_price=service["price"],
                discount_percent=discount,
                final_price=renew_price,
                coupon=None,
                volume_gb=state.get("volume_gb") or service.get("volume_gb")
            )
        except ValueError as exc:
            await query.answer(str(exc), show_alert=True)
            return
        except Exception as exc:
            print(f"Card renewal order creation failed for user {user_id}: {exc}")
            await query.answer(
                "ثبت درخواست تمدید با خطا روبه‌رو شد؛ هنوز رسیدی برای این سفارش دریافت نشده است. دوباره تلاش کنید.",
                show_alert=True
            )
            return

        user_states[user_id] = {
            "step": "waiting_receipt",
            "order_id": order_id
        }
        _remember_receipt_target(user_id, order_id)

        await query.message.reply_text(
            order_created(order_id, "renew"),
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    f"📸 ارسال رسید سفارش #{order_id}",
                    callback_data=f"receipt_order_{order_id}"
                )
            ]])
        )

        order = get_order(order_id)
        payable = int(order.get("final_price", renew_price)) if order else int(renew_price)
        await query.message.reply_text(
            f"💰 مبلغ قابل پرداخت: {format_price(payable)} تومان\n\n"
            + payment(
                config.get("payment_card", "YOUR_CARD"),
                config.get("payment_name", "CARD_OWNER")
            ),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=payment_reply_keyboard(admin(user_id, config))
        )

        await query.answer()


    @app.on_callback_query(
        filters.regex(r"^tutorial_\d+$")
    )
    async def tutorial_selected(client, query):

        tutorial_id = int(
            query.data.split("_")[1]
        )

        item = get_tutorial(tutorial_id)

        if not config.get("tutorial_enabled", True):
            await query.answer("⛔ بخش آموزش فعلاً غیرفعال است.", show_alert=True)
            return

        if not item or not item.get("active"):
            await query.answer(
                "❌ این آموزش فعال نیست.",
                show_alert=True
            )
            return

        body = (item.get("body_text") or "").strip()

        if body:
            await query.message.reply_text(
                f"{item['title']}\n\n{body}"
            )
        else:
            await query.message.reply_text(
                f"{item['title']}"
            )

        if item.get("file_id"):
            try:
                await client.send_document(
                    query.from_user.id,
                    item["file_id"],
                    caption="📎 فایل نصب / برنامه"
                )
            except Exception as e:
                print(f"Tutorial file error: {e}")

        if item.get("video_file_id"):
            try:
                await client.send_video(
                    query.from_user.id,
                    item["video_file_id"],
                    caption="🎬 ویدیو آموزشی"
                )
            except Exception:
                try:
                    await client.send_document(
                        query.from_user.id,
                        item["video_file_id"],
                        caption="🎬 ویدیو آموزشی"
                    )
                except Exception as e:
                    print(f"Tutorial video error: {e}")

        await query.answer()


    @app.on_callback_query(
        filters.regex("^user_home$")
    )
    async def user_home(client, query):

        user_states.pop(
            query.from_user.id,
            None
        )

        await query.message.reply_text(
            "🏠 منوی اصلی",
            reply_markup=_menu(config, query.from_user.id)
        )

        await query.answer()
