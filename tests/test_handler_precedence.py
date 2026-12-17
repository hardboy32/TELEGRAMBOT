import ast
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _module(path):
    return ast.parse((ROOT / path).read_text(encoding="utf-8"))


def _function(path, function_name):
    tree = _module(path)
    return next(
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == function_name
    )


def _message_handler_group(path, function_name):
    function = _function(path, function_name)
    for decorator in function.decorator_list:
        if not isinstance(decorator, ast.Call):
            continue
        target = decorator.func
        if not isinstance(target, ast.Attribute) or target.attr != "on_message":
            continue
        for keyword in decorator.keywords:
            if keyword.arg == "group":
                return ast.literal_eval(keyword.value)
        return 0
    raise AssertionError(f"{function_name} has no on_message decorator")


def _keyboard_labels(path, function_name):
    function = _function(path, function_name)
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


def _navigation_labels(path, function_name):
    function = _function(path, function_name)
    for node in ast.walk(function):
        if isinstance(node, ast.Assign):
            if any(
                isinstance(target, ast.Name) and target.id == "navigation_labels"
                for target in node.targets
            ):
                return set(ast.literal_eval(node.value))
    raise AssertionError(f"{function_name} has no navigation_labels set")


class HandlerPrecedenceTests(unittest.TestCase):
    def test_sales_controls_are_not_shadowed_by_global_navigation_handler(self):
        # The admin cancellation handler owns group -20 and matches all private
        # text messages. Sales gates therefore need their own later group.
        self.assertEqual(
            _message_handler_group("bot/admin_handlers.py", "cancel_admin_input_on_customer_navigation"),
            -20,
        )
        self.assertEqual(
            _message_handler_group("bot/store_control.py", "store_control_message"),
            -18,
        )
        self.assertEqual(
            _message_handler_group("bot/store_control.py", "purchase_gate"),
            -17,
        )
        self.assertEqual(
            _message_handler_group("bot/store_control.py", "renew_gate"),
            -17,
        )

    def test_ali_admin_text_and_admin_media_run_before_broad_broadcast_handler(self):
        broadcast_group = _message_handler_group(
            "bot/admin_handlers.py", "admin_broadcast_message"
        )
        self.assertEqual(broadcast_group, -2)
        self.assertEqual(
            _message_handler_group("bot/ali_admin.py", "ali_admin_text"),
            -3,
        )
        self.assertEqual(
            _message_handler_group("bot/admin_handlers.py", "admin_media"),
            -3,
        )

    def test_all_reply_keyboard_labels_cancel_admin_and_ali_admin_input_states(self):
        user_labels = _keyboard_labels("bot/keyboards.py", "main_menu")
        admin_labels = _keyboard_labels("bot/admin_handlers.py", "admin_reply_menu")
        all_labels = user_labels | admin_labels

        admin_navigation = _navigation_labels(
            "bot/admin_handlers.py", "cancel_admin_input_on_customer_navigation"
        )
        ali_navigation = _navigation_labels(
            "bot/ali_admin.py", "cancel_ali_admin_input_on_customer_navigation"
        )

        self.assertEqual(sorted(all_labels - admin_navigation), [])
        self.assertEqual(sorted(all_labels - ali_navigation), [])

    def test_card_and_wallet_confirmation_callbacks_share_per_user_lock(self):
        for handler in (
            "confirm_wallet_order",
            "confirm_order",
            "confirm_wallet_renew",
            "confirm_renew",
        ):
            with self.subTest(handler=handler):
                function = _function("bot/user_handlers.py", handler)
                self.assertTrue(
                    any(
                        isinstance(
                            decorator.func if isinstance(decorator, ast.Call) else decorator,
                            ast.Name,
                        )
                        and (
                            decorator.func if isinstance(decorator, ast.Call) else decorator
                        ).id == "serialize_user_order_action"
                        for decorator in function.decorator_list
                    ),
                    f"{handler} must serialize against other order actions for the same customer",
                )

    def test_start_and_admin_commands_reset_stale_input_states(self):
        for path, name in (
            ("bot/admin_handlers.py", "cancel_admin_input_on_customer_navigation"),
            ("bot/ali_admin.py", "cancel_ali_admin_input_on_customer_navigation"),
        ):
            with self.subTest(handler=name, path=path):
                source = ast.get_source_segment(
                    (ROOT / path).read_text(encoding="utf-8"),
                    _function(path, name)
                )
                self.assertIn('text in {"/start", "/admin"}', source)


if __name__ == "__main__":
    unittest.main()
