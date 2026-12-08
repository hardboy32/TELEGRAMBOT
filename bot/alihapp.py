"""AliHapp / PasarGuard API client for Hermes VPN.

The API key is read only from ALIHAPP_API_KEY. Never put it in config.json
or commit it to the repository.
"""
import os
from urllib.parse import quote

import aiohttp


class AliHappError(RuntimeError):
    pass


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

    async def groups(self):
        return await self.request("GET", "/groups/simple")

    async def users(self):
        return await self.request("GET", "/users")

    async def resolve_groups(self):
        """Resolve all required locations for Hermes multi-location products."""
        countries = {
            "Germany": ("germany", "deutschland", "آلمان", "جرمنی"),
            "Netherlands": ("netherlands", "holland", "nederland", "هلند"),
            "Turkey": ("turkey", "türkiye", "turkiye", "ترکیه", "تورکیه"),
        }

        result = await self.groups()
        groups = result.get("groups", []) if isinstance(result, dict) else []
        if not isinstance(groups, list):
            raise AliHappError("ساختار فهرست گروه‌های علی‌هاپ معتبر نیست.")

        selected_ids = []
        selected_names = []
        for country, aliases in countries.items():
            matches = [
                group for group in groups
                if isinstance(group, dict)
                and any(
                    alias.casefold() in str(group.get("name", "")).casefold()
                    for alias in aliases
                )
            ]
            if len(matches) != 1:
                raise AliHappError(
                    f"برای لوکیشن {country} باید دقیقاً یک گروه در علی‌هاپ وجود داشته باشد؛ "
                    f"تعداد گروه‌های منطبق: {len(matches)}."
                )
            try:
                selected_ids.append(int(matches[0]["id"]))
            except (KeyError, TypeError, ValueError):
                raise AliHappError(f"شناسه گروه لوکیشن {country} معتبر نیست.")
            selected_names.append(str(matches[0].get("name") or country))

        return selected_ids, selected_names

    async def get_user(self, username):
        return await self.request("GET", f"/user/{quote(str(username), safe='')}")

    async def create_user(self, username, volume_gb, group_ids, expire=None, note=None):
        # Every Hermes product is multi-location: attach all configured locations.
        # PasarGuard data_limit is expressed in bytes.
        normalized_group_ids = sorted({int(group_id) for group_id in group_ids})
        if not normalized_group_ids:
            raise AliHappError("هیچ گروه لوکیشنی برای ساخت کاربر انتخاب نشده است.")
        payload = {
            "username": str(username),
            "data_limit": int(volume_gb) * 1024 ** 3,
            "group_ids": normalized_group_ids,
        }
        if expire is not None:
            payload["expire"] = int(expire)
        if note:
            payload["note"] = str(note)[:500]
        return await self.request("POST", "/user", payload=payload)

    async def update_user(self, username, *, volume_gb=None, data_limit_bytes=None, group_id=None, expire=None):
        payload = {}
        if data_limit_bytes is not None:
            payload["data_limit"] = int(data_limit_bytes)
        elif volume_gb is not None:
            payload["data_limit"] = int(volume_gb) * 1024 ** 3
        if group_id is not None:
            payload["group_ids"] = [int(group_id)]
        if expire is not None:
            payload["expire"] = int(expire)
        if not payload:
            raise AliHappError("هیچ تغییری برای تمدید سرویس مشخص نشده است.")
        return await self.request(
            "PUT", f"/user/{quote(str(username), safe='')}", payload=payload
        )

    async def renew_user(self, username, add_volume_gb):
        current = await self.get_user(username)
        user_data = current.get("user", current) if isinstance(current, dict) else {}
        current_limit = int(user_data.get("data_limit") or 0)
        if current_limit <= 0:
            raise AliHappError(
                "سقف حجم کاربر در علی‌هاپ نامحدود یا نامشخص است؛ تمدید حجمی خودکار انجام نشد."
            )
        # Increase the existing cap, preserving any unused traffic.
        new_limit = current_limit + int(add_volume_gb) * 1024 ** 3
        updated = await self.update_user(
            username, data_limit_bytes=new_limit
        )
        updated_data = updated.get("user", updated) if isinstance(updated, dict) else {}
        subscription_url = (
            updated_data.get("subscription_url")
            or updated_data.get("subscription_link")
            or updated_data.get("subscription")
            or user_data.get("subscription_url")
            or user_data.get("subscription_link")
            or user_data.get("subscription")
            or ""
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
