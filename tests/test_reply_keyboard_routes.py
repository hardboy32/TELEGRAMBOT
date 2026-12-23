import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _function(source_path, function_name):
    tree = ast.parse((ROOT / source_path).read_text(encoding="utf-8"))
    return next(
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == function_name
    )


def _keyboard_labels(source_path, function_name):
    function = _function(source_path, function_name)
    labels = set()
    for node in ast.walk(function):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Name) or node.func.id != "KeyboardButton":
            continue
        if node.args and isinstance(node.args[0], ast.Constant):
            if isinstance(node.args[0].value, str):
                labels.add(node.args[0].value)
    return labels


def _text_routes(source_path, function_name):
    function = _function(source_path, function_name)
    labels = set()
    for node in ast.walk(function):
        if not isinstance(node, ast.Compare):
            continue
        if not isinstance(node.left, ast.Name) or node.left.id != "text":
            continue
        for operator, comparator in zip(node.ops, node.comparators):
            if isinstance(operator, ast.Eq) and isinstance(comparator, ast.Constant):
                if isinstance(comparator.value, str):
                    labels.add(comparator.value)
            elif isinstance(operator, ast.In) and isinstance(comparator, (ast.Tuple, ast.List, ast.Set)):
                labels.update(
                    item.value for item in comparator.elts
                    if isinstance(item, ast.Constant) and isinstance(item.value, str)
                )
    return labels


class ReplyKeyboardRouteTests(unittest.TestCase):
    def test_customer_menu_buttons_have_text_handlers(self):
        labels = _keyboard_labels("bot/keyboards.py", "main_menu")
        routes = _text_routes("bot/user_handlers.py", "user_text")
        routes |= _text_routes("bot/admin_handlers.py", "admin_text")
        missing = sorted(labels - routes)
        self.assertEqual(missing, [], f"Unrouted customer menu buttons: {missing}")

    def test_admin_menu_buttons_have_text_handlers(self):
        labels = _keyboard_labels("bot/admin_handlers.py", "admin_reply_menu")
        routes = _text_routes("bot/admin_handlers.py", "admin_text")
        # Sales control is intentionally implemented in its own module.
        store_control = _function("bot/store_control.py", "store_control_message")
        store_source = ast.get_source_segment(
            (ROOT / "bot/store_control.py").read_text(encoding="utf-8"),
            store_control,
        )
        self.assertIn('"⏸ کنترل فروش"', store_source)
        self.assertIn("primary_admin", store_source)
        routes.add("⏸ کنترل فروش")
        missing = sorted(labels - routes)
        self.assertEqual(missing, [], f"Unrouted admin menu buttons: {missing}")

    def test_payment_and_navigation_keyboard_buttons_have_routes(self):
        user_routes = _text_routes("bot/user_handlers.py", "user_text")
        admin_routes = _text_routes("bot/admin_handlers.py", "admin_text")
        routes = user_routes | admin_routes
        for path, name in (
            ("bot/keyboards.py", "payment_reply_keyboard"),
            ("bot/keyboards.py", "services_reply_keyboard"),
            ("bot/keyboards.py", "tutorials_reply_keyboard"),
            ("bot/keyboards.py", "subscriptions_reply_keyboard"),
            ("bot/keyboards.py", "back_home_keyboard"),
        ):
            with self.subTest(keyboard=name):
                labels = _keyboard_labels(path, name)
                missing = sorted(labels - routes)
                self.assertEqual(missing, [], f"Unrouted buttons in {name}: {missing}")


    def test_streamer_reply_button_opens_management_without_intermediate_button(self):
        source = (ROOT / "bot/admin_handlers.py").read_text(encoding="utf-8")
        function = _function("bot/admin_handlers.py", "admin_text")
        segment = ast.get_source_segment(source, function)
        self.assertIn('if text == "🎥 مدیریت استریمرها":', segment)
        self.assertIn("await show_admin_affiliates_home(message)", segment)
        self.assertNotIn("ورود به مدیریت استریمرها", segment)



if __name__ == "__main__":
    unittest.main()
