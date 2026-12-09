import os
import sqlite3
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from bot import backup


class BackupArchiveValidationTests(unittest.TestCase):
    def test_rejects_unexpected_nested_archive_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = os.path.join(temp_dir, "cafe_hermes.db")
            with sqlite3.connect(db_path) as conn:
                conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")

            archive_path = os.path.join(temp_dir, "malformed.zip")
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.write(db_path, "cafe_hermes.db")
                archive.writestr("nested/config.json", "{}")

            with patch.object(backup, "BACKUP_DIR", temp_dir):
                result = backup.inspect_backup(archive_path)

            self.assertFalse(result["ok"])
            self.assertIn("معتبر نیست", result["message"])

    def test_accepts_expected_archive_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = os.path.join(temp_dir, "cafe_hermes.db")
            with sqlite3.connect(db_path) as conn:
                conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY)")

            archive_path = os.path.join(temp_dir, "valid.zip")
            with zipfile.ZipFile(archive_path, "w") as archive:
                archive.write(db_path, "cafe_hermes.db")

            with patch.object(backup, "BACKUP_DIR", temp_dir):
                result = backup.inspect_backup(archive_path)

            self.assertTrue(result["ok"])
            self.assertEqual(result["users"], 0)


if __name__ == "__main__":
    unittest.main()
