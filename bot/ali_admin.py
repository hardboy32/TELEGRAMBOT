import html
from datetime import datetime, timedelta, timezone

from pyrogram import filters, StopPropagation
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from bot.alihapp import AliHappClient, AliHappError, extract_user_data
from bot.helpers import admin
from bot.database import (
    search_subscriptions,
    update_subscriptions_status_by_username,
    clear_subscription_alerts_by_username,
)
from bot.state_store import PersistentStateMap


states = PersistentStateMap("ali_admin", ttl_seconds=30 * 60)
_GB = 1024 ** 3


def _users_from_response(payload):
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("users", "items", "results"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    data = payload.get("data")
    if isinstance(data, dict):
        return _users_from_response(data)
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _nodes_from_response(payload):
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("nodes", "items", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        data = payload.get("data")
        if isinstance(data, (dict, list)):
            return _nodes_from_response(data)
    return []


def _gb(value):
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return "نامشخص"
    return "نامحدود" if number <= 0 else f"{number / _GB:.2f} GB"


def _traffic(value):
    try:
        return f"{max(0, int(value or 0)) / _GB:.2f} GB"
    except (TypeError, ValueError):
        return "نامشخص"


def _date(value):
    if value in (None, "", 0, "0"):
        return "بدون تاریخ"
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            dt = datetime.fromtimestamp(int(value), tz=timezone.utc)
        else:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone().strftime("%Y/%m/%d %H:%M")
    except (ValueError, TypeError, OSError, OverflowError):
        return str(value)


def _status(value):
    return {
        "active": "فعال 🟢",
        "disabled": "متوقف 🔴",
        "on_hold": "در انتظار 🟠",
        "limited": "اتمام حجم ⚠️",
        "expired": "منقضی ⛔",
    }.get(str(value or "").lower(), str(value or "نامشخص"))


def _safe_username(value):
    username = str(value or "").strip()
    if not username or len(username) > 32 or not all(ch.isalnum() or ch in "_-" for ch in username):
        raise ValueError("نام کاربری معتبر نیست.")
    return username


def _home_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔎 جستجوی مستقیم در هرمس", callback_data="ali_admin_search")],
        [InlineKeyboardButton("👥 جستجوی مشتریان Hermes", callback_data="ali_admin_local_search")],
        [InlineKeyboardButton("📊 آمار هرمس", callback_data="ali_admin_stats")],
        [InlineKeyboardButton("🖥 وضعیت سرورها", callback_data="ali_admin_nodes")],
        [InlineKeyboardButton("👥 افزایش حجم گروهی", callback_data="ali_admin_bulk_start")],
        [InlineKeyboardButton("🧪 تست اتصال و دسترسی‌ها", callback_data="ali_admin_diagnostics")],
        [InlineKeyboardButton("🧩 بررسی تنظیمات گروه", callback_data="ali_admin_group")],
        [InlineKeyboardButton("⬅️ پنل مدیریت", callback_data="admin_home")],
    ])


def _user_keyboard(username, status):
    username = _safe_username(username)
    status = str(status or "").lower()
    rows = []
    if status == "active":
        rows.append([InlineKeyboardButton("⏸ توقف سرویس", callback_data=f"ali_admin_pause_{username}")])
    else:
        rows.append([InlineKeyboardButton("▶️ اجرای مجدد سرویس", callback_data=f"ali_admin_resume_{username}")])
    rows.extend([
        [InlineKeyboardButton("➕ افزایش حجم", callback_data=f"ali_admin_addvol_{username}")],
        [InlineKeyboardButton("📦 تعیین سقف کل حجم", callback_data=f"ali_admin_limit_{username}")],
        [InlineKeyboardButton("📅 افزایش مهلت (روز)", callback_data=f"ali_admin_days_{username}")],
        [InlineKeyboardButton("♻️ ریست مصرف", callback_data=f"ali_admin_reset_{username}")],
        [InlineKeyboardButton("⬅️ پنل هرمس", callback_data="ali_admin_home")],
    ])
    return InlineKeyboardMarkup(rows)


async def _show_user(client, query, username, *, answer=True):
    api = AliHappClient()
    payload = await api.get_user(username)
    user = extract_user_data(payload)
    if not user:
        raise AliHappError("اطلاعات کاربر در هرمس پیدا نشد.")
    limit = int(user.get("data_limit") or 0)
    used = int(user.get("used_traffic") or 0)
    remaining = max(0, limit - used) if limit > 0 else None
    text = (
        "👤 اطلاعات زنده اشتراک از هرمس\n\n"
        f"🔑 نام کاربری: <code>{html.escape(str(user.get('username') or username))}</code>\n"
        f"🔵 وضعیت: {_status(user.get('status'))}\n"
        f"📦 سقف حجم: {_gb(limit)}\n"
        f"📤 مصرف: {_traffic(used)}\n"
        f"📥 باقی‌مانده: {'نامحدود' if remaining is None else _traffic(remaining)}\n"
        f"📅 انقضا: {_date(user.get('expire'))}\n"
        f"🟢 آخرین اتصال: {_date(user.get('online_at'))}"
    )
    await query.message.edit_text(
        text,
        reply_markup=_user_keyboard(username, user.get("status")),
        parse_mode="html",
    )
    if answer:
        await query.answer()


def register(app, config):
    @app.on_callback_query(filters.regex(r"^ali_admin_home$"))
    async def ali_admin_home(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        states.pop(query.from_user.id, None)
        await query.message.edit_text("🛰️ مدیریت هرمس\n\nعملیات مدیریتی مستقیماً روی پنل هرمس انجام می‌شود.", reply_markup=_home_keyboard())
        await query.answer()

    @app.on_callback_query(filters.regex(r"^ali_admin_local_search$"))
    async def ali_admin_local_search(client, query):
        if not admin(query.from_user.id, config):
            return
        states[query.from_user.id] = {"step": "local_search"}
        await query.message.edit_text(
            "نام کاربری VPN، نام تلگرام، یوزرنیم تلگرام یا شناسه عددی مشتری را بفرستید.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("لغو", callback_data="ali_admin_home")]]),
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^ali_admin_local_\d+$"))
    async def ali_admin_local_open(client, query):
        if not admin(query.from_user.id, config):
            return
        from bot.database import get_subscription
        sub_id = int(query.data.rsplit("_", 1)[1])
        sub = get_subscription(sub_id)
        if not sub:
            await query.answer("اشتراک در Hermes پیدا نشد.", show_alert=True)
            return
        try:
            await _show_user(client, query, _safe_username(sub.get("username")))
        except Exception as exc:
            await query.answer(f"دریافت اطلاعات ناموفق بود: {str(exc)[:160]}", show_alert=True)

    @app.on_callback_query(filters.regex(r"^ali_admin_bulk_start$"))
    async def ali_admin_bulk_start(client, query):
        if not admin(query.from_user.id, config):
            return
        states[query.from_user.id] = {"step": "bulk_users"}
        await query.message.edit_text(
            "نام کاربری اکانت‌های موردنظر را بفرستید؛ هر نام در یک خط یا با کاما جدا شود.\\n"
            "فقط اکانت‌هایی که همین‌جا مشخص می‌کنید تغییر می‌کنند.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("لغو", callback_data="ali_admin_home")]]),
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^ali_admin_bulk_confirm$"))
    async def ali_admin_bulk_confirm(client, query):
        if not admin(query.from_user.id, config):
            return
        state = states.get(query.from_user.id) or {}
        usernames = state.get("usernames") or []
        amount = int(state.get("amount_gb") or 0)
        if not usernames or amount <= 0:
            await query.answer("اطلاعات عملیات گروهی ناقص است؛ دوباره شروع کنید.", show_alert=True)
            return
        await query.answer("عملیات گروهی شروع شد؛ لطفاً منتظر بمانید.")
        api = AliHappClient()
        succeeded = []
        failed = []
        for username in usernames:
            try:
                current = extract_user_data(await api.get_user(username))
                limit = int(current.get("data_limit") or 0)
                if limit <= 0:
                    raise AliHappError("سقف فعلی نامحدود یا نامشخص است.")
                await api.update_user(username, data_limit_bytes=limit + amount * _GB)
                clear_subscription_alerts_by_username(username)
                succeeded.append(username)
            except Exception as exc:
                failed.append(f"{username}: {str(exc)[:100]}")
        states.pop(query.from_user.id, None)
        report = [
            "📋 نتیجه افزایش حجم گروهی",
            f"➕ مقدار افزایش برای هر اکانت: {amount}GB",
            f"✅ موفق: {len(succeeded)}",
            f"❌ ناموفق: {len(failed)}",
        ]
        if succeeded:
            report.append("\\nاکانت‌های موفق:\\n" + "\\n".join(succeeded[:30]))
        if failed:
            report.append("\\nموارد ناموفق:\\n" + "\\n".join(failed[:15]))
        await query.message.edit_text("\\n".join(report), reply_markup=_home_keyboard())

    @app.on_callback_query(filters.regex(r"^ali_admin_search$"))
    async def ali_admin_search(client, query):
        if not admin(query.from_user.id, config):
            return
        states[query.from_user.id] = {"step": "search"}
        await query.message.edit_text("نام کاربری اشتراک را بفرستید تا اطلاعات زنده آن از هرمس دریافت شود.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("لغو", callback_data="ali_admin_home")]]))
        await query.answer()

    @app.on_callback_query(filters.regex(r"^ali_admin_stats$"))
    async def ali_admin_stats(client, query):
        if not admin(query.from_user.id, config):
            return
        await query.answer("در حال دریافت آمار...")
        try:
            api = AliHappClient()
            payload = await api.users()
            users = _users_from_response(payload)
            counts = {}
            total_used = 0
            for item in users:
                status = str(item.get("status") or "unknown").lower()
                counts[status] = counts.get(status, 0) + 1
                try:
                    total_used += int(item.get("used_traffic") or 0)
                except (TypeError, ValueError):
                    pass
            text = (
                "📊 آمار دریافتی از هرمس\n\n"
                f"👥 تعداد رکوردهای دریافتی: {len(users)}\n"
                f"🟢 فعال: {counts.get('active', 0)}\n"
                f"🔴 متوقف: {counts.get('disabled', 0)}\n"
                f"🟠 در انتظار: {counts.get('on_hold', 0)}\n"
                f"⚠️ اتمام حجم: {counts.get('limited', 0)}\n"
                f"⛔ منقضی: {counts.get('expired', 0)}\n"
                f"📤 مجموع مصرف رکوردهای دریافتی: {_traffic(total_used)}"
            )
            if isinstance(payload, dict) and payload.get("total") is not None:
                text += f"\n📚 کل رکورد اعلام‌شده توسط API: {payload['total']}"
            await query.message.edit_text(text, reply_markup=_home_keyboard())
        except Exception as exc:
            await query.message.edit_text(f"❌ دریافت آمار ناموفق بود:\n{html.escape(str(exc)[:700])}", reply_markup=_home_keyboard())

    @app.on_callback_query(filters.regex(r"^ali_admin_nodes$"))
    async def ali_admin_nodes(client, query):
        if not admin(query.from_user.id, config):
            return
        await query.answer("در حال بررسی سرورها...")
        try:
            api = AliHappClient()
            payload = await api.nodes()
            nodes = _nodes_from_response(payload)
            if not nodes:
                await query.message.edit_text(
                    "🖥 وضعیت سرورها\\n\\n"
                    "API فعلی فهرست سرورها را برنگرداند یا دسترسی این مسیر فعال نیست. "
                    "هیچ تغییری روی سرورها انجام نشد.\\n\\n"
                    f"پاسخ دریافتی: <code>{html.escape(str(payload)[:1200])}</code>",
                    reply_markup=_home_keyboard(),
                    parse_mode="html",
                )
                return
            lines = ["🖥 وضعیت سرورهای ثبت‌شده در هرمس\\n"]
            for node in nodes[:15]:
                node_id = node.get("id")
                details = node
                if node_id is not None:
                    try:
                        details = await api.get_node(node_id)
                        if isinstance(details, dict) and isinstance(details.get("data"), dict):
                            details = details["data"]
                        if not isinstance(details, dict):
                            details = node
                    except Exception:
                        details = node
                name = details.get("name") or node.get("name") or f"Node {node_id or '?'}"
                status = details.get("status") or node.get("status") or "نامشخص"
                lines.append(f"\\n🌐 <b>{html.escape(str(name))}</b>")
                lines.append(f"وضعیت: {html.escape(str(status))}")
                for label, keys in (
                    ("CPU", ("cpu", "cpu_percent", "cpu_usage")),
                    ("RAM", ("memory", "ram", "memory_percent", "ram_usage")),
                    ("آپ‌لینک", ("uplink",)),
                    ("دان‌لینک", ("downlink",)),
                ):
                    value = next((details.get(key) for key in keys if details.get(key) is not None), None)
                    if value is not None:
                        lines.append(f"{label}: {html.escape(str(value))}")
            await query.message.edit_text(
                "\\n".join(lines),
                reply_markup=_home_keyboard(),
                parse_mode="html",
            )
        except Exception as exc:
            await query.message.edit_text(
                "❌ دریافت وضعیت سرورها از API ممکن نشد.\\n\\n"
                f"{html.escape(str(exc)[:700])}",
                reply_markup=_home_keyboard(),
                parse_mode="html",
            )

    @app.on_callback_query(filters.regex(r"^ali_admin_diagnostics$"))
    async def ali_admin_diagnostics(client, query):
        if not admin(query.from_user.id, config):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return

        await query.answer("در حال آزمایش اتصال؛ لطفاً صبر کنید...")
        api = AliHappClient()
        if not api.configured:
            await query.message.edit_text(
                "🧪 نتیجه بررسی اتصال هرمس\\n\\n"
                "🔴 کلید اتصال در تنظیمات هاست پیدا نشد.\\n"
                "متغیر ALIHAPP_API_KEY باید در بخش Variables هاست تنظیم شود.",
                reply_markup=_home_keyboard(),
            )
            return

        results = []
        auth_ok = False

        def status_label(exc):
            message = str(exc)
            if "(401)" in message:
                return "کلید توسط پنل پذیرفته نشد (401)"
            if "(403)" in message:
                return "کلید معتبر است، اما این دسترسی مجاز نیست (403)"
            if "(404)" in message:
                return "مسیر یا مورد در پنل پیدا نشد (404)"
            return "ارتباط یا پاسخ ناموفق بود"

        try:
            await api.admin_info()
            auth_ok = True
            results.append("✅ اعتبارسنجی کلید: موفق")
        except Exception as exc:
            results.append("❌ بررسی کلید: " + status_label(exc))
            print(f"Hermes AliHapp diagnostics /admin failed: {exc}")

        try:
            users_payload = await api.users()
            auth_ok = True
            users = users_payload
            if isinstance(users, dict):
                users = users.get("users", users.get("items", users.get("data", [])))
            count = len(users) if isinstance(users, list) else "دریافت شد"
            results.append(f"✅ دسترسی خواندن کاربران: موفق ({count})")
        except Exception as exc:
            results.append("❌ دسترسی خواندن کاربران: " + status_label(exc))
            print(f"Hermes AliHapp diagnostics /users failed: {exc}")

        try:
            group_id = await api.get_default_group_id()
            auth_ok = True
            results.append(f"✅ گروه دسترسی alihapp: پیدا شد (شناسه {group_id})")
        except Exception as exc:
            results.append("❌ گروه دسترسی alihapp: " + status_label(exc))
            print(f"Hermes AliHapp diagnostics groups failed: {exc}")

        if auth_ok:
            results.append("")
            results.append("ℹ️ ساخت اکانت هنوز با این تست فقط از نظر اتصال و پیدا شدن گروه بررسی شده؛ برای تأیید مجوز ساخت، باید یک سفارش آزمایشی واقعی انجام شود.")
        else:
            results.append("")
            results.append("⛔ تا اصلاح کلید اتصال، سفارش جدید ثبت نکنید.")

        await query.message.edit_text(
            "🧪 نتیجه بررسی اتصال Hermes\\n\\n" + "\\n".join(results),
            reply_markup=_home_keyboard(),
        )

    @app.on_callback_query(filters.regex(r"^ali_admin_group$"))
    async def ali_admin_group(client, query):
        if not admin(query.from_user.id, config):
            return
        try:
            api = AliHappClient()
            group_id = await api.get_default_group_id()
            details = await api.request("GET", f"/group/{group_id}")
            tags = details.get("inbound_tags") or []
            text = (
                "🧩 وضعیت گروه دسترسی Hermes\n\n"
                f"نام: <code>گروه پیش‌فرض</code>\n"
                f"شناسه: <code>{group_id}</code>\n"
                f"وضعیت: {'غیرفعال' if details.get('is_disabled') else 'فعال'}\n"
                f"Inboundها: {len(tags)}\n"
                + ("\n".join(f"• <code>{html.escape(str(tag))}</code>" for tag in tags) if tags else "هیچ Inbound ثبت نشده است.")
            )
            await query.message.edit_text(text, reply_markup=_home_keyboard(), parse_mode="html")
            await query.answer()
        except Exception as exc:
            await query.answer(f"خطا: {str(exc)[:180]}", show_alert=True)

    @app.on_callback_query(filters.regex(r"^ali_admin_(pause|resume|reset)_([A-Za-z0-9_-]{1,32})$"))
    async def ali_admin_user_action(client, query):
        if not admin(query.from_user.id, config):
            return
        _, _, action, username = query.data.split("_", 3)
        try:
            api = AliHappClient()
            if action == "pause":
                await api.update_user(username, status="disabled")
                update_subscriptions_status_by_username(username, "disabled")
                message = "سرویس متوقف شد."
            elif action == "resume":
                await api.update_user(username, status="active")
                update_subscriptions_status_by_username(username, "active")
                message = "سرویس دوباره فعال شد."
            else:
                await api.reset_user(username)
                clear_subscription_alerts_by_username(username)
                message = "مصرف سرویس ریست شد."
            await _show_user(client, query, username, answer=False)
            await query.answer(message, show_alert=True)
        except Exception as exc:
            await query.answer(f"عملیات انجام نشد: {str(exc)[:160]}", show_alert=True)

    @app.on_callback_query(filters.regex(r"^ali_admin_(addvol|limit|days)_([A-Za-z0-9_-]{1,32})$"))
    async def ali_admin_user_edit_prompt(client, query):
        if not admin(query.from_user.id, config):
            return
        _, _, action, username = query.data.split("_", 3)
        labels = {
            "addvol": "چند گیگابایت به سقف فعلی اضافه شود؟ فقط عدد مثبت بفرستید.",
            "limit": "سقف کل جدید را برحسب گیگابایت بفرستید. این مقدار جایگزین سقف فعلی می‌شود.",
            "days": "چند روز به تاریخ انقضای فعلی اضافه شود؟ فقط عدد مثبت بفرستید.",
        }
        states[query.from_user.id] = {"step": action, "username": username}
        await query.message.edit_text(labels[action], reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("لغو", callback_data="ali_admin_home")]]))
        await query.answer()

    @app.on_message(filters.private & filters.text, group=-2)
    async def ali_admin_text(client, message):
        user_id = message.from_user.id
        if not admin(user_id, config):
            return
        state = states.get(user_id)
        if not state:
            return
        text = message.text.strip()
        if text in ("/cancel", "لغو"):
            states.pop(user_id, None)
            await message.reply_text("عملیات لغو شد.", reply_markup=_home_keyboard())
            raise StopPropagation
        step = state.get("step")
        if step == "bulk_users":
            raw_names = text.replace(",", "\\n").splitlines()
            usernames = []
            invalid = []
            for raw_name in raw_names:
                raw_name = raw_name.strip()
                if not raw_name:
                    continue
                try:
                    candidate = _safe_username(raw_name)
                    if candidate not in usernames:
                        usernames.append(candidate)
                except ValueError:
                    invalid.append(raw_name)
            if not usernames or len(usernames) > 30:
                await message.reply_text("حداقل یک نام کاربری معتبر و حداکثر ۳۰ اکانت بفرستید. دوباره تلاش کنید یا /cancel را بزنید.")
                raise StopPropagation
            states[user_id] = {"step": "bulk_amount", "usernames": usernames}
            warning = f"\\nموارد نامعتبر نادیده گرفته شدند: {len(invalid)}" if invalid else ""
            await message.reply_text(
                f"تعداد اکانت‌های انتخاب‌شده: {len(usernames)}{warning}\\nحالا چند گیگابایت به سقف هر اکانت اضافه شود؟",
            )
            raise StopPropagation

        if step == "bulk_amount":
            try:
                amount = int(text)
                if amount <= 0 or amount > 10000:
                    raise ValueError
            except ValueError:
                await message.reply_text("مقدار باید عدد صحیح بین ۱ تا ۱۰۰۰۰ گیگابایت باشد.")
                raise StopPropagation
            usernames = state.get("usernames") or []
            state["amount_gb"] = amount
            state["step"] = "bulk_confirm"
            states[user_id] = state
            await message.reply_text(
                "⚠️ تأیید عملیات گروهی\\n\\n"
                f"تعداد اکانت‌ها: {len(usernames)}\\n"
                f"افزایش حجم برای هر اکانت: {amount}GB\\n"
                f"مجموع افزایش در صورت موفقیت همه: {amount * len(usernames)}GB\\n\\n"
                "برای اجرا، تأیید کنید.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("✅ تأیید افزایش حجم", callback_data="ali_admin_bulk_confirm")],
                    [InlineKeyboardButton("❌ لغو", callback_data="ali_admin_home")],
                ]),
            )
            raise StopPropagation

        if step == "local_search":
            matches = search_subscriptions(text, limit=20)
            states.pop(user_id, None)
            if not matches:
                await message.reply_text("مشتری یا اشتراکی با این مشخصات پیدا نشد.", reply_markup=_home_keyboard())
                raise StopPropagation
            rows = []
            for item in matches:
                name = item.get("first_name") or item.get("telegram_username") or str(item.get("user_id"))
                title = f"{item.get('service_name') or 'VPN'} | {item.get('username') or 'بدون نام'} | {name}"
                rows.append([InlineKeyboardButton(title[:60], callback_data=f"ali_admin_local_{item['id']}")])
            rows.append([InlineKeyboardButton("⬅️ پنل هرمس", callback_data="ali_admin_home")])
            await message.reply_text(
                f"نتیجه جستجو: {len(matches)} اشتراک\nبرای مشاهده اطلاعات زنده از هرمس انتخاب کنید.",
                reply_markup=InlineKeyboardMarkup(rows),
            )
            raise StopPropagation

        if step == "search":
            try:
                username = _safe_username(text)
                payload = await AliHappClient().get_user(username)
                user = extract_user_data(payload)
                if not user:
                    raise AliHappError("کاربر پیدا نشد.")
                states.pop(user_id, None)
                limit = int(user.get("data_limit") or 0)
                used = int(user.get("used_traffic") or 0)
                remaining = max(0, limit - used) if limit > 0 else None
                summary = (
                    "👤 اطلاعات زنده اشتراک\n\n"
                    f"🔑 نام کاربری: <code>{html.escape(str(user.get('username') or username))}</code>\n"
                    f"🔵 وضعیت: {_status(user.get('status'))}\n"
                    f"📦 سقف حجم: {_gb(limit)}\n"
                    f"📤 مصرف: {_traffic(used)}\n"
                    f"📥 باقی‌مانده: {'نامحدود' if remaining is None else _traffic(remaining)}\n"
                    f"📅 انقضا: {_date(user.get('expire'))}"
                )
                await message.reply_text(summary, reply_markup=_user_keyboard(username, user.get("status")), parse_mode="html")
            except Exception as exc:
                await message.reply_text(f"❌ {html.escape(str(exc)[:500])}\nنام کاربری را دوباره بفرستید یا /cancel را بزنید.")
            raise StopPropagation

        try:
            amount = int(text)
            if amount <= 0:
                raise ValueError
            username = _safe_username(state.get("username"))
            api = AliHappClient()
            current = extract_user_data(await api.get_user(username))
            if step == "addvol":
                current_limit = int(current.get("data_limit") or 0)
                if current_limit <= 0:
                    raise AliHappError("سقف فعلی نامحدود یا نامشخص است؛ افزایش خودکار ممکن نیست.")
                await api.update_user(username, data_limit_bytes=current_limit + amount * _GB)
                clear_subscription_alerts_by_username(username)
                result = f"{amount} گیگابایت به سقف فعلی اضافه شد."
            elif step == "limit":
                await api.update_user(username, volume_gb=amount)
                clear_subscription_alerts_by_username(username)
                result = f"سقف کل سرویس روی {amount} گیگابایت تنظیم شد."
            elif step == "days":
                raw_expire = current.get("expire")
                if isinstance(raw_expire, (int, float)) and raw_expire > 0:
                    base = datetime.fromtimestamp(raw_expire, tz=timezone.utc)
                elif isinstance(raw_expire, str) and raw_expire.isdigit() and int(raw_expire) > 0:
                    base = datetime.fromtimestamp(int(raw_expire), tz=timezone.utc)
                elif isinstance(raw_expire, str) and raw_expire.strip():
                    try:
                        base = datetime.fromisoformat(raw_expire.replace("Z", "+00:00")).astimezone(timezone.utc)
                    except ValueError:
                        base = datetime.now(timezone.utc)
                else:
                    base = datetime.now(timezone.utc)
                new_expire = int((max(base, datetime.now(timezone.utc)) + timedelta(days=amount)).timestamp())
                await api.update_user(username, expire=new_expire)
                clear_subscription_alerts_by_username(username)
                result = f"{amount} روز به مهلت سرویس اضافه شد."
            else:
                raise ValueError("عملیات ناشناخته است.")
            states.pop(user_id, None)
            await message.reply_text(f"✅ {result}\n\nبرای دیدن وضعیت جدید از منوی مدیریت اشتراک‌ها استفاده کنید.")
        except (ValueError, TypeError):
            await message.reply_text("❌ فقط یک عدد صحیح مثبت بفرستید.")
        except Exception as exc:
            await message.reply_text(f"❌ تغییر انجام نشد: {html.escape(str(exc)[:500])}")
        raise StopPropagation
