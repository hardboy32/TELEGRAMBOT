import html
from pyrogram.enums import ParseMode
import re
import sqlite3

from pyrogram import filters, StopPropagation
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from bot.database import get_connection, now, get_user
from bot.helpers import primary_admin, format_price
from bot.state_store import PersistentStateMap


_admin_states = PersistentStateMap("affiliate_admin", ttl_seconds=24 * 60 * 60)


def init_affiliate_tables():
    conn = get_connection()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS affiliates (
            user_id INTEGER PRIMARY KEY,
            display_name TEXT NOT NULL,
            code TEXT NOT NULL UNIQUE,
            commission_percent INTEGER NOT NULL DEFAULT 30 CHECK(commission_percent BETWEEN 0 AND 100),
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            created_by INTEGER
        );
        CREATE TABLE IF NOT EXISTS affiliate_attributions (
            customer_id INTEGER PRIMARY KEY,
            affiliate_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(affiliate_id) REFERENCES affiliates(user_id)
        );
        CREATE TABLE IF NOT EXISTS affiliate_commissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            affiliate_id INTEGER NOT NULL,
            customer_id INTEGER NOT NULL,
            order_id INTEGER NOT NULL UNIQUE,
            sale_amount INTEGER NOT NULL,
            commission_percent INTEGER NOT NULL,
            commission_amount INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(affiliate_id) REFERENCES affiliates(user_id)
        );
        CREATE TABLE IF NOT EXISTS affiliate_order_rates (
            order_id INTEGER PRIMARY KEY,
            affiliate_id INTEGER NOT NULL,
            customer_id INTEGER NOT NULL,
            commission_percent INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(affiliate_id) REFERENCES affiliates(user_id)
        );
        CREATE TABLE IF NOT EXISTS affiliate_payouts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            affiliate_id INTEGER NOT NULL,
            amount INTEGER NOT NULL CHECK(amount > 0),
            created_at TEXT NOT NULL,
            created_by INTEGER NOT NULL,
            note TEXT DEFAULT '',
            FOREIGN KEY(affiliate_id) REFERENCES affiliates(user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_affiliate_commissions_owner
            ON affiliate_commissions(affiliate_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_affiliate_payouts_owner
            ON affiliate_payouts(affiliate_id, created_at);
    """)
    # Backfill snapshots for orders that were already open when this feature
    # version starts. Their best available rate is the affiliate's current rate;
    # all orders created from now on are snapshotted in the order transaction.
    conn.execute("""
        INSERT OR IGNORE INTO affiliate_order_rates
        (order_id, affiliate_id, customer_id, commission_percent, created_at)
        SELECT o.id, a.affiliate_id, o.user_id, f.commission_percent,
               COALESCE(NULLIF(o.created_at, ''), ?)
        FROM orders o
        JOIN affiliate_attributions a ON a.customer_id = o.user_id
        JOIN affiliates f ON f.user_id = a.affiliate_id
        LEFT JOIN affiliate_commissions c ON c.order_id = o.id
        WHERE c.order_id IS NULL
          AND LOWER(COALESCE(o.status, '')) IN ('pending', 'approved', 'completed')
    """, (now(),))
    conn.commit()
    conn.close()


def get_affiliate_by_code(code):
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM affiliates WHERE code = ? AND active = 1",
        (str(code or "").strip().lower(),)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def attribute_customer(customer_id, affiliate_id):
    customer_id, affiliate_id = int(customer_id), int(affiliate_id)
    if customer_id <= 0 or affiliate_id <= 0 or customer_id == affiliate_id:
        return False
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    affiliate = cur.execute(
        "SELECT user_id FROM affiliates WHERE user_id = ? AND active = 1",
        (affiliate_id,)
    ).fetchone()
    if not affiliate:
        conn.rollback()
        conn.close()
        return False
    cur.execute("""
        INSERT OR IGNORE INTO affiliate_attributions(customer_id, affiliate_id, created_at)
        VALUES (?, ?, ?)
    """, (customer_id, affiliate_id, now()))
    saved = cur.rowcount == 1
    conn.commit()
    conn.close()
    return saved


def record_affiliate_commission(customer_id, order_id):
    """Create one immutable-rate commission after a service has actually been provisioned."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    try:
        order = cur.execute("""
            SELECT user_id, status, expected_total, final_price
            FROM orders WHERE id = ?
        """, (int(order_id),)).fetchone()
        if (
            not order
            or int(order["user_id"]) != int(customer_id)
            or str(order["status"] or "").lower() not in ("approved", "completed")
        ):
            conn.rollback()
            return False
        subscription = cur.execute("""
            SELECT 1 FROM subscriptions
            WHERE order_id = ? AND LOWER(COALESCE(status, '')) != 'deleted'
            LIMIT 1
        """, (int(order_id),)).fetchone()
        if not subscription:
            conn.rollback()
            return False
        # Prefer the rate captured atomically when the order was created.
        # This makes later admin rate changes affect only future orders, even
        # when card approval or HermesPanel provisioning is delayed.
        attribution = cur.execute("""
            SELECT affiliate_id, commission_percent
            FROM affiliate_order_rates
            WHERE order_id = ? AND customer_id = ?
        """, (int(order_id), int(customer_id))).fetchone()
        if not attribution:
            # Backward compatibility for orders created before rate snapshots
            # were introduced.
            attribution = cur.execute("""
                SELECT a.affiliate_id, f.commission_percent
                FROM affiliate_attributions a
                JOIN affiliates f ON f.user_id = a.affiliate_id
                WHERE a.customer_id = ?
            """, (int(customer_id),)).fetchone()
        if not attribution:
            conn.rollback()
            return False
        sale_amount = max(0, int(order["expected_total"] or order["final_price"] or 0))
        percent = max(0, min(100, int(attribution["commission_percent"] or 0)))
        amount = sale_amount * percent // 100
        if sale_amount <= 0:
            conn.rollback()
            return False
        cur.execute("""
            INSERT OR IGNORE INTO affiliate_commissions
            (affiliate_id, customer_id, order_id, sale_amount, commission_percent, commission_amount, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (int(attribution["affiliate_id"]), int(customer_id), int(order_id),
              sale_amount, percent, amount, now()))
        created = cur.rowcount == 1
        conn.commit()
        return created
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def affiliate_summary(affiliate_id):
    conn = get_connection()
    row = conn.execute("""
        SELECT
            (SELECT COUNT(*) FROM affiliate_attributions WHERE affiliate_id = ?) AS referrals,
            (SELECT COUNT(DISTINCT customer_id) FROM affiliate_commissions WHERE affiliate_id = ?) AS buyers,
            (SELECT COUNT(*) FROM affiliate_commissions WHERE affiliate_id = ?) AS orders_count,
            (SELECT COALESCE(SUM(sale_amount), 0) FROM affiliate_commissions WHERE affiliate_id = ?) AS sales,
            (SELECT COALESCE(SUM(commission_amount), 0) FROM affiliate_commissions WHERE affiliate_id = ?) AS commissions,
            (SELECT COALESCE(SUM(amount), 0) FROM affiliate_payouts WHERE affiliate_id = ?) AS paid
    """, (affiliate_id,) * 6).fetchone()
    conn.close()
    result = dict(row)
    result["balance"] = max(0, int(result["commissions"]) - int(result["paid"]))
    return result


def list_affiliates():
    conn = get_connection()
    rows = conn.execute("SELECT * FROM affiliates ORDER BY created_at DESC").fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_affiliate(affiliate_id):
    conn = get_connection()
    row = conn.execute("SELECT * FROM affiliates WHERE user_id = ?", (int(affiliate_id),)).fetchone()
    conn.close()
    return dict(row) if row else None


def create_affiliate(user_id, display_name, percent, created_by, link_code):
    user_id = int(user_id)
    display_name = str(display_name or "").strip()
    percent = int(percent)
    slug = str(link_code or "").strip().lower().replace(" ", "_")
    if user_id <= 0 or not display_name or len(display_name) > 60:
        raise ValueError("شناسه یا نام همکار معتبر نیست.")
    if not re.fullmatch(r"[a-z0-9_-]{1,48}", slug):
        raise ValueError("کد لینک باید انگلیسی و شامل حروف، عدد، خط تیره یا زیرخط باشد.")
    if not 0 <= percent <= 100:
        raise ValueError("درصد باید بین صفر تا ۱۰۰ باشد.")
    # The visible Persian title and URL-safe custom slug are stored separately.
    code = f"aff_{slug}"
    conn = get_connection()
    try:
        conn.execute("""
            INSERT INTO affiliates(user_id, display_name, code, commission_percent, active, created_at, created_by)
            VALUES (?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                display_name=excluded.display_name,
                code=excluded.code,
                commission_percent=excluded.commission_percent,
                active=1
        """, (user_id, display_name, code, percent, now(), int(created_by)))
        conn.commit()
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise ValueError("این کد لینک قبلاً برای همکار دیگری ثبت شده است؛ یک کد متفاوت انتخاب کنید.") from exc
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return code


def set_affiliate_percent(affiliate_id, percent):
    percent = int(percent)
    if not 0 <= percent <= 100:
        raise ValueError("درصد باید بین صفر تا ۱۰۰ باشد.")
    conn = get_connection()
    cur = conn.execute(
        "UPDATE affiliates SET commission_percent = ? WHERE user_id = ?",
        (percent, int(affiliate_id))
    )
    conn.commit()
    conn.close()
    return cur.rowcount == 1


def toggle_affiliate(affiliate_id):
    conn = get_connection()
    conn.execute(
        "UPDATE affiliates SET active = CASE WHEN active = 1 THEN 0 ELSE 1 END WHERE user_id = ?",
        (int(affiliate_id),)
    )
    conn.commit()
    conn.close()


def record_affiliate_payout(affiliate_id, amount, admin_id, note=""):
    amount = int(amount)
    if amount <= 0:
        raise ValueError("مبلغ تسویه باید بیشتر از صفر باشد.")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    try:
        totals = cur.execute("""
            SELECT
              COALESCE((SELECT SUM(commission_amount) FROM affiliate_commissions WHERE affiliate_id = ?), 0) AS earned,
              COALESCE((SELECT SUM(amount) FROM affiliate_payouts WHERE affiliate_id = ?), 0) AS paid
        """, (int(affiliate_id), int(affiliate_id))).fetchone()
        balance = max(0, int(totals["earned"]) - int(totals["paid"]))
        if amount > balance:
            raise ValueError(f"مبلغ تسویه از مانده بیشتر است. مانده فعلی: {format_price(balance)} تومان")
        cur.execute("""
            INSERT INTO affiliate_payouts(affiliate_id, amount, created_at, created_by, note)
            VALUES (?, ?, ?, ?, ?)
        """, (int(affiliate_id), amount, now(), int(admin_id), str(note or "")[:300]))
        conn.commit()
        return cur.lastrowid
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _affiliate_text(affiliate, stats, link=None):
    text = (
        f"🤝 <b>{html.escape(affiliate['display_name'])}</b>\n"
        f"📊 ورودی‌ها: {format_price(stats['referrals'])}\n"
        f"🛒 خریداران موفق: {format_price(stats['buyers'])}\n"
        f"🧾 خریدهای موفق: {format_price(stats['orders_count'])}\n"
        f"💰 مجموع فروش: {format_price(stats['sales'])} تومان\n"
        f"🎁 پورسانت ثبت‌شده: {format_price(stats['commissions'])} تومان\n"
        f"💸 تسویه‌شده: {format_price(stats['paid'])} تومان\n"
        f"📌 مانده طلب: <b>{format_price(stats['balance'])} تومان</b>\n"
        f"📈 درصد فعلی: {int(affiliate['commission_percent'])}٪\n"
        f"🔖 وضعیت استریمر: {'فعال' if affiliate['active'] else 'غیرفعال'}"
    )
    if link and affiliate["active"]:
        text += f"\n\n🔗 لینک اختصاصی:\n<code>{html.escape(link)}</code>"
    elif not affiliate["active"]:
        text += "\n\n⛔ لینک معرفی غیرفعال است؛ مشتریان قبلی همچنان به حساب شما متصل هستند."
    return text


async def show_admin_affiliates_home(message):
    """Open the streamer management list directly from the admin reply menu."""
    rows = [[InlineKeyboardButton("➕ افزودن استریمر", callback_data="admin_aff_add")]]
    for item in list_affiliates():
        status = "🟢" if item["active"] else "🔴"
        rows.append([InlineKeyboardButton(
            f"{status} {item['display_name']} | {item['commission_percent']}٪",
            callback_data=f"admin_aff_detail_{item['user_id']}"
        )])
    rows.append([InlineKeyboardButton("⬅️ بازگشت", callback_data="admin_home")])
    await message.reply_text(
        "🎥 <b>مدیریت استریمرها</b>",
        reply_markup=InlineKeyboardMarkup(rows),
        parse_mode=ParseMode.HTML,
    )


def register(app, config):
    init_affiliate_tables()

    def is_main_admin(user_id):
        return primary_admin(user_id, config)

    @app.on_message(filters.private & filters.command("affiliate"), group=-10)
    async def affiliate_user_panel(client, message):
        affiliate = get_affiliate(message.from_user.id)
        if not affiliate:
            await message.reply_text("برای حساب شما پنل استریمری ثبت نشده است.")
            return
        me = await client.get_me()
        link = f"https://t.me/{me.username}?start={affiliate['code']}" if affiliate["active"] else None
        await message.reply_text(
            _affiliate_text(affiliate, affiliate_summary(affiliate["user_id"]), link),
            parse_mode=ParseMode.HTML
        )

    @app.on_callback_query(filters.regex(r"^affiliate_dashboard$"))
    async def affiliate_dashboard_button(client, query):
        affiliate = get_affiliate(query.from_user.id)
        if not affiliate:
            await query.answer("برای حساب شما پنل استریمری ثبت نشده است.", show_alert=True)
            return
        me = await client.get_me()
        link = f"https://t.me/{me.username}?start={affiliate['code']}" if affiliate["active"] else None
        await query.message.reply_text(
            _affiliate_text(affiliate, affiliate_summary(affiliate["user_id"]), link),
            parse_mode=ParseMode.HTML
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_affiliates$"))
    async def admin_affiliates_home(client, query):
        if not is_main_admin(query.from_user.id):
            await query.answer("فقط مدیر اصلی دسترسی دارد.", show_alert=True)
            return
        _admin_states.pop(query.from_user.id, None)
        rows = [[InlineKeyboardButton("➕ افزودن استریمر", callback_data="admin_aff_add")]]
        for item in list_affiliates():
            status = "🟢" if item["active"] else "🔴"
            rows.append([InlineKeyboardButton(
                f"{status} {item['display_name']} | {item['commission_percent']}٪",
                callback_data=f"admin_aff_detail_{item['user_id']}"
            )])
        rows.append([InlineKeyboardButton("⬅️ بازگشت", callback_data="admin_home")])
        await query.message.edit_text("🎥 <b>مدیریت استریمرها</b>", reply_markup=InlineKeyboardMarkup(rows), parse_mode=ParseMode.HTML)
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_aff_add$"))
    async def admin_aff_add(client, query):
        if not is_main_admin(query.from_user.id):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        _admin_states[query.from_user.id] = {"step": "user_id"}
        await query.message.reply_text("شناسه عددی تلگرام استریمر را بفرستید؛ این بخش مخصوص ثبت معرف پورسانتی است.")
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_aff_detail_\d+$"))
    async def admin_aff_detail(client, query):
        if not is_main_admin(query.from_user.id):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        _admin_states.pop(query.from_user.id, None)
        affiliate_id = int(query.data.rsplit("_", 1)[1])
        affiliate = get_affiliate(affiliate_id)
        if not affiliate:
            await query.answer("استریمر پیدا نشد.", show_alert=True)
            return
        me = await client.get_me()
        link = f"https://t.me/{me.username}?start={affiliate['code']}"
        stats = affiliate_summary(affiliate_id)
        rows = [
            [InlineKeyboardButton("✏️ تغییر درصد پورسانت", callback_data=f"admin_aff_percent_{affiliate_id}")],
            [InlineKeyboardButton("💸 ثبت تسویه", callback_data=f"admin_aff_payout_{affiliate_id}")],
            [InlineKeyboardButton("🔴/🟢 فعال یا غیرفعال", callback_data=f"admin_aff_toggle_{affiliate_id}")],
            [InlineKeyboardButton("⬅️ فهرست استریمرها", callback_data="admin_affiliates")]
        ]
        await query.message.edit_text(_affiliate_text(affiliate, stats, link), reply_markup=InlineKeyboardMarkup(rows), parse_mode=ParseMode.HTML)
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_aff_(percent|payout)_\d+$"))
    async def admin_aff_prompt(client, query):
        if not is_main_admin(query.from_user.id):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        action, affiliate_id = query.data.split("_")[2], int(query.data.rsplit("_", 1)[1])
        _admin_states[query.from_user.id] = {"step": action, "affiliate_id": affiliate_id}
        await query.message.reply_text(
            "درصد جدید را بین ۰ تا ۱۰۰ بفرستید." if action == "percent"
            else "مبلغ تسویه به تومان را بفرستید. فقط تا سقف مانده طلب قابل ثبت است."
        )
        await query.answer()

    @app.on_callback_query(filters.regex(r"^admin_aff_toggle_\d+$"))
    async def admin_aff_toggle(client, query):
        if not is_main_admin(query.from_user.id):
            await query.answer("دسترسی ندارید.", show_alert=True)
            return
        _admin_states.pop(query.from_user.id, None)
        affiliate_id = int(query.data.rsplit("_", 1)[1])
        toggle_affiliate(affiliate_id)
        await query.answer("وضعیت استریمر تغییر کرد.")
        affiliate = get_affiliate(affiliate_id)
        me = await client.get_me()
        link = f"https://t.me/{me.username}?start={affiliate['code']}"
        await query.message.edit_text(
            _affiliate_text(affiliate, affiliate_summary(affiliate_id), link),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✏️ تغییر درصد پورسانت", callback_data=f"admin_aff_percent_{affiliate_id}")],
                [InlineKeyboardButton("💸 ثبت تسویه", callback_data=f"admin_aff_payout_{affiliate_id}")],
                [InlineKeyboardButton("🔴/🟢 فعال یا غیرفعال", callback_data=f"admin_aff_toggle_{affiliate_id}")],
                [InlineKeyboardButton("⬅️ فهرست استریمرها", callback_data="admin_affiliates")]
            ]), parse_mode=ParseMode.HTML
        )

    @app.on_callback_query(
        filters.regex(r"^(?!admin_aff_)(?!affiliate_dashboard$).+"),
        group=-100
    )
    async def affiliate_clear_input_on_other_callback(client, query):
        # A click outside the affiliate workflow cancels its pending text form.
        if is_main_admin(query.from_user.id):
            _admin_states.pop(query.from_user.id, None)

    @app.on_message(filters.private & filters.text, group=-4)
    async def affiliate_admin_input(client, message):
        if not is_main_admin(message.from_user.id):
            return
        state = _admin_states.get(message.from_user.id)
        if not state:
            return
        # Do not let a stale affiliate form swallow commands or menu navigation.
        if message.command:
            _admin_states.pop(message.from_user.id, None)
            return
        value = (message.text or "").strip()
        navigation_labels = {
            "⚙️ پنل مدیریت", "🏠 منوی اصلی", "🏠 منوی کاربر", "⬅️ بازگشت",
            "🧾 سفارش‌های در انتظار", "🧾 پرداخت‌های در انتظار",
            "📦 مدیریت سرویس‌ها", "🧰 مدیریت اشتراک‌ها", "👮 مدیریت ادمین‌ها",
            "⏱️ تأیید خودکار رسید", "💰 تنظیمات مالی", "👥 کاربران", "📊 آمار",
            "🎟️ کد تخفیف", "🎁 پاداش‌های دعوت", "📢 پیام همگانی",
            "⚙️ تنظیمات دکمه‌ها", "💳 تنظیمات پرداخت", "💰 قیمت هر گیگ",
            "🤝 مدیریت همکاران", "🎥 مدیریت استریمرها", "⏸ کنترل فروش",
            "📚 مدیریت آموزش", "💾 پشتیبان‌گیری", "♻️ بازگردانی بکاپ",
        }
        normalized_value = " ".join(
            value.replace("\ufe0e", "").replace("\ufe0f", "").split()
        )
        if normalized_value in navigation_labels:
            _admin_states.pop(message.from_user.id, None)
            return
        if value.casefold() in {"لغو", "cancel"}:
            _admin_states.pop(message.from_user.id, None)
            await message.reply_text("✅ عملیات ثبت استریمر لغو شد.")
            raise StopPropagation
        step = state.get("step")
        try:
            if step == "user_id":
                uid = int(value)
                if uid <= 0:
                    raise ValueError("شناسه معتبر نیست.")
                state.update({"step": "display_name", "affiliate_id": uid})
                _admin_states[message.from_user.id] = state
                await message.reply_text("نام نمایشی دلخواه را بفرستید؛ مثلاً: تلگرام / استریمر ۱")
            elif step == "display_name":
                if not value or len(value) > 60:
                    raise ValueError("نام باید بین ۱ تا ۶۰ نویسه باشد.")
                state.update({"step": "link_code", "display_name": value})
                _admin_states[message.from_user.id] = state
                await message.reply_text("شناسه انگلیسی لینک را انتخاب کنید؛ مثلاً streamer1 یا telegram_streamer1")
            elif step == "link_code":
                slug = value.lower().replace(" ", "_")
                if not re.fullmatch(r"[a-z0-9_-]{1,48}", slug):
                    raise ValueError("کد لینک فقط می‌تواند حروف انگلیسی، عدد، خط تیره و زیرخط داشته باشد.")
                state.update({"step": "percent", "link_code": slug})
                _admin_states[message.from_user.id] = state
                await message.reply_text("درصد پورسانت این استریمر را وارد کنید؛ مثلاً ۳۰")
            elif step == "percent" and "display_name" in state:
                percent = int(value.replace("٪", ""))
                code = create_affiliate(
                    state["affiliate_id"], state["display_name"], percent,
                    message.from_user.id, state["link_code"]
                )
                _admin_states.pop(message.from_user.id, None)
                me = await client.get_me()
                link = f"https://t.me/{me.username}?start={code}"
                await message.reply_text(
                    f"✅ استریمر ثبت شد.\nنام: {html.escape(state['display_name'])}\nدرصد: {percent}٪\nلینک:\n<code>{html.escape(link)}</code>",
                    parse_mode=ParseMode.HTML
                )
                try:
                    await client.send_message(
                        state["affiliate_id"],
                        "🎉 پنل استریمری و پورسانت شما فعال شد.\n"
                        "از دکمه زیر می‌توانید آمار و لینک اختصاصی خود را ببینید.",
                        reply_markup=InlineKeyboardMarkup([
                            [InlineKeyboardButton("📊 مشاهده پنل استریمر", callback_data="affiliate_dashboard")]
                        ])
                    )
                except Exception as notify_error:
                    print(f"Affiliate welcome notification failed for {state['affiliate_id']}: {notify_error}")
            elif step == "percent":
                percent = int(value.replace("٪", ""))
                set_affiliate_percent(state["affiliate_id"], percent)
                _admin_states.pop(message.from_user.id, None)
                await message.reply_text("✅ درصد جدید ذخیره شد؛ خریدهای بعدی با همین نرخ محاسبه می‌شوند.")
            elif step == "payout":
                amount = int(value.replace(",", "").replace("٬", "").replace("تومان", "").strip())
                payout_id = record_affiliate_payout(state["affiliate_id"], amount, message.from_user.id)
                _admin_states.pop(message.from_user.id, None)
                stats = affiliate_summary(state["affiliate_id"])
                await message.reply_text(
                    f"✅ تسویه #{payout_id} ثبت شد.\nمبلغ: {format_price(amount)} تومان\nمانده جدید: {format_price(stats['balance'])} تومان"
                )
        except (ValueError, TypeError) as exc:
            await message.reply_text(f"❌ {exc}\nدوباره مقدار معتبر را بفرستید.")
        raise StopPropagation

