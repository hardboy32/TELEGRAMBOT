"""HermesPanel / سرویس پنل API client for Hermes VPN.

The API key is read only from HERMES_PANEL_API_KEY. Never put it in config.json
or commit it to the repository.
"""
import asyncio
import os
import secrets
from urllib.parse import quote

import aiohttp


class HermesPanelError(RuntimeError):
    pass


# Volume increases are read-modify-write operations. Serialize every
# caller (customer renewals and admin increases) by username so concurrent
# operations cannot overwrite one another's new data limit.
_USER_MUTATION_LOCKS = {}


def _user_mutation_lock(username):
    normalized = str(username or "").strip().casefold()
    if not normalized:
        raise HermesPanelError("نام کاربری برای تغییر حجم معتبر نیست.")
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
    """Use the exact requested name, or try every possible two-digit suffix."""
    base = str(base_username or "").strip()
    if len(base) < 6:
        raise HermesPanelError("نام کاربری باید حداقل ۶ کاراکتر باشد.")
    if len(base) > 30:
        raise HermesPanelError("نام کاربری نباید بیشتر از ۳۰ کاراکتر باشد.")

    async def is_taken(candidate):
        try:
            payload = await api.get_user(candidate)
        except HermesPanelError as exc:
            message = str(exc).casefold()
            if "404" in message or "not found" in message:
                return False
            raise

        data = extract_user_data(payload)
        remote_username = str(data.get("username") or "").strip()
        if remote_username and remote_username.casefold() != candidate.casefold():
            raise HermesPanelError(
                "پاسخ بررسی نام کاربری از سرویس قابل تشخیص نیست؛ دوباره تلاش کنید."
            )
        # A successful lookup means the requested name is already occupied.
        return True

    if not await is_taken(base):
        return base

    # Try all 100 two-digit suffixes in a randomized order. Never append
    # one, three, or more digits, and never return an unchecked candidate.
    for value in secrets.SystemRandom().sample(range(100), 100):
        candidate = f"{base}{value:02d}"
        if not await is_taken(candidate):
            return candidate

    raise HermesPanelError(
        "نام کاربری اصلی و تمام پسوندهای دورقمی ممکن قبلاً استفاده شده‌اند؛ لطفاً نام دیگری انتخاب کنید."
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


class HermesPanelClient:
    def __init__(self, base_url=None, api_key=None, timeout=20, group_name=None):
        self.base_url = (base_url or os.getenv("HERMES_PANEL_API_URL", "")).strip().rstrip("/")
        self.api_key = api_key or os.getenv("HERMES_PANEL_API_KEY", "").strip()
        self.group_name = (
            str(group_name).strip() if group_name is not None
            else os.getenv("HERMES_PANEL_GROUP_NAME", "").strip()
        )
        self.timeout = aiohttp.ClientTimeout(total=timeout)

    @property
    def configured(self):
        return bool(self.api_key and self.base_url)

    async def request(self, method, path, *, payload=None):
        if not self.base_url:
            raise HermesPanelError("نشانی اتصال پنل هرمس در HERMES_PANEL_API_URL تنظیم نشده است.")
        if not self.api_key:
            raise HermesPanelError("کلید اتصال پنل هرمس در HERMES_PANEL_API_KEY تنظیم نشده است.")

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
                        raise HermesPanelError(
                            f"خطای سرویس پنل هرمس ({response.status}): {detail}"
                        )
                    if not raw:
                        return {}
                    try:
                        return await response.json(content_type=None)
                    except Exception:
                        return {"raw": raw}
        except aiohttp.ClientError as exc:
            raise HermesPanelError(f"ارتباط با سرویس پنل هرمس برقرار نشد: {exc}") from exc

    async def admin_info(self):
        return await self.request("GET", "/admin")

    async def users(self):
        return await self.request("GET", "/users")

    async def get_default_group_id(self):
        """Resolve the single Hermes access group by its stable panel name."""
        # Use only the documented simple-groups endpoint. The HermesPanel API
        # documentation does not expose /group/{id}, and the optional
        # ?all=true parameter can trigger an unnecessary groups.read denial.
        if not self.group_name:
            raise HermesPanelError(
                "نام گروه دسترسی در HERMES_PANEL_GROUP_NAME تنظیم نشده است."
            )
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
            raise HermesPanelError("پاسخ فهرست گروه‌های دسترسی معتبر نیست.")

        matches = [
            group for group in groups
            if isinstance(group, dict)
            and str(group.get("name", "")).strip().casefold() == self.group_name.casefold()
        ]
        if len(matches) != 1:
            raise HermesPanelError(
                "گروه دسترسی هرمس در پنل پیدا نشد یا نام آن تکراری است؛ ساخت اشتراک متوقف شد."
            )
        group_id = matches[0].get("id")
        try:
            group_id = int(group_id)
        except (TypeError, ValueError):
            group_id = 0
        if group_id <= 0:
            raise HermesPanelError("شناسه گروه دسترسی هرمس معتبر نیست.")
        return group_id

    async def get_user(self, username):
        return await self.request("GET", f"/user/{quote(str(username), safe='')}")

    async def create_user(self, username, volume_gb=None, expire=None, note=None, data_limit_bytes=None):
        # Resolve the configured access-group ID and explicitly assign it so the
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
                raise HermesPanelError("وضعیت انتخاب‌شده برای اکانت معتبر نیست.")
            payload["status"] = str(status)
        if not payload:
            raise HermesPanelError("هیچ تغییری برای تمدید سرویس مشخص نشده است.")
        return await self.request(
            "PUT", f"/user/{quote(str(username), safe='')}", payload=payload
        )

    async def add_user_volume(self, username, add_volume_gb, *, reactivate=False):
        """Increase an existing finite quota without losing concurrent increases.

        This shared method is used by both customer renewals and admin tools.
        """
        amount_gb = int(add_volume_gb)
        if amount_gb <= 0:
            raise HermesPanelError("مقدار افزایش حجم باید بیشتر از صفر باشد.")

        async with _user_mutation_lock(username):
            current = await self.get_user(username)
            user_data = extract_user_data(current)
            current_limit = int(user_data.get("data_limit") or 0)
            if current_limit <= 0:
                raise HermesPanelError(
                    "سقف حجم کاربر در پنل هرمس نامحدود یا نامشخص است؛ افزایش خودکار انجام نشد."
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
            raise HermesPanelError("سقف حجم باید بیشتر از صفر باشد.")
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
