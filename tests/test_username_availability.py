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

    async def test_adds_exactly_two_digits_when_base_is_taken(self):
        api = FakeAliHapp({"RIYA2234"})
        result = await find_available_username(api, "RIYA2234")
        self.assertTrue(result.startswith("RIYA2234"))
        self.assertEqual(len(result), len("RIYA2234") + 2)
        self.assertNotIn(result.casefold(), api.occupied)

    async def test_rejects_names_shorter_than_six_characters(self):
        api = FakeAliHapp(set())
        with self.assertRaisesRegex(AliHappError, "حداقل ۶"):
            await find_available_username(api, "abc")
        self.assertEqual(api.checked, [])

    async def test_checks_all_two_digit_options_before_giving_up(self):
        base = "RIYA2234"
        occupied = {base, *(f"{base}{n:02d}" for n in range(100))}
        api = FakeAliHapp(occupied)
        with self.assertRaisesRegex(AliHappError, "تمام پسوندهای دورقمی"):
            await find_available_username(api, base)
        self.assertEqual(len(api.checked), 101)

    async def test_never_uses_more_than_two_suffix_digits(self):
        base = "RIYA2234"

        class ControlledAliHapp:
            async def get_user(self, username):
                if username == base or len(username) == len(base) + 2:
                    return {"username": username}
                raise AliHappError("404 User not found")

        result = await find_available_username(ControlledAliHapp(), base)
        self.assertEqual(len(result) - len(base), 2)



if __name__ == "__main__":
    unittest.main()
