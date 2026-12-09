import unittest
from unittest.mock import patch

from bot import store_control


class StoreControlPersistenceTests(unittest.TestCase):
    def test_failed_save_restores_previous_purchase_state(self):
        config = {"purchase_open": True}
        with patch.object(store_control, "_save", return_value=False):
            self.assertFalse(
                store_control._toggle_setting(config, "purchase_open")
            )
        self.assertTrue(config["purchase_open"])

    def test_failed_save_removes_unpersisted_default_override(self):
        config = {}
        with patch.object(store_control, "_save", return_value=False):
            self.assertFalse(
                store_control._toggle_setting(config, "renew_open")
            )
        self.assertNotIn("renew_open", config)

    def test_successful_save_keeps_new_state(self):
        config = {"purchase_open": True}
        with patch.object(store_control, "_save", return_value=True):
            self.assertTrue(
                store_control._toggle_setting(config, "purchase_open")
            )
        self.assertFalse(config["purchase_open"])


if __name__ == "__main__":
    unittest.main()
