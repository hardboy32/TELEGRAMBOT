import unittest

from bot.hermes_panel import HermesPanelError, find_available_username


class FakeHermesPanel:
    def __init__(self, occupied):
        self.occupied = {str(name).casefold() for name in occupied}
        self.checked = []

    async def get_user(self, username):
        self.checked.append(username)
        if str(username).casefold() in self.occupied:
            return {"username": username}
        raise HermesPanelError("خطای API پنل هرمس (404): User not found")


class UsernameAvailabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_uses_exact_requested_name_when_it_is_free(self):
        api = FakeHermesPanel(set())
        result = await find_available_username(api, "RIYA2234")
        self.assertEqual(result, "RIYA2234")
        self.assertEqual(api.checked, ["RIYA2234"])

    async def test_adds_exactly_two_digits_when_base_is_taken(self):
        api = FakeHermesPanel({"RIYA2234"})
        result = await find_available_username(api, "RIYA2234")
        self.assertTrue(result.startswith("RIYA2234"))
        self.assertEqual(len(result), len("RIYA2234") + 2)
        self.assertNotIn(result.casefold(), api.occupied)

    async def test_rejects_names_shorter_than_six_characters(self):
        api = FakeHermesPanel(set())
        with self.assertRaisesRegex(HermesPanelError, "حداقل ۶"):
            await find_available_username(api, "abc")
        self.assertEqual(api.checked, [])

    async def test_checks_all_two_digit_options_before_giving_up(self):
        base = "RIYA2234"
        occupied = {base, *(f"{base}{n:02d}" for n in range(100))}
        api = FakeHermesPanel(occupied)
        with self.assertRaisesRegex(HermesPanelError, "تمام پسوندهای دورقمی"):
            await find_available_username(api, base)
        self.assertEqual(len(api.checked), 101)

    async def test_never_uses_more_than_two_suffix_digits(self):
        base = "RIYA2234"

        class ControlledHermesPanel:
            def __init__(self):
                self.checked = []

            async def get_user(self, username):
                self.checked.append(username)
                if username == base:
                    return {"username": username}
                if len(username) == len(base) + 2:
                    raise HermesPanelError("404 User not found")
                return {"username": username}

        api = ControlledHermesPanel()
        result = await find_available_username(api, base)
        self.assertEqual(len(result) - len(base), 2)
        self.assertTrue(
            all(name == base or len(name) == len(base) + 2 for name in api.checked)
        )



if __name__ == "__main__":
    unittest.main()
