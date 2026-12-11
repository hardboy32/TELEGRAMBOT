import html

from bot.helpers import calc


def welcome(name):
    return (
        f"👋 سلام {name} عزیز!\n\n"
        "🌐 به ربات Hermes VPN خوش آمدید.\n\n"
        "از منوی پایین می‌توانید سرویس موردنظر خود را انتخاب کنید."
    )


def join_required(channel):
    return (
        "🔒 برای استفاده از ربات ابتدا باید عضو کانال شوید.\n\n"
        f"📢 کانال: {channel}\n\n"
        "بعد از عضویت روی «✅ بررسی عضویت» بزنید."
    )


def payment(card, name):
    card = html.escape(str(card).strip())
    name = html.escape(str(name).strip())

    return (
        "💳 اطلاعات پرداخت\n\n"
        "شماره کارت (برای کپی لمس کنید):\n"
        f"<code>{card}</code>\n\n"
        f"به نام:\n{name}\n\n"
        "بعد از پرداخت، عکس رسید را همینجا ارسال کنید."
    )


def custom_volume_quote_lines(volume_gb, unit_price, discount):
    """Build the single source of truth for custom-volume price previews."""
    volume_gb = int(volume_gb)
    unit_price = int(unit_price)
    total = volume_gb * unit_price
    discount_amount, final_price = calc(total, discount)
    lines = [
        f"📦 حجم انتخابی: {volume_gb}GB",
        f"💰 قیمت هر گیگ: {unit_price:,} تومان",
        f"💵 قیمت اصلی: {total:,} تومان",
    ]
    if int(discount or 0) > 0:
        lines.extend([
            f"🤝 تخفیف: {int(discount)}٪",
            f"💸 مبلغ تخفیف: {discount_amount:,} تومان",
        ])
    lines.append(f"✅ مبلغ قابل پرداخت: {final_price:,} تومان")
    return lines


def order_text(service, username, discount, final_price, order_type="buy", coupon=None):
    if order_type == "renew":
        title = "🔄 تمدید سرویس"
        intro = "اطلاعات تمدید سرویس شما:"
        action = "اگر اطلاعات صحیح است، روش پرداخت موردنظر را انتخاب کنید."
    else:
        title = "🧾 خرید سرویس"
        intro = "اطلاعات سرویس انتخابی شما:"
        action = "اگر اطلاعات صحیح است، روش پرداخت موردنظر را انتخاب کنید."

    text = (
        f"{title}\n\n"
        f"{intro}\n\n"
        f"📦 سرویس: {service['name']}\n"
        f"💾 حجم: {service['volume_gb']}GB\n"
        f"👤 نام کاربری: {username}\n\n"
    )

    if coupon:
        text += (
            f"💰 قیمت اصلی: {service['price']:,} تومان\n"
            f"🎟️ کد تخفیف: {coupon}\n"
            f"📉 میزان تخفیف نهایی: {int(discount)}٪\n"
            f"💵 مبلغ پس از تخفیف: {int(final_price):,} تومان\n"
        )
    elif int(discount or 0) > 0:
        text += (
            f"💰 قیمت اصلی: {int(service['price']):,} تومان\n"
            f"🤝 تخفیف همکار: {int(discount)}٪\n"
            f"💵 مبلغ قابل پرداخت: {int(final_price):,} تومان\n"
        )
    else:
        text += f"💰 مبلغ قابل پرداخت: {int(final_price):,} تومان\n"

    text += f"\n{action}"

    return text


def order_created(order_id, order_type="buy"):
    if order_type == "renew":
        return (
            "✅ درخواست تمدید ثبت شد.\n\n"
            f"🧾 شماره تمدید: #{order_id}\n\n"
            "💳 مبلغ تمدید را پرداخت کنید و عکس رسید را ارسال کنید."
        )

    return (
        "✅ سفارش خرید ثبت شد.\n\n"
        f"🧾 شماره سفارش: #{order_id}\n\n"
        "💳 مبلغ را پرداخت کنید و عکس رسید را ارسال کنید."
    )


def receipt_received():
    return (
        "✅ رسید شما دریافت شد.\n\n"
        "رسید برای مدیریت ارسال شد.\n"
        "بعد از بررسی، نتیجه از طریق ربات اعلام می‌شود."
    )


def no_services():
    return (
        "❌ در حال حاضر هیچ سرویسی فعال نیست.\n\n"
        "لطفاً بعداً دوباره امتحان کنید."
    )
