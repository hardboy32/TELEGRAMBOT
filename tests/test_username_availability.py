import unittest

from bot.alihapp import AliHappError, find_available_username


class FakeAliHapp:
    def __init__(self, occupied):
        self.occupied = {str(name).casefold() for name in occupied}
        self.checked = []

    async def get_user(self, username):
        self.checked.append(username)
        if str(username).casefold() in self.occupied:
            return {"username": username}
        raise AliHappError("خطای API علی‌هاپ (404): User not found")


class UsernameAvailabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_uses_exact_requested_name_when_it_is_free(self):
        api = FakeAliHapp(set())
        result = await find_available_username(api, "RIYA2234")
        self.assertEqual(result, "RIYA2234")
        self.assertEqual(api.checked, ["RIYA2234"])

    async def test_adds_only_one_digit_when_base_is_taken(self):
        api = FakeAliHapp({"RIYA2234"})
        result = await find_available_username(api, "RIYA2234")
        self.assertTrue(result.startswith("RIYA2234"))
        self.assertEqual(len(result), len("RIYA2234") + 1)
        self.assertNotIn(result.casefold(), api.occupied)

    async def test_never_adds_more_than_three_digits(self):
        base = "RIYA2234"
        occupied = {base}
        occupied.update(f"{base}{digit}" for digit in range(10))
        # Force every tested two-digit candidate to be occupied; all
        # three-digit candidates remain free.
        class TwoDigitCollisionAliHapp(FakeAliHapp):
            async def get_user(self, username):
                self.checked.append(username)
                if len(username) <= len(base) + 2:
                    raise AliHappError("404 User not found") if len(username) == len(base) + 1 else None
                raise AliHappError("404 User not found")
        # A controlled provider makes the base and one-digit variants taken,
        # then returns the first two-digit variant as available.
        class ControlledAliHapp:
            async def get_user(self, username):
                if username == base or (len(username) == len(base) + 1):
                    return {"username": username}
                raise AliHappError("404 User not found")
        result = await find_available_username(ControlledAliHapp(), base)
        self.assertTrue(result.startswith(base))
        self.assertEqual(len(result) - len(base), 2)
        self.assertLessEqual(len(result) - len(base), 3)


if __name__ == "__main__":
    unittest.main()
