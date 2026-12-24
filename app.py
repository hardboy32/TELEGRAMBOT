import asyncio
import json
import os
import shutil

from pyrogram import Client

from bot.database import init_db, get_setting, set_setting
from bot.helpers import save_config
from bot.user_handlers import register as register_users
from bot.admin_handlers import register as register_admin, stop_auto_approval_worker
from bot.affiliate import register as register_affiliates, init_affiliate_tables
from bot.store_control import register as register_store_control
from bot.panel_admin import register as register_panel_admin

from bot.remote_storage import (
    stop_storage,
    restore_from_remote,
    remote_fresh_start_completed,
    set_fresh_start_complete,
    database_is_usable,
    storage_enabled,
    start_file_watcher,
    sync_all,
    cleanup_temporary_files,
    start_temporary_cleanup,
    stop_temporary_cleanup,
)
from bot.remote_storage_bootstrap import start_storage
from bot.hermes import start_hermes_monitor, stop_hermes_monitor
from bot.free_test import start_free_test_cleanup, stop_free_test_cleanup

from bot.remote_state_monitor import (
    start_remote_state_monitor,
    stop_remote_state_monitor,
    mark_remote_state_ready,
)


# Deployment source marker: this file belongs to the current main branch.


def _read_dotenv_file():
    """Read a local .env file as a fallback for hosts that don't export it."""
    values = {}
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.isfile(env_path):
        return values

    try:
        with open(env_path, "r", encoding="utf-8-sig") as env_file:
            for raw_line in env_file:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                if key:
                    values[key.upper()] = value
    except OSError as exc:
        print(f"Warning: could not read local .env file: {exc}")

    return values


def _secret_value(name, config, dotenv_values):
    # Host-provided environment variables always take priority.
    value = os.environ.get(name)
    if value is None:
        # Some hosting panels normalize variable-name casing.
        for key, candidate in os.environ.items():
            if key.upper() == name.upper():
                value = candidate
                break
    if value is None or not str(value).strip():
        value = dotenv_values.get(name.upper())
    if value is None or not str(value).strip():
        value = config.get(name.lower())
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _apply_config_defaults(config, defaults_path=None):
    """Fill keys missing from older configs without overwriting saved choices."""
    path = defaults_path or os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "config.defaults.json",
    )
    try:
        with open(path, "r", encoding="utf-8") as defaults_file:
            defaults = json.load(defaults_file)
    except (OSError, ValueError) as exc:
        print(f"Warning: could not read config defaults: {exc}")
        return config

    if isinstance(defaults, dict):
        for key, value in defaults.items():
            config.setdefault(key, value)
    return config


def load_config():

    if not os.path.exists(
        "config.json"
    ):

        raise RuntimeError(
            "فایل config.json پیدا نشد."
        )

    with open(
        "config.json",
        "r",
        encoding="utf-8"
    ) as f:

        config = json.load(f)

    # Merge newly introduced defaults into configs restored from older releases.
    # setdefault preserves every setting the admin has already chosen.
    config = _apply_config_defaults(config)

    # Keep the admin's persisted feature-toggle choice across restarts.
    config.setdefault("free_test_enabled", True)

    # Support standard host variables, a local .env file, and legacy config keys.
    # This helps deployments on hosts that store .env files instead of exporting
    # variables into the Python process.
    dotenv_values = _read_dotenv_file()
    api_id = _secret_value("API_ID", config, dotenv_values)
    api_hash = _secret_value("API_HASH", config, dotenv_values)
    bot_token = _secret_value("BOT_TOKEN", config, dotenv_values)

    if not api_id:
        raise RuntimeError(
            "API_ID در Environment Variables تنظیم نشده است."
        )

    if not api_hash:
        raise RuntimeError(
            "API_HASH در Environment Variables تنظیم نشده است."
        )

    if not bot_token:
        raise RuntimeError(
            "BOT_TOKEN در Environment Variables تنظیم نشده است."
        )

    try:
        api_id = int(
            api_id
        )

    except ValueError:

        raise RuntimeError(
            "API_ID باید عدد باشد."
        )

    config["api_id"] = api_id
    config["api_hash"] = api_hash
    config["bot_token"] = bot_token
    # Remote Storage reads the Telegram Bot API token independently of Pyrogram.
    # Propagate the resolved value so the supported .env fallback works there too.
    os.environ["BOT_TOKEN"] = bot_token

    if "purchase_open" not in config:
        config["purchase_open"] = True

    if "renew_open" not in config:
        config["renew_open"] = True

    return config


async def main():

    app = None
    storage_started = False
    restored = False
    fresh_start_marker = "data/.hermes_fresh_start_completed"
    fresh_start = False

    try:

        # Remove only known disposable temp files; never touch the live database.
        cleanup_temporary_files(force=True)

        print(
            "Starting Hermes VPN Bot..."
        )

        first_config = load_config()

        app = Client(
            "cafe_hermes_bot",
            api_id=first_config["api_id"],
            api_hash=first_config["api_hash"],
            bot_token=first_config["bot_token"],
            workers=32
        )

        print(
            "Starting Telegram client..."
        )

        await app.start()

        print(
            "Telegram client started."
        )

        print(
            "Starting Remote Storage..."
        )

        storage_started = await start_storage(
            app
        )

        # Telegram is the authoritative backup for wallet and financial records.
        # Require both configured channels and a successful write-capable connection.
        if not storage_enabled() or not storage_started:
            raise RuntimeError(
                "اتصال کانال‌های بکاپ تلگرام برقرار نشد؛ ربات بدون بکاپ امن اجازه شروع فروش و دریافت پرداخت را ندارد."
            )

        # Detect the one-time reset from the Telegram-pinned config snapshot.
        # This also survives hosts that replace the container filesystem.
        remote_setup_done = False
        if storage_started:
            try:
                remote_setup_done = await remote_fresh_start_completed()
            except Exception as e:
                raise RuntimeError(
                    f"امکان بررسی وضعیت راه‌اندازی قبلی از کانال بکاپ وجود ندارد: {e}"
                )

        local_setup_done = os.path.isfile(fresh_start_marker)
        fresh_start = not local_setup_done and not remote_setup_done
        if remote_setup_done:
            set_fresh_start_complete(True)

        if fresh_start:
            # Start clean once, without restoring the previous Telegram backups.
            # HermesPanel accounts are remote and are intentionally untouched.
            os.makedirs("data", exist_ok=True)
            shutil.copyfile("config.defaults.json", "config.json")
            for path in (
                "data/cafe_hermes.db",
                "data/cafe_hermes.db-wal",
                "data/cafe_hermes.db-shm",
            ):
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass
            print("Automatic first setup: old local DB/config and remote restore skipped.")

        if storage_started:
            print("Checking Remote Storage...")
            if fresh_start:
                print("Automatic first setup: skipping old Telegram backup restore.")
            else:
                restored = await restore_from_remote(
                    force_config=bool(remote_setup_done and not local_setup_done)
                )
                if not restored:
                    raise RuntimeError(
                        "بازیابی وضعیت از بکاپ تلگرام کامل نشد؛ برای جلوگیری از بالا آمدن با اطلاعات قدیمی، "
                        "ربات متوقف شد. کانال‌های بکاپ و آخرین نسخه‌های ذخیره‌شده را بررسی کنید."
                    )
                mark_remote_state_ready()

        else:

            print(
                "Remote Storage is not available."
            )

        print(
            "Loading final configuration..."
        )

        config = load_config()

        print(
            "Checking local database..."
        )

        # Never let init_db() silently create a fresh empty database when a
        # configured remote backup should contain the user's existing data.
        if storage_enabled() and not fresh_start and not database_is_usable():
            raise RuntimeError(
                "دیتابیس محلی وجود ندارد یا سالم نیست و نسخه معتبر قابل بازیابی "
                "از تلگرام تأیید نشده است؛ برای جلوگیری از شروع با اطلاعات خالی، "
                "ربات متوقف شد. بکاپ تلگرام و دسترسی کانال‌های ذخیره‌سازی را بررسی کنید."
            )

        print(
            "Initializing database..."
        )

        init_db()

        # Create affiliate tables before any message handlers can receive a
        # new /start?aff_... link. This is additive and leaves legacy tables
        # and customer balances untouched.
        init_affiliate_tables()

        # Migrate legacy payment details out of config.json into the private
        # SQLite settings table. Existing DB settings are canonical; env vars
        # seed a fresh DB and legacy config is the final migration fallback.
        for key, env_name in (
            ("payment_card", "PAYMENT_CARD"),
            ("payment_name", "PAYMENT_NAME"),
        ):
            env_value = os.getenv(env_name)
            stored_value = get_setting(key)
            legacy_value = config.get(key)

            if stored_value:
                value = stored_value
            elif env_value:
                value = env_value.strip()
            else:
                value = legacy_value or ""

            config[key] = value
            if value:
                set_setting(key, value)

        if not config.get("payment_card") or not config.get("payment_name"):
            raise RuntimeError(
                "اطلاعات پرداخت تنظیم نشده است. متغیرهای خصوصی PAYMENT_CARD و PAYMENT_NAME را در هاست وارد کنید."
            )

        # save_config filters private values, ensuring the local config file
        # is scrubbed after any legacy restore/migration.
        if fresh_start:
            # Do not publish the completion marker until clean DB/config
            # snapshots have both been uploaded successfully.
            config.pop("_hermes_fresh_start_completed", None)
            set_fresh_start_complete(False)

        save_config(config)

        # In fresh-start mode, replace the pinned Telegram snapshots with the
        # clean database/config before accepting any customer interaction.
        if fresh_start:
            if storage_enabled() and not storage_started:
                raise RuntimeError(
                    "برای راه‌اندازی پاک، اتصال به هر سه کانال ذخیره‌سازی لازم است؛ "
                    "ربات برای جلوگیری از ثبت ناقص اطلاعات متوقف شد."
                )
            if storage_started:
                synced = await sync_all(force=True)
                if not synced:
                    raise RuntimeError(
                        "بکاپ‌های تازه در تلگرام ذخیره نشدند؛ ربات تا تکمیل همگام‌سازی شروع نمی‌شود."
                    )
                set_fresh_start_complete(True)
                marker_synced = await sync_all(force=True)
                if not marker_synced:
                    set_fresh_start_complete(False)
                    raise RuntimeError(
                        "ذخیره نشانگر تکمیل راه‌اندازی پاک در تلگرام ناموفق بود؛ ربات تا تکمیل بکاپ شروع نمی‌شود."
                    )
                mark_remote_state_ready()
            with open(fresh_start_marker, "w", encoding="utf-8") as marker_file:
                marker_file.write("completed\\n")
            print("Fresh Hermes setup completed; old Telegram snapshots have been replaced.")
        elif remote_setup_done and not local_setup_done:
            os.makedirs("data", exist_ok=True)
            with open(fresh_start_marker, "w", encoding="utf-8") as marker_file:
                marker_file.write("completed\\n")

        # On every normal restart, verify that Telegram accepts actual database
        # and config uploads before registering any customer/payment handlers.
        if not fresh_start:
            synced = await sync_all(force=True)
            if not synced:
                raise RuntimeError(
                    "بکاپ دیتابیس یا تنظیمات در تلگرام ثبت نشد؛ ربات تا برقراری بکاپ امن شروع نمی‌شود."
                )
            mark_remote_state_ready()

        print(
            "Registering bot handlers..."
        )

        register_admin(
            app,
            config
        )

        register_users(
            app,
            config
        )

        register_affiliates(
            app,
            config
        )

        register_store_control(
            app,
            config
        )


        register_panel_admin(
            app,
            config
        )

        start_hermes_monitor(app, config)
        start_free_test_cleanup(app)

        if storage_started:

            start_file_watcher()
            start_remote_state_monitor(config)
            start_temporary_cleanup()

            # Startup sync has already been verified before handlers are registered.

        print(
            "Hermes VPN Bot started successfully."
        )

        await asyncio.Event().wait()

    except KeyboardInterrupt:

        print(
            "Stopping bot..."
        )

    except Exception as e:

        print(
            f"Fatal error: {e}"
        )

        raise

    finally:

        try:
            await stop_auto_approval_worker()
        except Exception as e:
            print(f"Auto approval worker stop error: {e}")

        try:
            await stop_hermes_monitor()
        except Exception as e:
            print(f"Hermes monitor stop error: {e}")

        try:
            await stop_free_test_cleanup()
        except Exception as e:
            print(f"Free test cleanup stop error: {e}")

        if storage_started:

            try:
                await stop_temporary_cleanup()
            except Exception as e:
                print(f"Temporary cleanup stop error: {e}")

            try:

                await stop_remote_state_monitor()

            except Exception as e:

                print(
                    f"Remote State Monitor stop error: {e}"
                )

            try:

                await stop_storage()

            except Exception as e:

                print(
                    f"Remote Storage stop error: {e}"
                )

        if app:

            try:

                await app.stop()

            except Exception as e:

                print(
                    f"Telegram client stop error: {e}"
                )

        print(
            "Hermes VPN Bot stopped."
        )


if __name__ == "__main__":

    asyncio.run(main())
