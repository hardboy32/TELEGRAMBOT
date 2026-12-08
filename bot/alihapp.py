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

    async def get_user(self, username):
        return await self.request("GET", f"/user/{quote(str(username), safe='')}")

    async def create_user(self, username, volume_gb, group_id, expire=None, note=None):
        # PasarGuard data_limit is expressed in bytes. A null expire means
        # traffic-limited service without a time expiry.
        payload = {
            "username": str(username),
            "data_limit": int(volume_gb) * 1024 ** 3,
            "group_ids": [int(group_id)],
        }
        if expire is not None:
            payload["expire"] = int(expire)
        if note:
            payload["note"] = str(note)[:500]
        return await self.request("POST", "/user", payload=payload)

    async def update_user(self, username, *, volume_gb=None, group_id=None, expire=None):
        payload = {}
        if volume_gb is not None:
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

    async def reset_user(self, username):
        return await self.request(
            "POST", f"/user/{quote(str(username), safe='')}/reset"
        )

    async def delete_user(self, username):
        return await self.request(
            "DELETE", f"/user/{quote(str(username), safe='')}"
        )
