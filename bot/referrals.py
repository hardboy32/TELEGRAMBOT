from bot.database import (
    create_referral_reward,
    get_referral_count,
    get_referrer,
    record_successful_referral,
)


async def record_successful_purchase(client, invited_user_id, order_id):
    """Record a referred customer's first successfully provisioned service."""
    try:
        inviter_id = get_referrer(invited_user_id)
        if not inviter_id:
            return False

        recorded = record_successful_referral(
            inviter_id,
            invited_user_id,
            order_id,
        )
        if not recorded:
            return False

        successful_count = get_referral_count(inviter_id)
        if successful_count > 0 and successful_count % 5 == 0:
            reward_id = create_referral_reward(inviter_id)
            try:
                await client.send_message(
                    inviter_id,
                    "🎉 تبریک! پنج دعوت موفق برای شما ثبت شد.\n\n"
                    f"🎁 پاداش {10}GB در Hermes ثبت شد (شناسه پاداش: #{reward_id}).\n"
                    "برای اعمال حجم روی اشتراک، مدیریت باید آن را در پنل علی‌هاپ اضافه کند."
                )
            except Exception as notify_error:
                print(f"Referral reward notification failed for user {inviter_id}: {notify_error}")
        return True
    except Exception as exc:
        # A referral bookkeeping/notification issue must never undo a paid VPN
        # service that has already been provisioned successfully.
        print(f"Referral recording failed for invited user {invited_user_id}, order {order_id}: {exc}")
        return False
