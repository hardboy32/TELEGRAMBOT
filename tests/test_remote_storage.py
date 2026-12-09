import unittest
from unittest.mock import AsyncMock, patch

from bot import remote_storage


class RemoteStorageRestoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_host_forces_restore_of_pinned_config(self):
        with (
            patch.object(remote_storage, "_storage_started", True),
            patch.object(
                remote_storage,
                "_get_state_message",
                new=AsyncMock(side_effect=[None, {"message_id": 2}]),
            ),
            patch.object(remote_storage, "_data_chat_id", return_value=1),
            patch.object(remote_storage, "_config_chat_id", return_value=2),
            patch.object(remote_storage, "database_is_usable", return_value=True),
            patch.object(remote_storage, "_backup_message_timestamp", return_value=100),
            patch.object(remote_storage, "_mtime", return_value=1000),
            patch.object(
                remote_storage,
                "_restore_config_from_message",
                new=AsyncMock(),
            ) as restore_config,
        ):
            restored = await remote_storage.restore_from_remote(force_config=True)

        self.assertTrue(restored)
        restore_config.assert_awaited_once()

    async def test_config_restore_failure_fails_the_whole_restore(self):
        with (
            patch.object(remote_storage, "_storage_started", True),
            patch.object(
                remote_storage,
                "_get_state_message",
                new=AsyncMock(side_effect=[None, {"message_id": 2}]),
            ),
            patch.object(remote_storage, "_data_chat_id", return_value=1),
            patch.object(remote_storage, "_config_chat_id", return_value=2),
            patch.object(remote_storage, "database_is_usable", return_value=True),
            patch.object(remote_storage, "_backup_message_timestamp", return_value=100),
            patch.object(remote_storage, "_mtime", return_value=1000),
            patch.object(
                remote_storage,
                "_restore_config_from_message",
                new=AsyncMock(side_effect=RuntimeError("corrupt config archive")),
            ),
        ):
            restored = await remote_storage.restore_from_remote(force_config=True)

        self.assertFalse(restored)

    async def test_normal_restore_keeps_newer_local_config(self):
        with (
            patch.object(remote_storage, "_storage_started", True),
            patch.object(
                remote_storage,
                "_get_state_message",
                new=AsyncMock(side_effect=[None, {"message_id": 2}]),
            ),
            patch.object(remote_storage, "_data_chat_id", return_value=1),
            patch.object(remote_storage, "_config_chat_id", return_value=2),
            patch.object(remote_storage, "database_is_usable", return_value=True),
            patch.object(remote_storage, "_backup_message_timestamp", return_value=100),
            patch.object(remote_storage, "_mtime", return_value=1000),
            patch.object(
                remote_storage,
                "_restore_config_from_message",
                new=AsyncMock(),
            ) as restore_config,
        ):
            restored = await remote_storage.restore_from_remote()

        self.assertTrue(restored)
        restore_config.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
