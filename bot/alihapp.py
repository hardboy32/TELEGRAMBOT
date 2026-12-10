"""AliHapp / PasarGuard API client for Hermes VPN.

The API key is read only from ALIHAPP_API_KEY. Never put it in config.json
or commit it to the repository.
"""
import asyncio
import os
import secrets
from urllib.parse import quote

import aiohttp


class AliHappError(RuntimeError):
    pass


# Volume increases are read-modify-write operations. Serialize every
# caller (customer renewals and admin increases) by username so concurrent
# operations cannot overwrite one another's new data limit.
_USER_MUTATION_LOCKS = {}


def _user_mutation_lock(username):
    normalized = str(username or "").strip().casefold()
    if not normalized:
        raise AliHappError("نام کاربری برای تغییر حجم معتبر نیست.")
    return _USER_MUTATION_LOCKS.setdefault(normalized, asyncio.Lock())


def extract_user_data(payload):
    """Unwrap common API envelopes without losing sibling fields like subscription_url."""
    current = payload
    merged = {}
    for _ in range(4):
        if not isinstance(current, dict):
            break
        merged.update(current)
        nested = None
        for key in ("user", "data", "result"):
            value = current.get(key)
            if isinstance(value, dict):
                nested = value
                break
        if nested is None:
            break
        current = nested
    return merged


async def find_available_username(api, base_username):
    """Keep the requested username when free; otherwise append 1-3 digits."""
    base = str(base_username or "").strip()
    if not base:
        raise AliHappError("نام کاربری خالی است.")

    async def is_taken(candidate):
        try:
            payload = await api.get_user(candidate)
        except AliHappError as exc:
            message = str(exc).casefold()
            if "404" in message or "not found" in message:
                return False
            raise

        data = extract_user_data(payload)
        remote_username = str(data.get("username") or "").strip()
        if remote_username and remote_username.casefold() != candidate.casefold():
            raise AliHappError(
                "پاسخ بررسی نام کاربری از سرویس قابل تشخیص نیست؛ دوباره تلاش کنید."
            )
        # Any successful lookup means the name is occupied, even if the
        # provider omitted the username field. Never risk creating a duplicate.
        return True

    if not await is_taken(base):
        return base

    max_suffix_length = min(3, 32 - len(base))
    for suffix_length in range(1, max_suffix_length + 1):
        pool_size = 10 ** suffix_length
        attempt_count = min(pool_size, 10)
        values = secrets.SystemRandom().sample(range(pool_size), attempt_count)
        for value in values:
            suffix = str(value).zfill(suffix_length)
            candidate = f"{base}{suffix}"
            if not await is_taken(candidate):
                return candidate

    raise AliHappError(
        "نام کاربری اصلی و گزینه‌های جایگزین با حداکثر ۳ رقم همگی موجود هستند؛ لطفاً نام دیگری انتخاب کنید."
    )


def extract_subscription_url(payload):
    """Return a subscription URL from common API response shapes."""
    data = extract_user_data(payload)
    for key in ("subscription_url", "subscription_link", "subscription", "links"):
        value = data.get(key)
        if isinstance(value, str) and value.strip().startswith(("https://", "http://")):
            return value.strip()
        if isinstance(value, dict):
            for nested_key in ("subscription_url", "subscription_link", "url"):
                nested = value.get(nested_key)
                if isinstance(nested, str) and nested.strip().startswith(("https://", "http://")):
                    return nested.strip()
    return ""


class AliHappClient:
    def __init__(self, base_url=None, api_key=None, timeout=20):
        self.base_url = (
            base_url or os.getenv("ALIHAPP_API_URL", "https://fast.alihapp.com:8000/api")
        ).rstrip("/")
        self.api_key = api_key or os.getenv("ALIHAPP_API_KEY", "").strip()
        self.timeout = aiohttp.ClientTimeout(total=timeout)

    @property
    def configured(self):
        return bool(self.api_key)

    async def request(self, method, path, *, payload=None):
        if not self.api_key:
            raise AliHappError("کلید API علی‌هاپ در متغیر ALIHAPP_API_KEY تنظیم نشده است.")

        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {"X-Api-Key": self.api_key, "Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"

        try:
            async with aiohttp.ClientSession(timeout=self.timeout) as session:
                async with session.request(
                    method, url, headers=headers, json=payload, ssl=True
                ) as response:
                    raw = await response.text()
                    if response.status >= 400:
                        # Do not include request headers or the API key in errors.
                        detail = raw[:700] if raw else response.reason
                        raise AliHappError(
                            f"خطای API علی‌هاپ ({response.status}): {detail}"
                        )
                    if not raw:
                        return {}
                    try:
                        return await response.json(content_type=None)
                    except Exception:
                        return {"raw": raw}
        except aiohttp.ClientError as exc:
            raise AliHappError(f"ارتباط با API علی‌هاپ برقرار نشد: {exc}") from exc

    async def admin_info(self):
        return await self.request("GET", "/admin")

    async def users(self):
        return await self.request("GET", "/users")

    async def get_default_group_id(self):
        """Resolve the single Hermes access group by its stable panel name."""
        # Use only the documented simple-groups endpoint. The AliHapp API
        # documentation does not expose /group/{id}, and the optional
        # ?all=true parameter can trigger an unnecessary groups.read denial.
        response = await self.request("GET", "/groups/simple")
        if isinstance(response, dict):
            groups = response.get(
                "groups",
                response.get("items", response.get("data", response.get("result", []))),
            )
        else:
            groups = response
        if isinstance(groups, dict):
            groups = groups.get("groups", groups.get("items", groups.get("data", [])))
        if not isinstance(groups, list):
            raise AliHappError("پاسخ فهرست گروه‌های علی‌هاپ معتبر نیست.")

        matches = [
            group for group in groups
            if isinstance(group, dict)
            and str(group.get("name", "")).strip().casefold() == "alihapp"
        ]
        if len(matches) != 1:
            raise AliHappError(
                "گروه alihapp در فهرست گروه‌های علی‌هاپ پیدا نشد یا نام آن تکراری است؛ ساخت سرویس متوقف شد."
            )
        group_id = matches[0].get("id")
        try:
            group_id = int(group_id)
        except (TypeError, ValueError):
            group_id = 0
        if group_id <= 0:
            raise AliHappError("شناسه گروه alihapp در پاسخ علی‌هاپ معتبر نیست.")
        return group_id

    async def get_user(self, username):
        return await self.request("GET", f"/user/{quote(str(username), safe='')}")

    async def create_user(self, username, volume_gb=None, expire=None, note=None, data_limit_bytes=None):
        # The panel currently has one access group named "alihapp".
        # Resolve its numeric ID from the API and explicitly assign it so the
        # new user's subscription contains the group's configured hosts.
        group_id = await self.get_default_group_id()
        payload = {
            "username": str(username),
            "proxy_settings": {},
            "group_ids": [group_id],
            "data_limit": int(data_limit_bytes) if data_limit_bytes is not None else int(volume_gb) * 1024 ** 3,
            "data_limit_reset_strategy": "no_reset",
        }
        if expire is not None:
            payload["expire"] = int(expire)
        if note:
            payload["note"] = str(note)[:500]
        return await self.request("POST", "/user", payload=payload)

    async def update_user(self, username, *, volume_gb=None, data_limit_bytes=None, expire=None, status=None):
        payload = {}
        if data_limit_bytes is not None:
            payload["data_limit"] = int(data_limit_bytes)
        elif volume_gb is not None:
            payload["data_limit"] = int(volume_gb) * 1024 ** 3
        if expire is not None:
            payload["expire"] = int(expire)
        if status is not None:
            allowed = {"active", "disabled", "on_hold"}
            if str(status) not in allowed:
                raise AliHappError("وضعیت انتخاب‌شده برای اکانت معتبر نیست.")
            payload["status"] = str(status)
        if not payload:
            raise AliHappError("هیچ تغییری برای تمدید سرویس مشخص نشده است.")
        return await self.request(
            "PUT", f"/user/{quote(str(username), safe='')}", payload=payload
        )

    async def add_user_volume(self, username, add_volume_gb, *, reactivate=False):
        """Increase an existing finite quota without losing concurrent increases.

        This shared method is used by both customer renewals and admin tools.
        """
        amount_gb = int(add_volume_gb)
        if amount_gb <= 0:
            raise AliHappError("مقدار افزایش حجم باید بیشتر از صفر باشد.")

        async with _user_mutation_lock(username):
            current = await self.get_user(username)
            user_data = extract_user_data(current)
            current_limit = int(user_data.get("data_limit") or 0)
            if current_limit <= 0:
                raise AliHappError(
                    "سقف حجم کاربر در علی‌هاپ نامحدود یا نامشخص است؛ افزایش خودکار انجام نشد."
                )

            # Read and write under the same per-username lock. This preserves
            # unused traffic and prevents a parallel renewal/admin increase
            # from writing a stale quota over the newer one.
            new_limit = current_limit + amount_gb * 1024 ** 3
            updated = await self.update_user(
                username,
                data_limit_bytes=new_limit,
                status="active" if reactivate else None,
            )
            return updated, current

    async def set_user_volume_limit(self, username, volume_gb):
        """Replace an account's total quota under the shared mutation lock."""
        amount_gb = int(volume_gb)
        if amount_gb <= 0:
            raise AliHappError("سقف حجم باید بیشتر از صفر باشد.")
        async with _user_mutation_lock(username):
            return await self.update_user(username, volume_gb=amount_gb)

    async def renew_user(self, username, add_volume_gb):
        # A renewal also reactivates an account disabled after expiry.
        updated, current = await self.add_user_volume(
            username, add_volume_gb, reactivate=True
        )
        subscription_url = (
            extract_subscription_url(updated)
            or extract_subscription_url(current)
        )
        return updated, subscription_url

    async def reset_user(self, username):
        return await self.request(
            "POST", f"/user/{quote(str(username), safe='')}/reset"
        )

    async def delete_user(self, username):
        return await self.request(
            "DELETE", f"/user/{quote(str(username), safe='')}"
        )
