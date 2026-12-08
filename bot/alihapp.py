"""AliHapp / PasarGuard API client for Hermes VPN.

The API key is read only from ALIHAPP_API_KEY. Never put it in config.json
or commit it to the repository.
"""
import asyncio
import os
from urllib.parse import quote

import aiohttp


class AliHappError(RuntimeError):
    pass


# A renewal is a read-modify-write operation. Serialize it per username so
# simultaneous paid renewals cannot overwrite each other's volume increase.
_RENEW_LOCKS = {}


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

    async def nodes(self):
        """Read configured panel nodes; availability depends on AliHapp build and API scope."""
        return await self.request("GET", "/nodes")

    async def get_node(self, node_id):
        return await self.request("GET", f"/node/{int(node_id)}")

    async def get_default_group_id(self):
        """Resolve the single Hermes access group by its stable panel name."""
        response = await self.request("GET", "/groups/simple?all=true")
        if isinstance(response, dict):
            groups = response.get("groups", response.get("items", response.get("data", [])))
        else:
            groups = response
        if not isinstance(groups, list):
            raise AliHappError("پاسخ فهرست گروه‌های علی‌هاپ معتبر نیست.")

        matches = [
            group for group in groups
            if isinstance(group, dict)
            and str(group.get("name", "")).strip().casefold() == "alihapp"
        ]
        if len(matches) != 1:
            raise AliHappError(
                "گروه alihapp در پنل علی‌هاپ پیدا نشد یا نام آن تکراری است؛ ساخت سرویس متوقف شد."
            )
        group_id = matches[0].get("id")
        if not isinstance(group_id, int) or group_id <= 0:
            raise AliHappError("شناسه گروه alihapp در پاسخ علی‌هاپ معتبر نیست.")

        details = await self.request("GET", f"/group/{group_id}")
        if not isinstance(details, dict):
            raise AliHappError("جزئیات گروه alihapp از علی‌هاپ دریافت نشد.")
        if details.get("is_disabled") is True:
            raise AliHappError("گروه alihapp در پنل علی‌هاپ غیرفعال است.")
        inbound_tags = details.get("inbound_tags")
        if not isinstance(inbound_tags, list) or not inbound_tags:
            raise AliHappError(
                "گروه alihapp هیچ Inbound فعالی ندارد؛ ابتدا تنظیمات گروه را در پنل بررسی کنید."
            )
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

    async def renew_user(self, username, add_volume_gb):
        normalized_username = str(username).strip().casefold()
        lock = _RENEW_LOCKS.setdefault(normalized_username, asyncio.Lock())
        async with lock:
            current = await self.get_user(username)
            user_data = extract_user_data(current)
            current_limit = int(user_data.get("data_limit") or 0)
            if current_limit <= 0:
                raise AliHappError(
                    "سقف حجم کاربر در علی‌هاپ نامحدود یا نامشخص است؛ تمدید حجمی خودکار انجام نشد."
                )
            # Increase the existing cap, preserving any unused traffic.
            new_limit = current_limit + int(add_volume_gb) * 1024 ** 3
            # Renewals must also reactivate an account that AliHapp marked
            # disabled after expiry; otherwise added traffic can remain unusable.
            updated = await self.update_user(
                username, data_limit_bytes=new_limit, status="active"
            )
            subscription_url = extract_subscription_url(updated) or extract_subscription_url(current)
            return updated, subscription_url

    async def reset_user(self, username):
        return await self.request(
            "POST", f"/user/{quote(str(username), safe='')}/reset"
        )

    async def delete_user(self, username):
        return await self.request(
            "DELETE", f"/user/{quote(str(username), safe='')}"
        )
