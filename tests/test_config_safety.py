import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from bot import helpers, remote_storage
from app import _apply_config_defaults


class ConfigSecretTests(unittest.TestCase):
    def test_added_admins_are_payment_only_and_first_admin_is_primary(self):
        config = {"admin_ids": ["100", 200, "200", "invalid", -1]}
        self.assertTrue(helpers.admin(100, config))
        self.assertTrue(helpers.admin(200, config))
        self.assertTrue(helpers.primary_admin(100, config))
        self.assertFalse(helpers.primary_admin(200, config))
        self.assertFalse(helpers.primary_admin(300, config))

    def test_missing_legacy_config_keys_receive_defaults_without_overwriting_saved_values(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            defaults_path = os.path.join(temp_dir, "config.defaults.json")
            with open(defaults_path, "w", encoding="utf-8") as target:
                json.dump({
                    "buy_enabled": True,
                    "renew_enabled": True,
                    "festival_enabled": False,
                    "support_username": "@default_support",
                }, target)

            restored = {
                "buy_enabled": False,
                "support_username": "@custom_support",
            }
            merged = _apply_config_defaults(restored, defaults_path)

        self.assertIs(merged, restored)
        self.assertFalse(merged["buy_enabled"])
        self.assertTrue(merged["renew_enabled"])
        self.assertFalse(merged["festival_enabled"])
        self.assertEqual(merged["support_username"], "@custom_support")


    def test_save_config_never_persists_api_credentials(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "config.json")
            helpers.save_config({
                "API_ID": 123,
                "api_hash": "hash-secret",
                "BOT_TOKEN": "bot-secret",
                "payment_card": "4111111111111111",
                "payment_name": "Card Owner",
                "HERMES_PANEL_API_KEY": "panel-secret",
                "support_username": "@hermes",
            }, path)
            with open(path, "r", encoding="utf-8") as source:
                saved = json.load(source)
        self.assertEqual(saved, {"support_username": "@hermes"})

    def test_remote_config_snapshot_strips_case_insensitive_secrets(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "config.json")
            with open(path, "w", encoding="utf-8") as target:
                json.dump({
                    "BOT_TOKEN": "bot-secret",
                    "HERMES_PANEL_API_KEY": "panel-secret",
                    "support_username": "@hermes",
                }, target)
            with patch.object(remote_storage, "CONFIG_PATH", path):
                snapshot = remote_storage._sanitized_config()
        self.assertEqual(snapshot, {"support_username": "@hermes"})


class RemoteStorageTokenTests(unittest.IsolatedAsyncioTestCase):
    async def test_start_storage_refreshes_token_resolved_after_import(self):
        with (
            patch.dict(os.environ, {"BOT_TOKEN": "resolved-token"}),
            patch.object(remote_storage, "BOT_TOKEN", None),
            patch.object(remote_storage, "_get_chat_info", new=AsyncMock(side_effect=[
                {"id": 1}, {"id": 2}, {"id": 3}
            ])),
        ):
            started = await remote_storage.start_storage(object())
            self.assertTrue(started)
            self.assertEqual(remote_storage.BOT_TOKEN, "resolved-token")
            with patch.object(remote_storage, "sync_all", new=AsyncMock(return_value=True)):
                await remote_storage.stop_storage()


if __name__ == "__main__":
    unittest.main()
