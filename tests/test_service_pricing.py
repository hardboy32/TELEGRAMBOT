import os
import tempfile
import unittest

from bot import database


class ServicePricingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = database.DB_PATH
        database.DB_PATH = os.path.join(self.temp_dir.name, "test.db")
        database.init_db()
        database.set_setting("price_per_gb", 8000)
        self.service_id = database.add_service("Hermes package", 10, 70000)

    def tearDown(self):
        database.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_editing_package_volume_recalculates_price_from_current_rate(self):
        self.assertTrue(
            database.update_service(self.service_id, volume_gb=25)
        )
        service = database.get_service(self.service_id)
        self.assertEqual(service["volume_gb"], 25)
        self.assertEqual(service["price"], 200000)

    def test_explicit_custom_price_is_preserved_when_volume_is_also_updated(self):
        self.assertTrue(
            database.update_service(
                self.service_id, volume_gb=25, price=175000
            )
        )
        service = database.get_service(self.service_id)
        self.assertEqual(service["volume_gb"], 25)
        self.assertEqual(service["price"], 175000)


if __name__ == "__main__":
    unittest.main()
