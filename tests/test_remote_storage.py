import os
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from bot import remote_storage


class RemoteDatabaseSnapshotValidationTests(unittest.TestCase):
    def test_valid_application_database_snapshot_is_accepted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "snapshot.db")
            with sqlite3.connect(path) as connection:
                connection.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")
                connection.execute("INSERT INTO users (id) VALUES (123)")
            self.assertTrue(remote_storage._validate_database_snapshot(path))

    def test_valid_sqlite_without_required_users_table_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "unrelated.db")
            with sqlite3.connect(path) as connection:
                connection.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
            with self.assertRaisesRegex(RuntimeError, "no users table"):
                remote_storage._validate_database_snapshot(path)

    def test_corrupt_database_snapshot_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "corrupt.db")
            with open(path, "wb") as target:
                target.write(b"not a sqlite database")
            with self.assertRaisesRegex(RuntimeError, "unreadable"):
                remote_storage._validate_database_snapshot(path)

    def test_missing_database_snapshot_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "missing.db")
            with self.assertRaisesRegex(RuntimeError, "missing or empty"):
                remote_storage._validate_database_snapshot(path)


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


    async def test_healthy_live_database_is_never_replaced_by_newer_backup_upload_time(self):
        with (
            patch.object(remote_storage, "_storage_started", True),
            patch.object(
                remote_storage,
                "_get_state_message",
                new=AsyncMock(side_effect=[
                    {"message_id": 1, "caption": "Backup time: 2099-01-01 00:00:00"},
                    None,
                ]),
            ),
            patch.object(remote_storage, "_data_chat_id", return_value=1),
            patch.object(remote_storage, "_config_chat_id", return_value=2),
            patch.object(remote_storage, "database_is_usable", return_value=True),
            patch.object(
                remote_storage,
                "_restore_database_from_message",
                new=AsyncMock(),
            ) as restore_database,
        ):
            restored = await remote_storage.restore_from_remote()

        self.assertTrue(restored)
        restore_database.assert_not_awaited()



if __name__ == "__main__":
    unittest.main()
