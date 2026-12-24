import sqlite3
import os
from datetime import datetime


DB_PATH = "data/cafe_hermes.db"


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class _BackupAwareConnection(sqlite3.Connection):
    """Schedule a remote snapshot after every committed database change."""

    def commit(self):
        super().commit()
        try:
            from bot.remote_storage import schedule_sync
            schedule_sync()
        except Exception:
            # Startup, tests, and offline operation must not fail because
            # remote storage is unavailable; the file watcher is the fallback.
            pass


def get_connection():
    os.makedirs("data", exist_ok=True)

    conn = sqlite3.connect(
        DB_PATH,
        timeout=30,
        factory=_BackupAwareConnection
    )

    conn.row_factory = sqlite3.Row

    return conn


def init_db():
    conn = get_connection()

    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            joined_at TEXT,
            referral_by INTEGER,
            referral_success INTEGER DEFAULT 0,
            referral_reward_count INTEGER DEFAULT 0,
            low_volume_warned INTEGER DEFAULT 0,
            is_blocked INTEGER NOT NULL DEFAULT 0
        )
    """)
    user_columns = {row["name"] for row in cur.execute("PRAGMA table_info(users)").fetchall()}
    if "is_blocked" not in user_columns:
        cur.execute("ALTER TABLE users ADD COLUMN is_blocked INTEGER NOT NULL DEFAULT 0")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS broadcast_chats (
            chat_id INTEGER PRIMARY KEY,
            chat_type TEXT,
            title TEXT,
            first_seen_at TEXT DEFAULT CURRENT_TIMESTAMP,
            last_seen_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS services (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            volume_gb INTEGER NOT NULL,
            price INTEGER NOT NULL,
            active INTEGER DEFAULT 1
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            service_id INTEGER,
            service_name TEXT,
            order_type TEXT DEFAULT 'buy',
            username TEXT,
            original_price INTEGER DEFAULT 0,
            discount_percent INTEGER DEFAULT 0,
            final_price INTEGER DEFAULT 0,
            coupon TEXT,
            receipt_file_id TEXT,
            receipt_submitted_at TEXT,
            status TEXT DEFAULT 'pending',
            created_at TEXT,
            approved_at TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            order_id INTEGER,
            service_name TEXT,
            username TEXT,
            subscription_url TEXT,
            config_text TEXT,
            status TEXT DEFAULT 'active',
            created_at TEXT,
            updated_at TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS coupons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            percent INTEGER NOT NULL,
            max_uses INTEGER DEFAULT 0,
            used_count INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1,
            expires_at TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS free_test_claims (
            user_id INTEGER PRIMARY KEY,
            username TEXT NOT NULL,
            subscription_id INTEGER,
            expires_at INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'provisioning',
            created_at TEXT NOT NULL,
            expired_at TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS referral_success (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            inviter_id INTEGER NOT NULL,
            invited_id INTEGER NOT NULL,
            order_id INTEGER,
            created_at TEXT,
            UNIQUE(inviter_id, invited_id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS referral_rewards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            volume_gb INTEGER DEFAULT 10,
            status TEXT DEFAULT 'pending',
            created_at TEXT,
            applied_at TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS subscription_alerts (
            subscription_id INTEGER NOT NULL,
            alert_key TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY(subscription_id, alert_key)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS tutorials (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            body_text TEXT DEFAULT '',
            file_id TEXT,
            video_file_id TEXT,
            sort_order INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1
        )
    """)


    cur.execute("""
        CREATE TABLE IF NOT EXISTS customer_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            description TEXT NOT NULL,
            created_at TEXT NOT NULL,
            created_by INTEGER
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS wallet_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            transaction_type TEXT NOT NULL,
            description TEXT NOT NULL,
            reference_type TEXT,
            reference_id INTEGER,
            created_at TEXT NOT NULL,
            created_by INTEGER
        )
    """)

    # Wallet history is an append-only financial ledger. Balance is calculated
    # from these rows, so editing/deleting an old movement would silently alter
    # a customer's money. All corrections must be new compensating entries.
    cur.execute("""
        CREATE TRIGGER IF NOT EXISTS wallet_transactions_no_update
        BEFORE UPDATE ON wallet_transactions
        BEGIN
            SELECT RAISE(ABORT, 'wallet transaction history is immutable');
        END
    """)
    cur.execute("""
        CREATE TRIGGER IF NOT EXISTS wallet_transactions_no_delete
        BEFORE DELETE ON wallet_transactions
        BEGIN
            SELECT RAISE(ABORT, 'wallet transaction history is immutable');
        END
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS used_payment_receipts (
            receipt_unique_id TEXT PRIMARY KEY,
            source_type TEXT NOT NULL,
            source_id INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS partners (
            user_id INTEGER PRIMARY KEY,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            created_by INTEGER
        )
    """)
    subscription_columns = {
        row["name"] for row in cur.execute("PRAGMA table_info(subscriptions)").fetchall()
    }
    if "hidden" not in subscription_columns:
        cur.execute(
            "ALTER TABLE subscriptions ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0"
        )

    order_columns = {row["name"] for row in cur.execute("PRAGMA table_info(orders)").fetchall()}
    if "payment_method" not in order_columns:
        cur.execute("ALTER TABLE orders ADD COLUMN payment_method TEXT NOT NULL DEFAULT 'card'")
    if "receipt_submitted_at" not in order_columns:
        cur.execute("ALTER TABLE orders ADD COLUMN receipt_submitted_at TEXT")
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_orders_receipt_auto_approval
        ON orders(status, receipt_submitted_at)
    """)

    cur.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_wallet_reference_once
        ON wallet_transactions(reference_type, reference_id, transaction_type)
        WHERE reference_type IS NOT NULL AND reference_id IS NOT NULL
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            service_id INTEGER,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            base_amount INTEGER NOT NULL,
            balance_before INTEGER NOT NULL DEFAULT 0,
            total_amount INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            receipt_file_id TEXT,
            created_at TEXT NOT NULL,
            paid_at TEXT,
            created_by INTEGER
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS invoice_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL,
            amount INTEGER NOT NULL CHECK(amount > 0),
            receipt_file_id TEXT,
            created_at TEXT NOT NULL,
            created_by INTEGER,
            FOREIGN KEY(invoice_id) REFERENCES invoices(id)
        )
    """)

    order_columns = {row["name"] for row in cur.execute("PRAGMA table_info(orders)").fetchall()}
    if "volume_gb" not in order_columns:
        cur.execute("ALTER TABLE orders ADD COLUMN volume_gb INTEGER NOT NULL DEFAULT 0")
    if "balance_before" not in order_columns:
        cur.execute("ALTER TABLE orders ADD COLUMN balance_before INTEGER NOT NULL DEFAULT 0")
    if "expected_total" not in order_columns:
        cur.execute("ALTER TABLE orders ADD COLUMN expected_total INTEGER NOT NULL DEFAULT 0")
    cur.execute("""
        UPDATE orders
        SET expected_total = MAX(0, final_price + COALESCE(balance_before, 0))
        WHERE expected_total = 0 AND final_price > 0
    """)

    # Backward-compatible invoice migrations.
    invoice_columns = {row["name"] for row in cur.execute("PRAGMA table_info(invoices)").fetchall()}
    if "approval_required" not in invoice_columns:
        cur.execute("ALTER TABLE invoices ADD COLUMN approval_required INTEGER NOT NULL DEFAULT 1")
    if "paid_amount" not in invoice_columns:
        cur.execute("ALTER TABLE invoices ADD COLUMN paid_amount INTEGER NOT NULL DEFAULT 0")
    if "invoice_type" not in invoice_columns:
        cur.execute("ALTER TABLE invoices ADD COLUMN invoice_type TEXT NOT NULL DEFAULT 'payment'")
    if "bonus_percent" not in invoice_columns:
        cur.execute("ALTER TABLE invoices ADD COLUMN bonus_percent INTEGER")

    # Permanently purge legacy rejected orders so they no longer appear
    # in customer history or admin views after this update.
    cur.execute("""
        DELETE FROM subscriptions
        WHERE order_id IN (SELECT id FROM orders WHERE status = 'rejected')
    """)
    cur.execute("DELETE FROM orders WHERE status = 'rejected'")

    # seed default platforms if empty
    existing = cur.execute(
        "SELECT COUNT(*) AS c FROM tutorials"
    ).fetchone()["c"]

    if existing == 0:
        defaults = [
            ("android", "📱 آموزش استفاده در اندروید", 1),
            ("pc", "💻 آموزش استفاده در کامپیوتر", 2),
            ("iphone", "🍎 آموزش استفاده در آیفون", 3),
        ]
        for key, title, order in defaults:
            cur.execute("""
                INSERT INTO tutorials (
                    key, title, body_text, sort_order, active
                ) VALUES (?, ?, ?, ?, 1)
            """, (
                key,
                title,
                "هنوز محتوایی برای این آموزش تنظیم نشده.\nادمین می‌تواند از پنل مدیریت آن را تکمیل کند.",
                order
            ))

    conn.commit()
    conn.close()


def add_or_update_user(
    user_id,
    username=None,
    first_name=None,
    referral_by=None
):
    conn = get_connection()
    cur = conn.cursor()

    existing = cur.execute(
        "SELECT * FROM users WHERE id = ?",
        (user_id,)
    ).fetchone()

    if existing:
        # A user may first open the bot without a referral link and later
        # arrive through one. Preserve an existing attribution, but fill a
        # previously empty referral only once.
        cur.execute("""
            UPDATE users
            SET username = ?,
                first_name = ?,
                referral_by = CASE
                    WHEN referral_by IS NULL AND ? IS NOT NULL
                    THEN ?
                    ELSE referral_by
                END
            WHERE id = ?
        """, (
            username,
            first_name,
            referral_by,
            referral_by,
            user_id
        ))
    else:
        cur.execute("""
            INSERT INTO users (
                id,
                username,
                first_name,
                joined_at,
                referral_by
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            user_id,
            username,
            first_name,
            now(),
            referral_by
        ))

    conn.commit()
    conn.close()


def get_user(user_id):
    conn = get_connection()

    row = conn.execute(
        "SELECT * FROM users WHERE id = ?",
        (user_id,)
    ).fetchone()

    conn.close()

    return dict(row) if row else None


def is_user_blocked(user_id):
    conn = get_connection()
    row = conn.execute(
        "SELECT is_blocked FROM users WHERE id = ?",
        (int(user_id),)
    ).fetchone()
    conn.close()
    return bool(row and row["is_blocked"])


def set_user_blocked(user_id, blocked=True):
    conn = get_connection()
    cur = conn.execute(
        "UPDATE users SET is_blocked = ? WHERE id = ?",
        (1 if blocked else 0, int(user_id))
    )
    changed = cur.rowcount == 1
    conn.commit()
    conn.close()
    return changed


def remember_chat(chat_id, chat_type=None, title=None):
    """Remember a chat that has sent an update to this bot."""
    conn = get_connection()
    conn.execute("""
        INSERT INTO broadcast_chats (chat_id, chat_type, title)
        VALUES (?, ?, ?)
        ON CONFLICT(chat_id) DO UPDATE SET
            chat_type = COALESCE(excluded.chat_type, broadcast_chats.chat_type),
            title = COALESCE(excluded.title, broadcast_chats.title),
            last_seen_at = CURRENT_TIMESTAMP
    """, (int(chat_id), str(chat_type) if chat_type else None, title))
    conn.commit()
    conn.close()


def get_all_broadcast_chat_ids():
    """Return unique users and observed group/channel chat IDs."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT id AS chat_id FROM users
        UNION
        SELECT chat_id FROM broadcast_chats
        ORDER BY chat_id
    """).fetchall()
    conn.close()
    return [int(row["chat_id"]) for row in rows]

def get_all_user_ids():
    conn = get_connection()

    rows = conn.execute(
        "SELECT id FROM users"
    ).fetchall()

    conn.close()

    return [row["id"] for row in rows]


def get_users_count():
    conn = get_connection()

    row = conn.execute(
        "SELECT COUNT(*) AS count FROM users"
    ).fetchone()

    conn.close()

    return row["count"]


def add_service(name, volume_gb, price):
    conn = get_connection()

    cur = conn.cursor()

    cur.execute("""
        INSERT INTO services (
            name,
            volume_gb,
            price,
            active
        )
        VALUES (?, ?, ?, 1)
    """, (
        name,
        volume_gb,
        price
    ))

    service_id = cur.lastrowid

    conn.commit()
    conn.close()

    return service_id


def get_services(active_only=True):
    conn = get_connection()

    if active_only:
        rows = conn.execute("""
            SELECT *
            FROM services
            WHERE active = 1
            ORDER BY id ASC
        """).fetchall()
    else:
        rows = conn.execute("""
            SELECT *
            FROM services
            ORDER BY id ASC
        """).fetchall()

    conn.close()

    return [dict(row) for row in rows]


def get_service(service_id):
    conn = get_connection()

    row = conn.execute(
        "SELECT * FROM services WHERE id = ?",
        (service_id,)
    ).fetchone()

    conn.close()

    return dict(row) if row else None


def toggle_service(service_id):
    conn = get_connection()

    row = conn.execute(
        "SELECT active FROM services WHERE id = ?",
        (service_id,)
    ).fetchone()

    if not row:
        conn.close()
        return False

    new_value = 0 if row["active"] else 1

    conn.execute(
        "UPDATE services SET active = ? WHERE id = ?",
        (new_value, service_id)
    )

    conn.commit()
    conn.close()

    return bool(new_value)



def update_service(service_id, name=None, volume_gb=None, price=None):
    conn = get_connection()

    row = conn.execute(
        "SELECT * FROM services WHERE id = ?",
        (service_id,)
    ).fetchone()

    if not row:
        conn.close()
        return False

    service = dict(row)

    new_name = name if name is not None else service["name"]
    new_volume = volume_gb if volume_gb is not None else service["volume_gb"]
    if price is not None:
        new_price = price
    elif volume_gb is not None:
        # Keep package pricing consistent with the configured per-GB rate
        # whenever its volume is edited. An explicit price argument still
        # allows the admin to set a custom price deliberately.
        setting = conn.execute(
            "SELECT value FROM settings WHERE key = ?",
            ("price_per_gb",)
        ).fetchone()
        try:
            unit_price = int(setting["value"]) if setting else 7000
        except (TypeError, ValueError):
            unit_price = 7000
        if unit_price <= 0:
            unit_price = 7000
        new_price = int(new_volume) * unit_price
    else:
        new_price = service["price"]

    conn.execute("""
        UPDATE services
        SET name = ?, volume_gb = ?, price = ?
        WHERE id = ?
    """, (new_name, new_volume, new_price, service_id))

    conn.commit()
    conn.close()

    return True


def delete_service(service_id):
    conn = get_connection()

    conn.execute(
        "DELETE FROM services WHERE id = ?",
        (service_id,)
    )

    conn.commit()
    conn.close()

    return True


def record_invoice_partial_payment(invoice_id, amount, created_by=None, expected_receipt_file_id=None):
    amount = int(amount)
    if amount <= 0:
        raise ValueError("مبلغ پرداخت باید بیشتر از صفر باشد.")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    row = cur.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if (not row or row["status"] != "pending"
            or not str(row["receipt_file_id"] or "").strip()):
        conn.rollback()
        conn.close()
        return None
    invoice = dict(row)
    current_receipt = str(invoice.get("receipt_file_id") or "")
    if (expected_receipt_file_id is not None
            and current_receipt != str(expected_receipt_file_id)):
        conn.rollback()
        conn.close()
        return None
    other_order = cur.execute(
        "SELECT id FROM orders WHERE user_id = ? AND status = 'pending' LIMIT 1",
        (invoice["user_id"],)
    ).fetchone()
    other_invoice = cur.execute("""
        SELECT id FROM invoices
        WHERE user_id = ? AND status = 'pending' AND approval_required = 1 AND id != ?
        LIMIT 1
    """, (invoice["user_id"], invoice_id)).fetchone()
    if other_order or other_invoice:
        conn.rollback()
        conn.close()
        return None
    old_paid = int(invoice.get("paid_amount") or 0)
    remaining = max(0, int(invoice["total_amount"]) - old_paid)
    if amount > remaining:
        conn.rollback()
        conn.close()
        raise ValueError("مبلغ واردشده از مانده فاکتور بیشتر است.")
    new_paid = old_paid + amount
    completed = new_paid >= int(invoice["total_amount"])
    cur.execute("""
        INSERT INTO invoice_payments (invoice_id, amount, receipt_file_id, created_at, created_by)
        VALUES (?, ?, ?, ?, ?)
    """, (invoice_id, amount, invoice.get("receipt_file_id"), now(), created_by))
    if completed:
        cur.execute("""
            UPDATE invoices
            SET status = 'paid', paid_at = ?, paid_amount = ?, receipt_file_id = NULL
            WHERE id = ? AND status = 'pending'
        """, (now(), new_paid, invoice_id))
        old_balance = int(invoice.get("balance_before") or 0)
        current_row = cur.execute(
            "SELECT COALESCE(SUM(amount), 0) AS balance FROM customer_ledger WHERE user_id = ?",
            (invoice["user_id"],)
        ).fetchone()
        current_balance = int(current_row["balance"] or 0)
        if old_balance > 0 and current_balance > 0:
            settlement = -min(old_balance, current_balance)
        elif old_balance < 0 and current_balance < 0:
            settlement = min(-old_balance, -current_balance, int(invoice["base_amount"]))
        else:
            settlement = 0
        if settlement:
            cur.execute("""
                INSERT INTO customer_ledger (user_id, amount, description, created_at, created_by)
                VALUES (?, ?, ?, ?, ?)
            """, (invoice["user_id"], settlement,
                  "تسویه مانده حساب در فاکتور #" + str(invoice_id), now(), created_by))

        # A wallet top-up may also be settled through the admin's partial-
        # payment workflow. Credit it only once the invoice is fully paid.
        if invoice.get("invoice_type") == "wallet_topup":
            topup_amount = int(invoice.get("base_amount") or new_paid)
            bonus_percent = (
                _setting_percent(cur, "wallet_bonus_percent", 10)
                if _setting_enabled(cur, "wallet_bonus_enabled", True)
                and not _is_affiliate_limited_customer(cur, invoice["user_id"])
                else 0
            )
            bonus = topup_amount * bonus_percent // 100
            cur.execute("""
                INSERT OR IGNORE INTO wallet_transactions
                (user_id, amount, transaction_type, description, reference_type, reference_id, created_at, created_by)
                VALUES (?, ?, 'topup', ?, 'invoice', ?, ?, ?)
            """, (
                invoice["user_id"], topup_amount,
                f"شارژ کیف پول از فاکتور #{invoice_id}",
                invoice_id, now(), created_by
            ))
            if bonus:
                cur.execute("""
                    INSERT OR IGNORE INTO wallet_transactions
                    (user_id, amount, transaction_type, description, reference_type, reference_id, created_at, created_by)
                    VALUES (?, ?, 'bonus', ?, 'invoice', ?, ?, ?)
                """, (
                    invoice["user_id"], bonus,
                    f"هدیه {bonus_percent}٪ شارژ کیف پول #{invoice_id}",
                    invoice_id, now(), created_by
                ))
    else:
        cur.execute("""
            UPDATE invoices
            SET paid_amount = ?, receipt_file_id = NULL
            WHERE id = ? AND status = 'pending'
        """, (new_paid, invoice_id))
    conn.commit()
    conn.close()
    return {
        "paid_amount": new_paid,
        "remaining": max(0, int(invoice["total_amount"]) - new_paid),
        "completed": completed,
        "user_id": invoice["user_id"]
    }


def _rebalance_pending_order_balances(cur, user_id):
    """Reconcile only legacy pending orders that already have a ledger snapshot."""
    balance_row = cur.execute(
        "SELECT COALESCE(SUM(amount), 0) AS balance "
        "FROM customer_ledger WHERE user_id = ?",
        (user_id,)
    ).fetchone()
    remaining = int(balance_row["balance"] or 0)
    pending = cur.execute("""
        SELECT id, final_price FROM orders
        WHERE user_id = ? AND status = 'pending'
          AND COALESCE(balance_before, 0) != 0
        ORDER BY id ASC
    """, (user_id,)).fetchall()
    for item in pending:
        allocated = remaining
        expected = max(0, int(item["final_price"] or 0) + allocated)
        cur.execute("""
            UPDATE orders
            SET balance_before = ?, expected_total = ?
            WHERE id = ? AND status = 'pending'
        """, (allocated, expected, item["id"]))
        remaining -= allocated


def _snapshot_affiliate_order_rate(cur, user_id, order_id):
    """Freeze the affiliate and commission rate at order creation time.

    The affiliate tables are initialized during handler registration. The
    sqlite_master check keeps older unit tests and pre-affiliate installations
    compatible if an order is created before those tables exist.
    """
    existing_tables = {
        row["name"] for row in cur.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name IN ('affiliate_attributions', 'affiliate_order_rates', 'affiliates')"
        ).fetchall()
    }
    if not {
        "affiliate_attributions", "affiliate_order_rates", "affiliates"
    }.issubset(existing_tables):
        return False
    row = cur.execute("""
        SELECT a.affiliate_id, f.commission_percent
        FROM affiliate_attributions a
        JOIN affiliates f ON f.user_id = a.affiliate_id
        WHERE a.customer_id = ?
    """, (int(user_id),)).fetchone()
    if not row:
        return False
    cur.execute("""
        INSERT OR IGNORE INTO affiliate_order_rates
        (order_id, affiliate_id, customer_id, commission_percent, created_at)
        VALUES (?, ?, ?, ?, ?)
    """, (
        int(order_id), int(row["affiliate_id"]), int(user_id),
        int(row["commission_percent"]), now()
    ))
    return cur.rowcount == 1


def create_order(
    user_id,
    service_id,
    service_name,
    order_type,
    username,
    original_price,
    discount_percent,
    final_price,
    coupon=None,
    volume_gb=None
):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")

    # Streamer-referred customers are full-price unless they are separately
    # registered as active partners in the partner-discount program.
    if _is_affiliate_limited_customer(cur, user_id):
        coupon = None
        discount_percent = 0
        final_price = int(original_price)

    # Orders can be created independently. An approval-required invoice still
    # owns the customer's balance snapshot, so keep that cross-workflow guard.
    open_invoice = cur.execute("""
        SELECT id FROM invoices
        WHERE user_id = ? AND status = 'pending' AND approval_required = 1
        LIMIT 1
    """, (user_id,)).fetchone()
    if open_invoice:
        conn.rollback()
        conn.close()
        raise ValueError("برای این حساب یک فاکتور در انتظار پرداخت وجود دارد؛ ابتدا همان فاکتور را تکمیل کنید.")

    # Validate and consume a coupon in the same transaction as order creation.
    # This prevents races at the usage limit and avoids consuming a coupon if
    # the order itself cannot be inserted.
    if coupon:
        coupon_row = cur.execute("""
            SELECT id, percent FROM coupons
            WHERE code = ? AND active = 1
              AND (expires_at IS NULL OR expires_at = '' OR expires_at >= ?)
              AND (max_uses = 0 OR used_count < max_uses)
        """, (str(coupon).upper(), now())).fetchone()
        if not coupon_row:
            conn.rollback()
            conn.close()
            raise ValueError("کد تخفیف دیگر معتبر نیست یا ظرفیت استفاده از آن تمام شده است.")
        if int(discount_percent) < int(coupon_row["percent"]):
            conn.rollback()
            conn.close()
            raise ValueError("میزان تخفیف سفارش با کد تخفیف مطابقت ندارد.")
        cur.execute("""
            UPDATE coupons SET used_count = used_count + 1
            WHERE id = ? AND active = 1
              AND (max_uses = 0 OR used_count < max_uses)
        """, (coupon_row["id"],))
        if cur.rowcount != 1:
            conn.rollback()
            conn.close()
            raise ValueError("ظرفیت استفاده از کد تخفیف تمام شده است.")

    # New purchases use the wallet/payment amount only. The retired customer
    # ledger is not applied to new orders; historical orders keep their snapshots.
    balance = 0
    expected_total = int(final_price)
    cur.execute("""
        INSERT INTO orders (
            user_id, service_id, service_name, order_type, username,
            original_price, discount_percent, final_price, coupon, volume_gb,
            status, created_at, balance_before, expected_total
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
    """, (
        user_id, service_id, service_name, order_type, username,
        original_price, discount_percent, final_price, coupon,
        int(volume_gb or 0), now(), balance, expected_total
    ))
    order_id = cur.lastrowid
    _snapshot_affiliate_order_rate(cur, user_id, order_id)
    conn.commit()
    conn.close()
    return order_id


def get_order(order_id):
    conn = get_connection()

    row = conn.execute("""
        SELECT *
        FROM orders
        WHERE id = ?
    """, (order_id,)).fetchone()

    conn.close()

    return dict(row) if row else None


def get_pending_orders():
    conn = get_connection()

    rows = conn.execute("""
        SELECT *
        FROM orders
        WHERE status = 'pending'
        ORDER BY id ASC
    """).fetchall()

    conn.close()

    return [dict(row) for row in rows]


def get_pending_payment_invoices():
    """Return manual-payment invoices that have a receipt ready for review."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT *
        FROM invoices
        WHERE status = 'pending'
          AND approval_required = 1
          AND COALESCE(receipt_file_id, '') != ''
        ORDER BY id ASC
    """).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_due_receipt_orders(delay_minutes=0, limit=50):
    """Return pending card orders whose receipt has reached its auto-approval delay."""
    delay_minutes = max(0, min(int(delay_minutes), 525600))
    conn = get_connection()
    rows = conn.execute("""
        SELECT *
        FROM orders
        WHERE status = 'pending'
          AND COALESCE(receipt_file_id, '') != ''
          AND receipt_submitted_at IS NOT NULL
          AND julianday('now', 'localtime') >=
              julianday(receipt_submitted_at) + (? / 1440.0)
        ORDER BY receipt_submitted_at ASC, id ASC
        LIMIT ?
    """, (delay_minutes, max(1, int(limit)))).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_orders_count():
    conn = get_connection()

    row = conn.execute(
        "SELECT COUNT(*) AS count FROM orders"
    ).fetchone()

    conn.close()

    return row["count"]


def _reserve_payment_receipt(cur, file_id, file_unique_id, source_type, source_id):
    """Reserve one Telegram payment image globally so it cannot pay twice."""
    unique_id = str(file_unique_id or "").strip()
    file_id = str(file_id or "").strip()
    token = f"unique:{unique_id}" if unique_id else (f"file:{file_id}" if file_id else "")
    if not token:
        return False
    cur.execute("""
        INSERT OR IGNORE INTO used_payment_receipts
        (receipt_unique_id, source_type, source_id, created_at)
        VALUES (?, ?, ?, ?)
    """, (token, str(source_type), int(source_id), now()))
    return cur.rowcount == 1


def set_receipt(order_id, file_id, file_unique_id=None):
    if not str(file_id or "").strip():
        return False
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    order = cur.execute(
        "SELECT status, receipt_file_id FROM orders WHERE id = ?",
        (order_id,)
    ).fetchone()
    if (not order or order["status"] != "pending"
            or str(order["receipt_file_id"] or "").strip()):
        conn.rollback()
        conn.close()
        return False
    if not _reserve_payment_receipt(
        cur, file_id, file_unique_id, "order", order_id
    ):
        conn.rollback()
        conn.close()
        return False
    cur.execute("""
        UPDATE orders
        SET receipt_file_id = ?, receipt_submitted_at = ?
        WHERE id = ? AND status = 'pending'
    """, (file_id, now(), order_id))
    changed = cur.rowcount
    if changed:
        conn.commit()
    else:
        conn.rollback()
    conn.close()
    return bool(changed)


def approve_order(order_id, created_by=None):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    row = cur.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if (not row or row["status"] != "pending"
            or not str(row["receipt_file_id"] or "").strip()):
        conn.rollback()
        conn.close()
        return False
    order = dict(row)
    cur.execute("""
        UPDATE orders SET status = 'approved', approved_at = ?
        WHERE id = ? AND status = 'pending'
    """, (now(), order_id))
    if cur.rowcount != 1:
        conn.rollback()
        conn.close()
        return False
    old_balance = int(order.get("balance_before") or 0)
    current_row = cur.execute(
        "SELECT COALESCE(SUM(amount), 0) AS balance FROM customer_ledger WHERE user_id = ?",
        (order["user_id"],)
    ).fetchone()
    current_balance = int(current_row["balance"] or 0)
    if old_balance > 0 and current_balance > 0:
        settlement = -min(old_balance, current_balance)
    elif old_balance < 0 and current_balance < 0:
        settlement = min(-old_balance, -current_balance, int(order["final_price"]))
    else:
        settlement = 0
    if settlement:
        cur.execute("""
            INSERT INTO customer_ledger (user_id, amount, description, created_at, created_by)
            VALUES (?, ?, ?, ?, ?)
        """, (order["user_id"], settlement,
              "تسویه مانده حساب در سفارش #" + str(order_id), now(), created_by))

    # Wallet bonuses are granted only by wallet top-up invoices, not VPN orders.

    # Any unused credit/debt becomes available to the remaining pending orders.
    _rebalance_pending_order_balances(cur, order["user_id"])
    conn.commit()
    conn.close()
    return True


def reject_order(order_id):
    """Reject and permanently remove a pending order and its stored receipt."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    row = cur.execute(
        "SELECT status, coupon, user_id FROM orders WHERE id = ?",
        (order_id,)
    ).fetchone()
    if not row or row["status"] != "pending":
        conn.rollback()
        conn.close()
        return False

    if row["coupon"]:
        cur.execute("""
            UPDATE coupons
            SET used_count = MAX(0, used_count - 1)
            WHERE code = ?
        """, (str(row["coupon"]).upper(),))

    cur.execute("DELETE FROM orders WHERE id = ? AND status = 'pending'", (order_id,))
    if cur.rowcount != 1:
        conn.rollback()
        conn.close()
        return False

    _rebalance_pending_order_balances(cur, row["user_id"])
    conn.commit()
    conn.close()
    return True


def get_user_orders(user_id):
    conn = get_connection()

    rows = conn.execute("""
        SELECT *
        FROM orders
        WHERE user_id = ?
        ORDER BY id DESC
    """, (user_id,)).fetchall()

    conn.close()

    return [dict(row) for row in rows]


def save_subscription(
    user_id,
    order_id,
    service_name,
    username,
    subscription_url=None,
    config_text=None
):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")

    # A single order can activate only one subscription. This also makes
    # repeated admin clicks / retries idempotent.
    if order_id is not None:
        existing = cur.execute(
            "SELECT id FROM subscriptions WHERE order_id = ? ORDER BY id ASC LIMIT 1",
            (order_id,)
        ).fetchone()
        if existing:
            conn.commit()
            conn.close()
            return int(existing["id"])

    cur.execute("""
        INSERT INTO subscriptions (
            user_id,
            order_id,
            service_name,
            username,
            subscription_url,
            config_text,
            status,
            created_at,
            updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)
    """, (
        user_id,
        order_id,
        service_name,
        username,
        subscription_url,
        config_text,
        now(),
        now()
    ))

    subscription_id = cur.lastrowid

    conn.commit()
    conn.close()

    return subscription_id


def get_user_subscriptions(user_id, include_hidden=False):
    """Return the user's visible subscriptions; admins may request hidden history."""
    conn = get_connection()
    visibility = "" if include_hidden else "AND COALESCE(hidden, 0) = 0"

    rows = conn.execute(f"""
        SELECT *
        FROM subscriptions
        WHERE user_id = ?
          AND LOWER(COALESCE(status, '')) != 'deleted'
          {visibility}
        ORDER BY id DESC
    """, (user_id,)).fetchall()

    conn.close()

    return [dict(row) for row in rows]


def get_active_subscriptions():
    """Return active subscriptions with their owner IDs for background checks."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT s.* FROM subscriptions s
        WHERE s.status = 'active' AND s.subscription_url IS NOT NULL
          AND TRIM(s.subscription_url) != ''
          AND s.id = (
              SELECT MAX(s2.id) FROM subscriptions s2
              WHERE s2.user_id = s.user_id AND s2.username = s.username
                AND s2.status = 'active'
          )
          AND NOT EXISTS (
              SELECT 1 FROM free_test_claims ft
              WHERE ft.subscription_id = s.id
          )
        ORDER BY s.user_id, s.id
    """).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_subscription(subscription_id):
    conn = get_connection()

    row = conn.execute("""
        SELECT *
        FROM subscriptions
        WHERE id = ?
    """, (subscription_id,)).fetchone()

    conn.close()

    return dict(row) if row else None

def get_subscription_by_order(order_id):
    conn = get_connection()
    row = conn.execute("""
        SELECT * FROM subscriptions
        WHERE order_id = ?
        ORDER BY id ASC
        LIMIT 1
    """, (order_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_subscription_status(subscription_id, status):
    conn = get_connection()

    conn.execute("""
        UPDATE subscriptions
        SET status = ?,
            updated_at = ?
        WHERE id = ?
    """, (
        status,
        now(),
        subscription_id
    ))

    conn.commit()
    conn.close()




def delete_pending_order(order_id, user_id=None):
    """Atomically delete only an unapproved pending order."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    sql = "SELECT user_id, coupon FROM orders WHERE id = ? AND status = 'pending'"
    params = [order_id]
    if user_id is not None:
        sql += " AND user_id = ?"
        params.append(user_id)
    order = cur.execute(sql, params).fetchone()
    if not order:
        conn.rollback()
        conn.close()
        return False
    if order["coupon"]:
        cur.execute(
            "UPDATE coupons SET used_count = MAX(0, used_count - 1) WHERE code = ?",
            (str(order["coupon"]).upper(),)
        )
    cur.execute("DELETE FROM orders WHERE id = ? AND status = 'pending'", (order_id,))
    deleted = cur.rowcount == 1
    if deleted:
        _rebalance_pending_order_balances(cur, order["user_id"])
    conn.commit()
    conn.close()
    return deleted


def delete_order(order_id):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    order = cur.execute(
        "SELECT status, coupon, user_id FROM orders WHERE id = ?",
        (order_id,)
    ).fetchone()

    if not order:
        conn.rollback()
        conn.close()
        return False

    # Deleting an order must not silently erase a still-active VPN subscription.
    # Keep the Hermes subscription record and detach it from the deleted history.
    cur.execute(
        "UPDATE subscriptions SET order_id = NULL WHERE order_id = ? AND LOWER(COALESCE(status, '')) != 'deleted'",
        (order_id,)
    )
    # Already-deleted local rows can be discarded with their order history.
    cur.execute(
        "DELETE FROM subscriptions WHERE order_id = ? AND LOWER(COALESCE(status, '')) = 'deleted'",
        (order_id,)
    )

    # A pending order reserves one coupon use. Releasing/deleting that order
    # must return the reservation so abandoned orders do not exhaust coupons.
    if order["status"] == "pending" and order["coupon"]:
        cur.execute("""
            UPDATE coupons
            SET used_count = MAX(0, used_count - 1)
            WHERE code = ?
        """, (str(order["coupon"]).upper(),))

    cur.execute("DELETE FROM orders WHERE id = ?", (order_id,))
    deleted = cur.rowcount == 1
    if deleted and order["status"] == "pending":
        _rebalance_pending_order_balances(cur, order["user_id"])
    conn.commit()
    conn.close()
    return deleted


def update_order_status(order_id, status):
    if status == "approved":
        return approve_order(order_id)
    if status == "rejected":
        return reject_order(order_id)
    if status != "pending":
        raise ValueError("وضعیت سفارش نامعتبر است.")

    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    order = cur.execute(
        "SELECT status, coupon, user_id FROM orders WHERE id = ?",
        (order_id,)
    ).fetchone()
    if not order:
        conn.rollback()
        conn.close()
        return False
    if order["status"] == "pending":
        conn.commit()
        conn.close()
        return True
    if order["status"] != "rejected":
        conn.rollback()
        conn.close()
        return False

    # Reopening a rejected order must reserve its coupon use again.
    if order["coupon"]:
        coupon = cur.execute("""
            SELECT id FROM coupons
            WHERE code = ? AND active = 1
              AND (expires_at IS NULL OR expires_at = '' OR expires_at >= ?)
              AND (max_uses = 0 OR used_count < max_uses)
        """, (str(order["coupon"]).upper(), now())).fetchone()
        if not coupon:
            conn.rollback()
            conn.close()
            return False
        cur.execute("""
            UPDATE coupons SET used_count = used_count + 1
            WHERE id = ? AND active = 1
              AND (max_uses = 0 OR used_count < max_uses)
        """, (coupon["id"],))
        if cur.rowcount != 1:
            conn.rollback()
            conn.close()
            return False

    cur.execute("""
        UPDATE orders SET status = 'pending'
        WHERE id = ? AND status = 'rejected'
    """, (order_id,))
    changed = cur.rowcount
    if changed:
        _rebalance_pending_order_balances(cur, order["user_id"])
    conn.commit()
    conn.close()
    return bool(changed)


def delete_subscription(subscription_id, user_id=None):
    """Hide a customer's account from their list; admins may physically remove a row."""
    conn = get_connection()
    if user_id is None:
        cur = conn.execute(
            "DELETE FROM subscriptions WHERE id = ?",
            (subscription_id,)
        )
        deleted = cur.rowcount == 1
    else:
        row = conn.execute(
            "SELECT username FROM subscriptions WHERE id = ? AND user_id = ?",
            (subscription_id, user_id)
        ).fetchone()
        if not row:
            conn.close()
            return False
        username = str(row["username"] or "").strip()
        if username:
            cur = conn.execute(
                """
                UPDATE subscriptions
                SET hidden = 1, updated_at = ?
                WHERE user_id = ? AND LOWER(username) = LOWER(?)
                """,
                (now(), user_id, username)
            )
        else:
            cur = conn.execute(
                """
                UPDATE subscriptions SET hidden = 1, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (now(), subscription_id, user_id)
            )
        deleted = cur.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def update_subscription_fields(
    subscription_id,
    service_name=None,
    username=None,
    config_text=None,
    subscription_url=None,
    status=None
):
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM subscriptions WHERE id = ?",
        (subscription_id,)
    ).fetchone()

    if not row:
        conn.close()
        return False

    s = dict(row)
    conn.execute("""
        UPDATE subscriptions
        SET service_name = ?,
            username = ?,
            config_text = ?,
            subscription_url = ?,
            status = ?,
            updated_at = ?
        WHERE id = ?
    """, (
        service_name if service_name is not None else s["service_name"],
        username if username is not None else s["username"],
        config_text if config_text is not None else s["config_text"],
        subscription_url if subscription_url is not None else s["subscription_url"],
        status if status is not None else s["status"],
        now(),
        subscription_id
    ))
    conn.commit()
    conn.close()
    return True

def create_coupon(
    code,
    percent,
    max_uses=0,
    expires_at=None
):
    conn = get_connection()

    try:
        conn.execute("""
            INSERT INTO coupons (
                code,
                percent,
                max_uses,
                expires_at,
                active
            )
            VALUES (?, ?, ?, ?, 1)
        """, (
            code.upper(),
            percent,
            max_uses,
            expires_at
        ))

        conn.commit()

        result = True

    except sqlite3.IntegrityError:
        result = False

    conn.close()

    return result


def get_coupon(code):
    conn = get_connection()
    row = conn.execute("""
        SELECT * FROM coupons
        WHERE code = ? AND active = 1
          AND (expires_at IS NULL OR expires_at = '' OR expires_at >= ?)
          AND (max_uses = 0 OR used_count < max_uses)
    """, (code.upper(), now())).fetchone()
    conn.close()
    return dict(row) if row else None


def use_coupon(code):
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    row = cur.execute("""
        SELECT * FROM coupons
        WHERE code = ? AND active = 1
          AND (expires_at IS NULL OR expires_at = '' OR expires_at >= ?)
          AND (max_uses = 0 OR used_count < max_uses)
    """, (code.upper(), now())).fetchone()
    if not row:
        conn.rollback()
        conn.close()
        return False
    cur.execute("""
        UPDATE coupons SET used_count = used_count + 1
        WHERE id = ? AND active = 1
          AND (max_uses = 0 OR used_count < max_uses)
    """, (row["id"],))
    ok = cur.rowcount == 1
    if ok:
        conn.commit()
    else:
        conn.rollback()
    conn.close()
    return ok


def deactivate_coupon(code):
    conn = get_connection()

    conn.execute("""
        UPDATE coupons
        SET active = 0
        WHERE code = ?
    """, (code.upper(),))

    conn.commit()
    conn.close()


def set_setting(key, value):
    conn = get_connection()

    conn.execute("""
        INSERT INTO settings (key, value)
        VALUES (?, ?)
        ON CONFLICT(key)
        DO UPDATE SET value = excluded.value
    """, (
        key,
        str(value)
    ))

    conn.commit()
    conn.close()


def get_setting(key, default=None):
    conn = get_connection()

    row = conn.execute("""
        SELECT value
        FROM settings
        WHERE key = ?
    """, (key,)).fetchone()

    conn.close()

    if not row:
        return default

    return row["value"]


def get_referrer(user_id):
    conn = get_connection()

    row = conn.execute("""
        SELECT referral_by
        FROM users
        WHERE id = ?
    """, (user_id,)).fetchone()

    conn.close()

    if not row:
        return None

    return row["referral_by"]


def record_successful_referral(
    inviter_id,
    invited_id,
    order_id
):
    conn = get_connection()

    try:
        conn.execute("""
            INSERT INTO referral_success (
                inviter_id,
                invited_id,
                order_id,
                created_at
            )
            VALUES (?, ?, ?, ?)
        """, (
            inviter_id,
            invited_id,
            order_id,
            now()
        ))

        conn.execute("""
            UPDATE users
            SET referral_success = referral_success + 1
            WHERE id = ?
        """, (inviter_id,))

        conn.commit()

        result = True

    except sqlite3.IntegrityError:
        result = False

    conn.close()

    return result


def get_referral_count(user_id):
    # The users counter is incremented transactionally with each unique
    # referral and is also the value reset_user_info clears.
    conn = get_connection()
    row = conn.execute(
        "SELECT referral_success FROM users WHERE id = ?",
        (user_id,)
    ).fetchone()
    conn.close()
    return int(row["referral_success"] or 0) if row else 0


def get_referral_reward_count(user_id):
    conn = get_connection()

    row = conn.execute("""
        SELECT COUNT(*) AS count
        FROM referral_rewards
        WHERE user_id = ?
    """, (user_id,)).fetchone()

    conn.close()

    return row["count"]


def create_referral_reward(user_id):
    conn = get_connection()

    cur = conn.cursor()

    cur.execute("""
        INSERT INTO referral_rewards (
            user_id,
            volume_gb,
            status,
            created_at
        )
        VALUES (?, 10, 'pending', ?)
    """, (
        user_id,
        now()
    ))

    reward_id = cur.lastrowid

    conn.commit()
    conn.close()

    return reward_id


def get_pending_rewards():
    conn = get_connection()

    rows = conn.execute("""
        SELECT *
        FROM referral_rewards
        WHERE status = 'pending'
        ORDER BY id ASC
    """).fetchall()

    conn.close()

    return [dict(row) for row in rows]


def mark_reward_applied(reward_id):
    conn = get_connection()

    conn.execute("""
        UPDATE referral_rewards
        SET status = 'applied',
            applied_at = ?
        WHERE id = ?
    """, (
        now(),
        reward_id
    ))

    conn.commit()
    conn.close()


def get_low_volume_warned(user_id):
    conn = get_connection()

    row = conn.execute("""
        SELECT low_volume_warned
        FROM users
        WHERE id = ?
    """, (user_id,)).fetchone()

    conn.close()

    return bool(row["low_volume_warned"]) if row else False


def set_low_volume_warned(user_id):
    conn = get_connection()

    conn.execute("""
        UPDATE users
        SET low_volume_warned = 1
        WHERE id = ?
    """, (user_id,))

    conn.commit()
    conn.close()


def reset_low_volume_warning(user_id):
    conn = get_connection()

    conn.execute("""
        UPDATE users
        SET low_volume_warned = 0
        WHERE id = ?
    """, (user_id,))

    conn.commit()
    conn.close()



def get_users_page(offset=0, limit=10):
    conn = get_connection()

    rows = conn.execute("""
        SELECT id, username, first_name, joined_at
        FROM users
        ORDER BY joined_at DESC
        LIMIT ? OFFSET ?
    """, (limit, offset)).fetchall()

    conn.close()

    return [dict(row) for row in rows]


def get_tutorials(active_only=True):
    conn = get_connection()

    if active_only:
        rows = conn.execute("""
            SELECT *
            FROM tutorials
            WHERE active = 1
            ORDER BY sort_order ASC, id ASC
        """).fetchall()
    else:
        rows = conn.execute("""
            SELECT *
            FROM tutorials
            ORDER BY sort_order ASC, id ASC
        """).fetchall()

    conn.close()

    return [dict(row) for row in rows]


def get_tutorial(tutorial_id):
    conn = get_connection()

    row = conn.execute("""
        SELECT *
        FROM tutorials
        WHERE id = ?
    """, (tutorial_id,)).fetchone()

    conn.close()

    return dict(row) if row else None


def get_tutorial_by_key(key):
    conn = get_connection()

    row = conn.execute("""
        SELECT *
        FROM tutorials
        WHERE key = ?
    """, (key,)).fetchone()

    conn.close()

    return dict(row) if row else None


def update_tutorial_field(tutorial_id, field, value):
    allowed = {
        "title",
        "body_text",
        "file_id",
        "video_file_id",
        "sort_order",
        "active"
    }

    if field not in allowed:
        return False

    conn = get_connection()

    conn.execute(
        f"UPDATE tutorials SET {field} = ? WHERE id = ?",
        (value, tutorial_id)
    )

    conn.commit()
    conn.close()

    return True


def add_tutorial(key, title, body_text=""):
    conn = get_connection()
    cur = conn.cursor()

    row = cur.execute(
        "SELECT COALESCE(MAX(sort_order), 0) AS m FROM tutorials"
    ).fetchone()

    order = int(row["m"]) + 1

    try:
        cur.execute("""
            INSERT INTO tutorials (
                key, title, body_text, sort_order, active
            ) VALUES (?, ?, ?, ?, 1)
        """, (key, title, body_text, order))

        tutorial_id = cur.lastrowid
        conn.commit()
        conn.close()
        return tutorial_id

    except sqlite3.IntegrityError:
        conn.close()
        return None


def toggle_tutorial(tutorial_id):
    conn = get_connection()

    row = conn.execute(
        "SELECT active FROM tutorials WHERE id = ?",
        (tutorial_id,)
    ).fetchone()

    if not row:
        conn.close()
        return False

    new_value = 0 if row["active"] else 1

    conn.execute(
        "UPDATE tutorials SET active = ? WHERE id = ?",
        (new_value, tutorial_id)
    )

    conn.commit()
    conn.close()

    return bool(new_value)


def delete_tutorial(tutorial_id):
    conn = get_connection()

    conn.execute(
        "DELETE FROM tutorials WHERE id = ?",
        (tutorial_id,)
    )

    conn.commit()
    conn.close()


def get_user_orders_admin(user_id):
    """alias - same as get_user_orders"""
    return get_user_orders(user_id)


def delete_user_subscriptions(user_id):
    conn = get_connection()
    conn.execute(
        "DELETE FROM subscriptions WHERE user_id = ?",
        (user_id,)
    )
    conn.commit()
    conn.close()
    return True


def reset_user_info(user_id):
    """
    ریست اطلاعات کاربر:
    - اشتراک‌ها حذف می‌شوند
    - هشدار حجم کم صفر می‌شود
    - شمارنده‌های دعوت صفر می‌شود
    سفارش‌ها برای تاریخچه نگه داشته می‌شوند.
    """
    conn = get_connection()
    cur = conn.cursor()

    cur.execute(
        "DELETE FROM subscriptions WHERE user_id = ?",
        (user_id,)
    )

    cur.execute("""
        UPDATE users
        SET referral_success = 0,
            referral_reward_count = 0,
            low_volume_warned = 0
        WHERE id = ?
    """, (user_id,))

    # Remove the matching referral rows too, otherwise the UNIQUE key blocks
    # those invited users from being counted again after an intentional reset.
    cur.execute("DELETE FROM referral_success WHERE inviter_id = ?", (user_id,))
    cur.execute(
        "DELETE FROM referral_rewards WHERE user_id = ? AND status = 'pending'",
        (user_id,)
    )

    conn.commit()
    conn.close()
    return True


# Customer ledger: positive balance means customer owes money; negative means
# the customer has credit. Every movement is immutable and timestamped.
def _setting_value(cur, key, default):
    row = cur.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def _setting_enabled(cur, key, default=True):
    fallback = "1" if default else "0"
    value = str(_setting_value(cur, key, fallback) or "").strip().lower()
    return value in ("1", "true", "yes", "on", "enabled")


def _setting_percent(cur, key, default):
    try:
        value = int(_setting_value(cur, key, default))
    except (TypeError, ValueError):
        value = int(default)
    return max(0, min(100, value))


def _is_affiliate_referred(cur, user_id):
    """True when this customer entered through an affiliate link."""
    exists = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'affiliate_attributions'"
    ).fetchone()
    if not exists:
        return False
    return bool(cur.execute(
        "SELECT 1 FROM affiliate_attributions WHERE customer_id = ? LIMIT 1",
        (int(user_id),)
    ).fetchone())


def _is_affiliate_limited_customer(cur, user_id):
    """Affiliate-referred customers have no promotions unless they are active partners."""
    if not _is_affiliate_referred(cur, user_id):
        return False
    partners_table = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'partners'"
    ).fetchone()
    if not partners_table:
        return True
    is_active_partner = cur.execute(
        "SELECT 1 FROM partners WHERE user_id = ? AND active = 1 LIMIT 1",
        (int(user_id),)
    ).fetchone()
    return not bool(is_active_partner)


def get_wallet_bonus_percent(user_id=None):
    """Return wallet reward rate, preserving full benefits for active partners."""
    conn = get_connection()
    cur = conn.cursor()
    enabled = _setting_enabled(cur, "wallet_bonus_enabled", True)
    affiliate_limited = user_id is not None and _is_affiliate_limited_customer(cur, user_id)
    percent = _setting_percent(cur, "wallet_bonus_percent", 10) if enabled and not affiliate_limited else 0
    conn.close()
    return percent


def is_affiliate_referred(user_id):
    """Whether this user is permanently attributed to an affiliate."""
    conn = get_connection()
    cur = conn.cursor()
    result = _is_affiliate_referred(cur, user_id)
    conn.close()
    return result


def is_affiliate_limited_customer(user_id):
    """Whether affiliate attribution restricts this user's promotions; active partners are exempt."""
    conn = get_connection()
    cur = conn.cursor()
    result = _is_affiliate_limited_customer(cur, user_id)
    conn.close()
    return result


def get_partner_discount_percent(user_id):
    """Return the normal partner discount, including for partners referred by streamers."""
    conn = get_connection()
    cur = conn.cursor()
    is_active_partner = cur.execute(
        "SELECT 1 FROM partners WHERE user_id = ? AND active = 1",
        (int(user_id),)
    ).fetchone()
    enabled = _setting_enabled(cur, "partner_discount_enabled", True)
    percent = _setting_percent(cur, "partner_discount_percent", 15) if is_active_partner and enabled else 0
    conn.close()
    return percent


def get_wallet_balance(user_id):
    conn = get_connection()
    row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS balance FROM wallet_transactions WHERE user_id = ?",
        (user_id,)
    ).fetchone()
    conn.close()
    return int(row["balance"] or 0)


def get_wallet_transactions(user_id, limit=30, offset=0):
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM wallet_transactions WHERE user_id = ? ORDER BY id DESC LIMIT ? OFFSET ?",
        (user_id, max(1, int(limit)), max(0, int(offset)))
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def adjust_wallet_balance(user_id, amount, reason, created_by):
    """Record a manual wallet credit/debit with an auditable reason."""
    amount = int(amount)
    reason = str(reason or "").strip()
    if amount == 0:
        raise ValueError("مبلغ تغییر موجودی نمی‌تواند صفر باشد.")
    if len(reason) < 3:
        raise ValueError("دلیل تغییر موجودی باید حداقل ۳ نویسه باشد.")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    cur.execute(
        """
        INSERT INTO wallet_transactions
        (user_id, amount, transaction_type, description, created_at, created_by)
        VALUES (?, ?, 'admin_adjustment', ?, ?, ?)
        """,
        (int(user_id), amount, f"اصلاح دستی موجودی: {reason[:300]}", now(), int(created_by)),
    )
    entry_id = cur.lastrowid
    conn.commit()
    conn.close()
    return entry_id


def add_partner(user_id, created_by=None):
    conn = get_connection()
    conn.execute("""
        INSERT INTO partners (user_id, active, created_at, created_by)
        VALUES (?, 1, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET active = 1, created_by = excluded.created_by
    """, (int(user_id), now(), created_by))
    conn.commit()
    conn.close()
    return True


def remove_partner(user_id):
    conn = get_connection()
    cur = conn.execute("DELETE FROM partners WHERE user_id = ?", (int(user_id),))
    conn.commit()
    conn.close()
    return cur.rowcount > 0


def is_partner(user_id):
    conn = get_connection()
    row = conn.execute(
        "SELECT 1 FROM partners WHERE user_id = ? AND active = 1",
        (int(user_id),)
    ).fetchone()
    conn.close()
    return bool(row)


def get_partners():
    conn = get_connection()
    rows = conn.execute(
        "SELECT user_id, created_at FROM partners WHERE active = 1 ORDER BY created_at DESC"
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def create_wallet_order(user_id, service_id, service_name, order_type, username,
                        original_price, discount_percent, final_price, coupon=None,
                        volume_gb=None):
    """Create an already-paid wallet order and debit its exact due amount atomically."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    try:
        # Apply streamer restrictions only when the customer is not an active partner.
        if _is_affiliate_limited_customer(cur, user_id):
            coupon = None
            discount_percent = 0
            final_price = int(original_price)

        pending_order = cur.execute(
            "SELECT id FROM orders WHERE user_id = ? AND status = 'pending' LIMIT 1",
            (user_id,)
        ).fetchone()
        pending_invoice = cur.execute("""
            SELECT id FROM invoices
            WHERE user_id = ? AND status = 'pending' AND approval_required = 1
            LIMIT 1
        """, (user_id,)).fetchone()
        if pending_order or pending_invoice:
            raise ValueError("یک سفارش یا پرداخت در انتظار دارید؛ ابتدا آن را تکمیل کنید.")

        if coupon:
            coupon_row = cur.execute("""
                SELECT id, percent FROM coupons
                WHERE code = ? AND active = 1
                  AND (expires_at IS NULL OR expires_at = '' OR expires_at >= ?)
                  AND (max_uses = 0 OR used_count < max_uses)
            """, (str(coupon).upper(), now())).fetchone()
            if not coupon_row or int(discount_percent) < int(coupon_row["percent"]):
                raise ValueError("کد تخفیف دیگر معتبر نیست.")
            cur.execute("""
                UPDATE coupons SET used_count = used_count + 1
                WHERE id = ? AND active = 1 AND (max_uses = 0 OR used_count < max_uses)
            """, (coupon_row["id"],))
            if cur.rowcount != 1:
                raise ValueError("ظرفیت استفاده از کد تخفیف تمام شده است.")

        # The old customer-ledger system is retired. Wallet purchases must
        # debit only the displayed, discounted order price.
        balance_before = 0
        due = int(final_price)
        if due < 0:
            raise ValueError("مبلغ سفارش معتبر نیست.")
        wallet_row = cur.execute(
            "SELECT COALESCE(SUM(amount), 0) AS balance FROM wallet_transactions WHERE user_id = ?",
            (user_id,)
        ).fetchone()
        wallet_balance = int(wallet_row["balance"] or 0)
        if wallet_balance < due:
            raise ValueError(f"موجودی کیف پول کافی نیست. مبلغ لازم: {due:,} تومان | موجودی: {wallet_balance:,} تومان")

        cur.execute("""
            INSERT INTO orders (
                user_id, service_id, service_name, order_type, username,
                original_price, discount_percent, final_price, coupon, volume_gb,
                status, created_at, approved_at, balance_before, expected_total,
                payment_method, receipt_file_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'approved', ?, ?, ?, ?, 'wallet', 'WALLET')
        """, (user_id, service_id, service_name, order_type, username,
              original_price, discount_percent, final_price, coupon, int(volume_gb or 0),
              now(), now(), balance_before, due))
        order_id = cur.lastrowid
        _snapshot_affiliate_order_rate(cur, user_id, order_id)

        if due:
            cur.execute("""
                INSERT INTO wallet_transactions
                (user_id, amount, transaction_type, description, reference_type, reference_id, created_at)
                VALUES (?, ?, 'debit', ?, 'order', ?, ?)
            """, (user_id, -due, f"پرداخت سفارش #{order_id} از کیف پول", order_id, now()))

        conn.commit()
        return order_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()



def credit_order_cashback(order_id, created_by=None):
    """Credit the configured purchase cashback once, after a live subscription exists.

    The configured cashback applies only to successful card-paid purchases.
    Wallet-paid orders are excluded. A linked, non-deleted subscription is
    required so merely approving a card receipt can never earn cashback.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    try:
        order = cur.execute(
            """
            SELECT user_id, status, expected_total, final_price, payment_method
            FROM orders WHERE id = ?
            """,
            (int(order_id),)
        ).fetchone()
        if (
            not order
            or str(order["status"]).lower() not in ("approved", "completed")
            or str(order["payment_method"] or "card").lower() != "card"
        ):
            conn.rollback()
            return 0

        subscription = cur.execute(
            """
            SELECT 1 FROM subscriptions
            WHERE order_id = ?
              AND LOWER(COALESCE(status, '')) != 'deleted'
            LIMIT 1
            """,
            (int(order_id),)
        ).fetchone()
        if not subscription:
            conn.rollback()
            return 0

        # Streamer-referred customers receive no cashback unless registered as partners.
        if _is_affiliate_limited_customer(cur, order["user_id"]):
            conn.commit()
            return 0

        if not _setting_enabled(cur, "wallet_bonus_enabled", True):
            conn.commit()
            return 0
        percent = _setting_percent(cur, "wallet_bonus_percent", 10)

        # expected_total is the actual amount charged after discounts;
        # final_price is retained as a fallback for older order records.
        paid_amount = max(
            0,
            int(order["expected_total"] or order["final_price"] or 0)
        )
        cashback = paid_amount * percent // 100
        if cashback <= 0:
            conn.commit()
            return 0

        cur.execute(
            """
            INSERT OR IGNORE INTO wallet_transactions
            (user_id, amount, transaction_type, description,
             reference_type, reference_id, created_at, created_by)
            VALUES (?, ?, 'cashback', ?, 'order', ?, ?, ?)
            """,
            (
                int(order["user_id"]),
                cashback,
                f"پاداش {percent}٪ خرید سفارش #{int(order_id)}",
                int(order_id),
                now(),
                created_by,
            )
        )
        credited = cur.rowcount == 1
        conn.commit()
        return cashback if credited else 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def refund_wallet_order(order_id, reason="بازگشت وجه به‌دلیل ناموفق بودن ساخت سرویس"):
    """Credit a failed, already-paid order to the wallet exactly once.

    Works for both wallet-paid orders (reversing the debit) and card-paid
    orders (issuing wallet credit). The unique wallet reference index makes
    retries idempotent.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    order = cur.execute(
        "SELECT user_id, expected_total, payment_method, coupon, status FROM orders WHERE id = ?",
        (order_id,)
    ).fetchone()
    if not order:
        conn.rollback()
        conn.close()
        return False

    already_refunded = cur.execute("""
        SELECT 1 FROM wallet_transactions
        WHERE reference_type = 'order' AND reference_id = ?
          AND transaction_type = 'refund'
        LIMIT 1
    """, (order_id,)).fetchone() is not None
    if already_refunded:
        # Repair the visible order state if an earlier run credited the wallet
        # but stopped before updating the order record.
        cur.execute(
            "UPDATE orders SET status = 'refunded' WHERE id = ? AND status IN ('approved', 'completed')",
            (order_id,)
        )
        conn.commit()
        conn.close()
        return True

    if order["status"] not in ("approved", "completed"):
        conn.rollback()
        conn.close()
        return False

    amount = max(0, int(order["expected_total"] or 0))
    # Record even a zero-value refund so retries remain idempotent and any
    # reserved coupon use can be released exactly once.
    cur.execute("""
        INSERT OR IGNORE INTO wallet_transactions
        (user_id, amount, transaction_type, description, reference_type, reference_id, created_at)
        VALUES (?, ?, 'refund', ?, 'order', ?, ?)
    """, (order["user_id"], amount, f"{reason} | سفارش #{order_id}", order_id, now()))
    changed = cur.rowcount == 1
    if changed and order["coupon"]:
        cur.execute("""
            UPDATE coupons SET used_count = MAX(0, used_count - 1)
            WHERE code = ?
        """, (str(order["coupon"]).upper(),))

    if changed:
        cur.execute(
            "UPDATE orders SET status = 'refunded' WHERE id = ? AND status IN ('approved', 'completed')",
            (order_id,)
        )
    conn.commit()
    conn.close()
    return changed


def create_wallet_topup_invoice(user_id, amount):
    amount = int(amount)
    if amount <= 0:
        raise ValueError("مبلغ شارژ باید بیشتر از صفر باشد.")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    pending_order = cur.execute(
        "SELECT id FROM orders WHERE user_id = ? AND status = 'pending' LIMIT 1",
        (user_id,)
    ).fetchone()
    pending = cur.execute("""
        SELECT id FROM invoices
        WHERE user_id = ? AND status = 'pending' AND approval_required = 1
        LIMIT 1
    """, (user_id,)).fetchone()
    if pending_order or pending:
        conn.rollback()
        conn.close()
        raise ValueError("یک پرداخت در انتظار بررسی دارید؛ ابتدا همان پرداخت را تکمیل کنید.")
    bonus_percent = (
        _setting_percent(cur, "wallet_bonus_percent", 10)
        if _setting_enabled(cur, "wallet_bonus_enabled", True)
        and not _is_affiliate_limited_customer(cur, user_id)
        else 0
    )
    cur.execute("""
        INSERT INTO invoices
        (user_id, title, description, base_amount, balance_before, total_amount,
         status, created_at, approval_required, paid_amount, invoice_type, bonus_percent)
        VALUES (?, 'شارژ کیف پول', 'شارژ کیف پول به‌همراه هدیه وفاداری', ?, 0, ?,
                'pending', ?, 1, 0, 'wallet_topup', ?)
    """, (user_id, amount, amount, now(), bonus_percent))
    invoice_id = cur.lastrowid
    conn.commit()
    conn.close()
    return invoice_id


def get_customer_balance(user_id):
    conn = get_connection()
    row = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS balance FROM customer_ledger WHERE user_id = ?",
        (user_id,)
    ).fetchone()
    conn.close()
    return int(row["balance"] or 0)

def get_available_customer_balance(user_id):
    """Return account balance not already allocated to existing pending orders."""
    conn = get_connection()
    row = conn.execute("""
        SELECT
            COALESCE((
                SELECT SUM(amount) FROM customer_ledger WHERE user_id = ?
            ), 0) -
            COALESCE((
                SELECT SUM(balance_before) FROM orders
                WHERE user_id = ? AND status = 'pending'
            ), 0) AS balance
    """, (user_id, user_id)).fetchone()
    conn.close()
    return int(row["balance"] or 0)



def add_customer_ledger_entry(user_id, amount, description, created_by=None):
    amount = int(amount)
    if amount == 0:
        raise ValueError("مبلغ گردش حساب نمی‌تواند صفر باشد.")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    cur.execute("""
        INSERT INTO customer_ledger (user_id, amount, description, created_at, created_by)
        VALUES (?, ?, ?, ?, ?)
    """, (user_id, amount, str(description).strip(), now(), created_by))
    entry_id = cur.lastrowid
    _rebalance_pending_order_balances(cur, user_id)
    conn.commit()
    conn.close()
    return entry_id


def get_customer_ledger(user_id, limit=30):
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM customer_ledger WHERE user_id = ?
        ORDER BY id DESC LIMIT ?
    """, (user_id, int(limit))).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def create_invoice(user_id, title, base_amount, description="", service_id=None,
                   created_by=None, approval_required=True):
    base_amount = int(base_amount)
    if base_amount < 0:
        raise ValueError("مبلغ فاکتور نمی‌تواند منفی باشد.")
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    if approval_required:
        open_order = cur.execute(
            "SELECT id FROM orders WHERE user_id = ? AND status = 'pending' LIMIT 1",
            (user_id,)
        ).fetchone()
        open_invoice = cur.execute("""
            SELECT id FROM invoices
            WHERE user_id = ? AND status = 'pending' AND approval_required = 1
            LIMIT 1
        """, (user_id,)).fetchone()
        if open_order or open_invoice:
            conn.rollback()
            conn.close()
            raise ValueError("برای این حساب یک پرداخت در انتظار وجود دارد؛ ابتدا همان پرداخت را تکمیل یا لغو کنید.")

    # New invoices use their own amount only; the retired customer ledger
    # is not applied to new invoices or wallet-based payments.
    balance = 0
    total = base_amount
    invoice_type = "payment" if approval_required else "notice"
    invoice_status = "pending" if approval_required else "notice"
    cur.execute("""
        INSERT INTO invoices
        (user_id, service_id, title, description, base_amount, balance_before,
         total_amount, status, created_at, created_by, approval_required, paid_amount,
         invoice_type)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
    """, (user_id, service_id, title, description, base_amount, balance,
          total, invoice_status, now(), created_by,
          1 if approval_required else 0, invoice_type))
    invoice_id = cur.lastrowid
    conn.commit()
    conn.close()
    return invoice_id


def get_invoice(invoice_id):
    conn = get_connection()
    row = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def get_user_invoices(user_id, limit=20):
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM invoices WHERE user_id = ?
        ORDER BY id DESC LIMIT ?
    """, (user_id, int(limit))).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_invoice_payments(invoice_id):
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM invoice_payments WHERE invoice_id = ? ORDER BY id ASC
    """, (invoice_id,)).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_user_financial_summary(user_id):
    conn = get_connection()
    cur = conn.cursor()

    wallet = cur.execute("""
        SELECT
            COALESCE(SUM(amount), 0) AS balance,
            COALESCE(SUM(CASE WHEN transaction_type = 'cashback' THEN amount ELSE 0 END), 0) AS cashback_total,
            COALESCE(SUM(CASE WHEN transaction_type = 'bonus' THEN amount ELSE 0 END), 0) AS topup_bonus_total,
            COALESCE(SUM(CASE WHEN transaction_type = 'topup' THEN amount ELSE 0 END), 0) AS topup_total,
            COALESCE(SUM(CASE WHEN transaction_type = 'debit' THEN -amount ELSE 0 END), 0) AS wallet_spent,
            COALESCE(SUM(CASE WHEN transaction_type = 'refund' THEN amount ELSE 0 END), 0) AS refunds_total,
            COALESCE(SUM(CASE WHEN transaction_type = 'admin_adjustment' THEN amount ELSE 0 END), 0) AS adjustments_total
        FROM wallet_transactions WHERE user_id = ?
    """, (int(user_id),)).fetchone()

    orders = cur.execute("""
        SELECT
            COUNT(*) AS order_count,
            COALESCE(SUM(CASE
                WHEN LOWER(COALESCE(payment_method, 'card')) != 'wallet'
                 AND status IN ('approved', 'completed', 'refunded')
                THEN MAX(0, COALESCE(expected_total, final_price, 0))
                ELSE 0 END), 0) AS card_order_total,
            COALESCE(SUM(CASE
                WHEN status IN ('approved', 'completed', 'refunded')
                THEN MAX(0, COALESCE(original_price, 0) - COALESCE(final_price, 0))
                ELSE 0 END), 0) AS discount_total,
            COALESCE(SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END), 0) AS pending_orders
        FROM orders WHERE user_id = ?
    """, (int(user_id),)).fetchone()

    invoices = cur.execute("""
        SELECT
            COUNT(*) AS invoice_count,
            COALESCE(SUM(CASE
                WHEN COALESCE(paid_amount, 0) > 0 THEN paid_amount
                WHEN status = 'paid' THEN total_amount
                ELSE 0 END), 0) AS invoice_paid_total,
            COALESCE(SUM(CASE WHEN status = 'paid' THEN 1 ELSE 0 END), 0) AS paid_invoice_count
        FROM invoices WHERE user_id = ?
    """, (int(user_id),)).fetchone()

    result = {
        **dict(wallet),
        **dict(orders),
        **dict(invoices),
    }
    result["total_rewards"] = int(result["cashback_total"] or 0) + int(result["topup_bonus_total"] or 0)
    result["total_external_paid"] = int(result["card_order_total"] or 0) + int(result["invoice_paid_total"] or 0)
    conn.close()
    return {key: int(value or 0) for key, value in result.items()}


def get_user_financial_history(user_id, limit=10, offset=0):
    """Return one row per business event, folding related wallet entries into it."""
    conn = get_connection()
    rows = conn.execute("""
        SELECT * FROM (
            SELECT
                o.id, 'order' AS entry_type,
                COALESCE(o.created_at, '') AS occurred_at,
                COALESCE(o.service_name, 'سفارش') AS title,
                MAX(0, COALESCE(o.expected_total, o.final_price, 0)) AS amount,
                COALESCE(o.status, '') AS status,
                COALESCE(o.payment_method, 'card') AS method,
                o.id AS reference_id,
                COALESCE((
                    SELECT SUM(w.amount) FROM wallet_transactions w
                    WHERE w.user_id = o.user_id AND w.reference_type = 'order'
                      AND w.reference_id = o.id AND w.transaction_type = 'cashback'
                ), 0) AS cashback_amount,
                COALESCE((
                    SELECT SUM(w.amount) FROM wallet_transactions w
                    WHERE w.user_id = o.user_id AND w.reference_type = 'order'
                      AND w.reference_id = o.id AND w.transaction_type = 'refund'
                ), 0) AS refund_amount,
                0 AS topup_amount,
                0 AS bonus_amount
            FROM orders o WHERE o.user_id = ?

            UNION ALL

            SELECT
                i.id, 'invoice' AS entry_type,
                COALESCE(i.paid_at, i.created_at, '') AS occurred_at,
                COALESCE(i.title, 'فاکتور') AS title,
                CASE
                    WHEN i.invoice_type = 'wallet_topup' THEN
                        CASE WHEN i.status = 'paid'
                            THEN COALESCE(NULLIF((
                                SELECT SUM(w.amount) FROM wallet_transactions w
                                WHERE w.user_id = i.user_id AND w.reference_type = 'invoice'
                                  AND w.reference_id = i.id AND w.transaction_type = 'topup'
                            ), 0), i.base_amount, i.total_amount)
                            ELSE COALESCE(NULLIF(i.paid_amount, 0), 0)
                        END
                    ELSE COALESCE(NULLIF(i.paid_amount, 0),
                        CASE WHEN i.status = 'paid' THEN i.total_amount ELSE 0 END)
                END AS amount,
                COALESCE(i.status, '') AS status,
                COALESCE(i.invoice_type, 'payment') AS method,
                i.id AS reference_id,
                0 AS cashback_amount,
                0 AS refund_amount,
                COALESCE((
                    SELECT SUM(w.amount) FROM wallet_transactions w
                    WHERE w.user_id = i.user_id AND w.reference_type = 'invoice'
                      AND w.reference_id = i.id AND w.transaction_type = 'topup'
                ), 0) AS topup_amount,
                COALESCE((
                    SELECT SUM(w.amount) FROM wallet_transactions w
                    WHERE w.user_id = i.user_id AND w.reference_type = 'invoice'
                      AND w.reference_id = i.id AND w.transaction_type = 'bonus'
                ), 0) AS bonus_amount
            FROM invoices i WHERE i.user_id = ?

            UNION ALL

            SELECT
                w.id, 'wallet' AS entry_type, COALESCE(w.created_at, '') AS occurred_at,
                COALESCE(w.description, 'تراکنش کیف پول') AS title,
                w.amount, COALESCE(w.transaction_type, '') AS status,
                COALESCE(w.reference_type, '') AS method,
                COALESCE(w.reference_id, 0) AS reference_id,
                0 AS cashback_amount,
                0 AS refund_amount,
                0 AS topup_amount,
                0 AS bonus_amount
            FROM wallet_transactions w
            WHERE w.user_id = ?
              AND NOT (
                  (w.reference_type = 'order'
                   AND w.transaction_type IN ('debit', 'cashback', 'refund')
                   AND EXISTS (
                       SELECT 1 FROM orders o
                       WHERE o.id = w.reference_id AND o.user_id = w.user_id
                   ))
                  OR
                  (w.reference_type = 'invoice'
                   AND w.transaction_type IN ('topup', 'bonus')
                   AND EXISTS (
                       SELECT 1 FROM invoices i
                       WHERE i.id = w.reference_id AND i.user_id = w.user_id
                   ))
              )
        )
        ORDER BY occurred_at DESC, entry_type ASC, id DESC
        LIMIT ? OFFSET ?
    """, (
        int(user_id), int(user_id), int(user_id),
        max(1, int(limit)), max(0, int(offset))
    )).fetchall()

    counts = conn.execute("""
        SELECT
            (SELECT COUNT(*) FROM orders WHERE user_id = ?) +
            (SELECT COUNT(*) FROM invoices WHERE user_id = ?) +
            (SELECT COUNT(*) FROM wallet_transactions
             WHERE user_id = ?
               AND NOT (
                   (reference_type = 'order'
                    AND transaction_type IN ('debit', 'cashback', 'refund')
                    AND EXISTS (
                        SELECT 1 FROM orders o
                        WHERE o.id = reference_id AND o.user_id = wallet_transactions.user_id
                    ))
                   OR
                   (reference_type = 'invoice'
                    AND transaction_type IN ('topup', 'bonus')
                    AND EXISTS (
                        SELECT 1 FROM invoices i
                        WHERE i.id = reference_id AND i.user_id = wallet_transactions.user_id
                    ))
               )) AS total
    """, (int(user_id), int(user_id), int(user_id))).fetchone()
    conn.close()
    return [dict(row) for row in rows], int(counts["total"] or 0)

def set_invoice_receipt(invoice_id, file_id, file_unique_id=None):
    if not str(file_id or "").strip():
        return False
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    invoice = cur.execute(
        "SELECT status, receipt_file_id FROM invoices WHERE id = ?",
        (invoice_id,)
    ).fetchone()
    if (not invoice or invoice["status"] != "pending"
            or str(invoice["receipt_file_id"] or "").strip()):
        conn.rollback()
        conn.close()
        return False
    if not _reserve_payment_receipt(
        cur, file_id, file_unique_id, "invoice", invoice_id
    ):
        conn.rollback()
        conn.close()
        return False
    cur.execute("""
        UPDATE invoices SET receipt_file_id = ?
        WHERE id = ? AND status = 'pending'
    """, (file_id, invoice_id))
    changed = cur.rowcount
    if changed:
        conn.commit()
    else:
        conn.rollback()
    conn.close()
    return bool(changed)


def reject_invoice_receipt(invoice_id, expected_file_id=None):
    """Reject only the current receipt, keeping the invoice and accepted partial payments."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    row = cur.execute(
        "SELECT status, receipt_file_id FROM invoices WHERE id = ?",
        (invoice_id,)
    ).fetchone()
    if (not row or row["status"] != "pending"
            or not str(row["receipt_file_id"] or "").strip()
            or (expected_file_id is not None
                and str(row["receipt_file_id"]) != str(expected_file_id))):
        conn.rollback()
        conn.close()
        return False
    cur.execute("""
        UPDATE invoices
        SET receipt_file_id = NULL
        WHERE id = ? AND status = 'pending' AND receipt_file_id = ?
    """, (invoice_id, row["receipt_file_id"]))
    changed = cur.rowcount == 1
    if changed:
        conn.commit()
    else:
        conn.rollback()
    conn.close()
    return changed


def mark_invoice_paid(invoice_id, created_by=None, paid_amount=None, expected_receipt_file_id=None):
    """Settle an invoice once, and apply the captured prior balance exactly once."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    row = cur.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if not row or row["status"] != "pending":
        conn.rollback()
        conn.close()
        return False
    invoice = dict(row)
    if (expected_receipt_file_id is not None
            and str(invoice.get("receipt_file_id") or "") != str(expected_receipt_file_id)):
        conn.rollback()
        conn.close()
        return False
    if (
        bool(invoice.get("approval_required", 1))
        and int(invoice.get("total_amount") or 0) > 0
        and not str(invoice.get("receipt_file_id") or "").strip()
    ):
        conn.rollback()
        conn.close()
        return False
    other_order = cur.execute(
        "SELECT id FROM orders WHERE user_id = ? AND status = 'pending' LIMIT 1",
        (invoice["user_id"],)
    ).fetchone()
    other_invoice = cur.execute("""
        SELECT id FROM invoices
        WHERE user_id = ? AND status = 'pending' AND approval_required = 1 AND id != ?
        LIMIT 1
    """, (invoice["user_id"], invoice_id)).fetchone()
    if other_order or other_invoice:
        conn.rollback()
        conn.close()
        return False
    old_paid = int(invoice.get("paid_amount") or 0)
    remaining = max(0, int(invoice.get("total_amount") or 0) - old_paid)
    # The receipt being approved covers the outstanding amount, not the
    # invoice's original total a second time after prior partial payments.
    amount = remaining if paid_amount is None else int(paid_amount)
    # An explicitly supplied approval amount must match the exact outstanding
    # balance; accepting more would record an overpayment in the invoice ledger.
    if amount != remaining or amount < 0:
        conn.rollback()
        conn.close()
        return False
    new_paid = old_paid + amount
    if amount > 0:
        cur.execute("""
            INSERT INTO invoice_payments (invoice_id, amount, receipt_file_id, created_at, created_by)
            VALUES (?, ?, ?, ?, ?)
        """, (invoice_id, amount, invoice.get("receipt_file_id"), now(), created_by))
    cur.execute("""
        UPDATE invoices SET status = 'paid', paid_at = ?, paid_amount = ?, receipt_file_id = NULL
        WHERE id = ? AND status = 'pending'
    """, (now(), new_paid, invoice_id))
    if cur.rowcount != 1:
        conn.rollback()
        conn.close()
        return False
    if invoice.get("invoice_type") == "wallet_topup":
        topup_amount = int(invoice.get("base_amount") or amount)
        # Use the rate shown when this invoice was created. Legacy invoices
        # without a snapshot retain the previous live-setting behavior.
        bonus_percent = invoice.get("bonus_percent")
        if bonus_percent is None:
            bonus_percent = (
                _setting_percent(cur, "wallet_bonus_percent", 10)
                if _setting_enabled(cur, "wallet_bonus_enabled", True)
                and not _is_affiliate_limited_customer(cur, invoice["user_id"])
                else 0
            )
        bonus_percent = max(0, min(100, int(bonus_percent)))
        bonus = topup_amount * bonus_percent // 100
        cur.execute("""
            INSERT OR IGNORE INTO wallet_transactions
            (user_id, amount, transaction_type, description, reference_type, reference_id, created_at, created_by)
            VALUES (?, ?, 'topup', ?, 'invoice', ?, ?, ?)
        """, (invoice["user_id"], topup_amount,
              f"شارژ کیف پول از فاکتور #{invoice_id}", invoice_id, now(), created_by))
        if bonus:
            cur.execute("""
                INSERT OR IGNORE INTO wallet_transactions
                (user_id, amount, transaction_type, description, reference_type, reference_id, created_at, created_by)
                VALUES (?, ?, 'bonus', ?, 'invoice', ?, ?, ?)
            """, (invoice["user_id"], bonus,
                  f"هدیه {bonus_percent}٪ شارژ کیف پول #{invoice_id}", invoice_id, now(), created_by))
        conn.commit()
        conn.close()
        return True

    old_balance = int(invoice["balance_before"] or 0)
    current_row = cur.execute(
        "SELECT COALESCE(SUM(amount), 0) AS balance FROM customer_ledger WHERE user_id = ?",
        (invoice["user_id"],)
    ).fetchone()
    current_balance = int(current_row["balance"] or 0)
    # Settle only the captured balance that still exists; another invoice/order
    # may already have settled it.
    if old_balance > 0 and current_balance > 0:
        settlement = -min(old_balance, current_balance)
    elif old_balance < 0 and current_balance < 0:
        settlement = min(-old_balance, -current_balance, int(invoice["base_amount"]))
    else:
        settlement = 0
    if settlement:
        cur.execute("""
            INSERT INTO customer_ledger (user_id, amount, description, created_at, created_by)
            VALUES (?, ?, ?, ?, ?)
        """, (invoice["user_id"], settlement,
              "تسویه مانده حساب در فاکتور #" + str(invoice_id), now(), created_by))
    conn.commit()
    conn.close()
    return True



def claim_subscription_alert(subscription_id, alert_key):
    """Atomically claim a one-time notification for a subscription threshold."""
    conn = get_connection()
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO subscription_alerts
            (subscription_id, alert_key, created_at)
        VALUES (?, ?, ?)
        """,
        (int(subscription_id), str(alert_key), now())
    )
    claimed = cur.rowcount == 1
    conn.commit()
    conn.close()
    return claimed


def clear_subscription_alerts(subscription_id):
    conn = get_connection()
    conn.execute(
        "DELETE FROM subscription_alerts WHERE subscription_id = ?",
        (int(subscription_id),)
    )
    conn.commit()
    conn.close()


def search_subscriptions(query, limit=20):
    """Search local subscription links by username, service, Telegram ID or name."""
    query = str(query or "").strip()
    if not query:
        return []
    conn = get_connection()
    like = f"%{query}%"
    rows = conn.execute(
        """
        SELECT s.*, u.username AS telegram_username, u.first_name
        FROM subscriptions s
        LEFT JOIN users u ON u.id = s.user_id
        WHERE s.username LIKE ? COLLATE NOCASE
           OR s.service_name LIKE ? COLLATE NOCASE
           OR CAST(s.user_id AS TEXT) = ?
           OR u.username LIKE ? COLLATE NOCASE
           OR u.first_name LIKE ? COLLATE NOCASE
        ORDER BY s.id DESC
        LIMIT ?
        """,
        (like, like, query, like, like, int(limit))
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]

def release_subscription_alert(subscription_id, alert_key):
    """Release an alert claim after Telegram delivery fails so it can retry."""
    conn = get_connection()
    conn.execute(
        "DELETE FROM subscription_alerts WHERE subscription_id = ? AND alert_key = ?",
        (int(subscription_id), str(alert_key))
    )
    conn.commit()
    conn.close()

def update_subscriptions_status_by_username(username, status):
    conn = get_connection()
    if str(status).lower() == "deleted":
        cur = conn.execute(
            """
            UPDATE subscriptions
            SET status = 'deleted', subscription_url = '', config_text = '', updated_at = ?
            WHERE LOWER(username) = LOWER(?)
            """,
            (now(), str(username))
        )
    else:
        cur = conn.execute(
            """
            UPDATE subscriptions SET status = ?, updated_at = ?
            WHERE LOWER(username) = LOWER(?)
            """,
            (str(status), now(), str(username))
        )
    changed = cur.rowcount
    conn.commit()
    conn.close()
    return changed


def clear_subscription_alerts_by_username(username):
    conn = get_connection()
    conn.execute(
        """
        DELETE FROM subscription_alerts
        WHERE subscription_id IN (
            SELECT id FROM subscriptions WHERE LOWER(username) = LOWER(?)
        )
        """,
        (str(username),)
    )
    conn.commit()
    conn.close()


def claim_free_test(user_id, username, expires_at):
    conn = get_connection()
    cur = conn.execute(
        """INSERT OR IGNORE INTO free_test_claims
           (user_id, username, expires_at, status, created_at)
           VALUES (?, ?, ?, 'provisioning', ?)""",
        (int(user_id), str(username), int(expires_at), now())
    )
    claimed = cur.rowcount == 1
    conn.commit()
    conn.close()
    return claimed


def complete_free_test(user_id, subscription_id):
    conn = get_connection()
    cur = conn.execute(
        """UPDATE free_test_claims SET subscription_id = ?, status = 'active'
           WHERE user_id = ? AND status = 'provisioning'""",
        (int(subscription_id), int(user_id))
    )
    changed = cur.rowcount == 1
    conn.commit()
    conn.close()
    return changed


def release_free_test_claim(user_id, subscription_id=None):
    """Release a failed trial claim and its local subscription in one transaction."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    claim = cur.execute(
        "SELECT 1 FROM free_test_claims WHERE user_id = ? AND status = 'provisioning'",
        (int(user_id),)
    ).fetchone()
    if not claim:
        conn.rollback()
        conn.close()
        return False
    if subscription_id is not None:
        cur.execute(
            "DELETE FROM subscriptions WHERE id = ? AND user_id = ?",
            (int(subscription_id), int(user_id))
        )
    cur.execute(
        "DELETE FROM free_test_claims WHERE user_id = ? AND status = 'provisioning'",
        (int(user_id),)
    )
    changed = cur.rowcount == 1
    conn.commit()
    conn.close()
    return changed


def get_due_free_tests(timestamp=None):
    import time
    timestamp = int(timestamp if timestamp is not None else time.time())
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM free_test_claims
           WHERE status = 'active' AND expires_at <= ? ORDER BY expires_at ASC""",
        (timestamp,)
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def mark_free_test_expired(user_id):
    conn = get_connection()
    cur = conn.execute(
        """UPDATE free_test_claims SET status = 'expired', expired_at = ?
           WHERE user_id = ? AND status = 'active'""",
        (now(), int(user_id))
    )
    changed = cur.rowcount == 1
    conn.commit()
    conn.close()
    return changed


def is_free_test_username(username):
    conn = get_connection()
    row = conn.execute(
        "SELECT 1 FROM free_test_claims WHERE LOWER(username) = LOWER(?) LIMIT 1",
        (str(username or '').strip(),)
    ).fetchone()
    conn.close()
    return row is not None
