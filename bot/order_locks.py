import asyncio
from functools import wraps


_USER_ORDER_LOCKS = {}


def user_order_lock(user_id):
    """Return the process-wide asyncio lock for one Telegram customer."""
    normalized = int(user_id)
    return _USER_ORDER_LOCKS.setdefault(normalized, asyncio.Lock())


def serialize_user_order_action(user_id_getter):
    """Serialize order/payment/provisioning actions for the same customer."""
    def decorate(handler):
        @wraps(handler)
        async def wrapped(*args, **kwargs):
            user_id = user_id_getter(*args, **kwargs)
            if user_id is None:
                return await handler(*args, **kwargs)
            async with user_order_lock(user_id):
                return await handler(*args, **kwargs)
        return wrapped
    return decorate
