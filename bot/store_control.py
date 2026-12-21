from pyrogram import filters, StopPropagation
from pyrogram.types import (
    InlineKeyboardMarkup,
    InlineKeyboardButton
)

from bot.helpers import (
    primary_admin,
    save_config
)


def _is_purchase_open(config):
    return bool(
        config.get(
            "purchase_open",
            True
        )
    )


def _is_renew_open(config):
    return bool(
        config.get(
            "renew_open",
            True
        )
    )


def _save(config):
    try:
        save_config(
            config,
            "config.json"
        )
        return True
    except Exception as e:
        print(
            f"Store control save error: {e}"
        )
        return False


def _toggle_setting(config, key):
    """Change one store switch only when its new value was saved successfully."""
    existed = key in config
    previous = config.get(key, True)
    config[key] = not bool(previous)
    if _save(config):
        return True

    # Keep runtime behaviour aligned with the persisted configuration.
    if existed:
        config[key] = previous
    else:
        config.pop(key, None)
    return False


def _control_keyboard(config):
    purchase = _is_purchase_open(config)
    renew = _is_renew_open(config)

    purchase_status = (
        "🟢 باز"
        if purchase
        else "🔴 بسته"
    )

    renew_status = (
        "🟢 باز"
        if renew
        else "🔴 بسته"
    )

    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"🛒 خرید: {purchase_status}",
                    callback_data="store_toggle_purchase"
                )
            ],
            [
                InlineKeyboardButton(
                    f"🔄 تمدید: {renew_status}",
                    callback_data="store_toggle_renew"
                )
            ],
            [
                InlineKeyboardButton(
                    "🔄 بروزرسانی",
                    callback_data="store_control"
                )
            ]
        ]
    )


def _control_text(config):
    purchase = _is_purchase_open(config)
    renew = _is_renew_open(config)

    purchase_status = (
        "🟢 باز است"
        if purchase
        else "🔴 فعلاً بسته است"
    )

    renew_status = (
        "🟢 باز است"
        if renew
        else "🔴 فعلاً بسته است"
    )

    return (
        "⏸ کنترل فروش\n\n"
        f"🛒 خرید سرویس: {purchase_status}\n"
        f"🔄 تمدید سرویس: {renew_status}\n\n"
        "از دکمه‌های زیر وضعیت هرکدام را "
        "مستقل تغییر دهید."
    )


def _normalize_control_button(value):
    """Normalize Telegram emoji and whitespace variations for the store button."""
    text = str(value or "")
    for character in ("\ufe0e", "\ufe0f", "\u200b", "\u200e", "\u200f"):
        text = text.replace(character, "")
    return " ".join(text.split())


def register(app, config):

    # =========================================================
    # کنترل فروش برای ادمین
    # =========================================================

    @app.on_message(
        filters.private & filters.text,
        group=-18
    )
    async def store_control_message(
        client,
        message
    ):
        # Run after both admin-input cancellation handlers (-20 and -19),
        # but before any text-input workflow can consume this navigation tap.
        command = _normalize_control_button(message.text)
        if command not in {"⏸ کنترل فروش", "کنترل فروش"}:
            return

        if not primary_admin(
            message.from_user.id,
            config
        ):
            return

        await message.reply_text(
            _control_text(config),
            reply_markup=_control_keyboard(config)
        )

        raise StopPropagation

    # =========================================================
    # خرید
    # =========================================================

    @app.on_message(
        filters.private
        & filters.text
        & filters.regex("^🛒 خرید سرویس$"),
        group=-17
    )
    async def purchase_gate(
        client,
        message
    ):

        if not _is_purchase_open(config):

            await message.reply_text(
                "⛔ فروش فعلاً بسته است.\n\n"
                "لطفاً کمی بعد دوباره تلاش کنید."
            )

            raise StopPropagation

    # =========================================================
    # تمدید
    # =========================================================

    @app.on_message(
        filters.private
        & filters.text
        & filters.regex("^🔄 تمدید$"),
        group=-17
    )
    async def renew_gate(
        client,
        message
    ):

        if not _is_renew_open(config):

            await message.reply_text(
                "⛔ تمدید فعلاً بسته است.\n\n"
                "لطفاً کمی بعد دوباره تلاش کنید."
            )

            raise StopPropagation

    # =========================================================
    # نمایش پنل کنترل
    # =========================================================

    @app.on_callback_query(
        filters.regex("^store_control$"),
        group=-20
    )
    async def store_control_callback(
        client,
        query
    ):

        if not primary_admin(
            query.from_user.id,
            config
        ):
            await query.answer(
                "دسترسی ندارید.",
                show_alert=True
            )
            return

        await query.answer()

        try:

            await query.message.edit_text(
                _control_text(config),
                reply_markup=_control_keyboard(
                    config
                )
            )

        except Exception as e:

            print(
                f"Store control edit error: {e}"
            )

    # =========================================================
    # باز / بسته کردن خرید
    # =========================================================

    @app.on_callback_query(
        filters.regex("^store_toggle_purchase$"),
        group=-20
    )
    async def toggle_purchase(
        client,
        query
    ):

        if not primary_admin(
            query.from_user.id,
            config
        ):
            await query.answer(
                "دسترسی ندارید.",
                show_alert=True
            )
            return

        if not _toggle_setting(config, "purchase_open"):
            await query.answer(
                "ذخیره تغییر انجام نشد؛ وضعیت قبلی حفظ شد.",
                show_alert=True
            )
            return

        await query.answer()

        await query.message.edit_text(
            _control_text(config),
            reply_markup=_control_keyboard(
                config
            )
        )

    # =========================================================
    # باز / بسته کردن تمدید
    # =========================================================

    @app.on_callback_query(
        filters.regex("^store_toggle_renew$"),
        group=-20
    )
    async def toggle_renew(
        client,
        query
    ):

        if not primary_admin(
            query.from_user.id,
            config
        ):
            await query.answer(
                "دسترسی ندارید.",
                show_alert=True
            )
            return

        if not _toggle_setting(config, "renew_open"):
            await query.answer(
                "ذخیره تغییر انجام نشد؛ وضعیت قبلی حفظ شد.",
                show_alert=True
            )
            return

        await query.answer()

        await query.message.edit_text(
            _control_text(config),
            reply_markup=_control_keyboard(
                config
            )
        )
