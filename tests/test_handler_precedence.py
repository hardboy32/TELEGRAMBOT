import ast
from pathlib import Path
import unittest

from bot.user_handlers import _workflow_feature_key, _workflow_sales_gate_key
from bot.helpers import (
    service_name_from_volume, service_name_after_volume_change,
    service_admin_button_label
)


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

    def test_panel_admin_text_and_admin_media_run_before_broad_broadcast_handler(self):
        broadcast_group = _message_handler_group(
            "bot/admin_handlers.py", "admin_broadcast_message"
        )
        self.assertEqual(broadcast_group, -2)
        self.assertEqual(
            _message_handler_group("bot/panel_admin.py", "panel_admin_text"),
            -3,
        )
        self.assertEqual(
            _message_handler_group("bot/admin_handlers.py", "admin_media"),
            -3,
        )

    def test_all_reply_keyboard_labels_cancel_admin_and_panel_admin_input_states(self):
        user_labels = _keyboard_labels("bot/keyboards.py", "main_menu")
        admin_labels = _keyboard_labels("bot/admin_handlers.py", "admin_reply_menu")
        all_labels = user_labels | admin_labels

        admin_navigation = _navigation_labels(
            "bot/admin_handlers.py", "cancel_admin_input_on_customer_navigation"
        )
        ali_navigation = _navigation_labels(
            "bot/panel_admin.py", "cancel_panel_admin_input_on_customer_navigation"
        )

        self.assertEqual(sorted(all_labels - admin_navigation), [])
        self.assertEqual(sorted(all_labels - ali_navigation), [])

    def test_blocked_customer_guard_runs_before_user_handlers(self):
        self.assertEqual(
            _message_handler_group("bot/user_handlers.py", "reject_blocked_customer_messages"),
            -90,
        )
        source = ast.get_source_segment(
            (ROOT / "bot/user_handlers.py").read_text(encoding="utf-8"),
            _function("bot/user_handlers.py", "reject_blocked_customer_messages")
        )
        self.assertIn("is_user_blocked", source)

    def test_service_package_name_is_derived_from_volume(self):
        self.assertEqual(service_name_from_volume(20), "20GB")
        self.assertEqual(service_name_from_volume("500"), "500GB")
        with self.assertRaises(ValueError):
            service_name_from_volume(0)
        self.assertEqual(
            service_name_after_volume_change("20GB", 20, 30),
            "30GB"
        )
        self.assertEqual(
            service_name_after_volume_change("VIP Europe", 20, 30),
            "VIP Europe"
        )
        self.assertEqual(
            service_name_after_volume_change("", 20, 30),
            "30GB"
        )
        self.assertEqual(
            service_name_after_volume_change("Old label", None, 30),
            "Old label"
        )
        self.assertEqual(
            service_admin_button_label({"name": "20GB", "volume_gb": 20, "price": 140000}),
            "20GB | 140,000 تومان"
        )
        self.assertEqual(
            service_admin_button_label({"name": "VIP Europe", "volume_gb": 20, "price": 140000}),
            "VIP Europe | 20GB | 140,000 تومان"
        )

    def test_admin_service_add_flow_asks_only_for_volume(self):
        add_handler = _function("bot/admin_handlers.py", "admin_add_service")
        source = ast.get_source_segment(
            (ROOT / "bot/admin_handlers.py").read_text(encoding="utf-8"),
            add_handler
        )
        self.assertIn('"step": "service_volume"', source)
        self.assertNotIn("نام سرویس را وارد کنید", source)

        text_handler = _function("bot/admin_handlers.py", "admin_text")
        source = ast.get_source_segment(
            (ROOT / "bot/admin_handlers.py").read_text(encoding="utf-8"),
            text_handler
        )
        self.assertIn('step in ("service_name", "service_volume")', source)
        self.assertIn("service_name_from_volume(volume)", source)

    def test_admin_panel_entry_points_use_bottom_reply_keyboard_only(self):
        admin_text = _function("bot/admin_handlers.py", "admin_text")
        source = ast.get_source_segment(
            (ROOT / "bot/admin_handlers.py").read_text(encoding="utf-8"),
            admin_text
        )
        self.assertIn('if text == "⚙️ پنل مدیریت":', source)
        self.assertIn("reply_markup=admin_reply_menu()", source)
        self.assertNotIn("reply_markup=admin_panel_keyboard()", source)

        admin_start = _function("bot/admin_handlers.py", "admin_start")
        start_source = ast.get_source_segment(
            (ROOT / "bot/admin_handlers.py").read_text(encoding="utf-8"),
            admin_start
        )
        self.assertIn("reply_markup=admin_reply_menu()", start_source)
        self.assertNotIn("admin_panel_keyboard()", start_source)

    def test_admin_panel_exposes_auto_approval_and_admin_management(self):
        panel = _function("bot/admin_handlers.py", "admin_panel_keyboard")
        callbacks = {
            keyword.value.value
            for node in ast.walk(panel)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "InlineKeyboardButton"
            for keyword in node.keywords
            if keyword.arg == "callback_data"
            and isinstance(keyword.value, ast.Constant)
            and isinstance(keyword.value.value, str)
        }
        self.assertIn("admin_auto_approval", callbacks)
        self.assertIn("admin_admins", callbacks)
        self.assertIsNotNone(_function("bot/admin_handlers.py", "admin_auto_approval_set"))
        self.assertIsNotNone(_function("bot/admin_handlers.py", "admin_admins_page"))
        self.assertIsNotNone(_function("bot/admin_handlers.py", "admin_user_block_toggle"))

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

    def test_existing_callbacks_obey_feature_and_sales_gates(self):
        for handler in (
            "subscription_qr",
            "user_delete_subscription_prompt",
            "user_delete_subscription_confirm",
        ):
            with self.subTest(handler=handler):
                source = ast.get_source_segment(
                    (ROOT / "bot/user_handlers.py").read_text(encoding="utf-8"),
                    _function("bot/user_handlers.py", handler)
                )
                self.assertIn('"subscriptions_enabled"', source)

        renew_source = ast.get_source_segment(
            (ROOT / "bot/user_handlers.py").read_text(encoding="utf-8"),
            _function("bot/user_handlers.py", "renew_selected")
        )
        self.assertIn('"renew_open"', renew_source)

    def test_admin_feature_toggle_is_allowlisted_and_has_consistent_default(self):
        function = _function("bot/admin_handlers.py", "admin_toggle")
        allowlist = None
        for node in ast.walk(function):
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "allowed_keys"
                for target in node.targets
            ):
                allowlist = set(ast.literal_eval(node.value))
                break
        self.assertIsNotNone(allowlist)
        self.assertEqual(
            allowlist,
            {
                "buy_enabled", "renew_enabled", "subscriptions_enabled",
                "status_enabled", "referral_enabled", "coupon_enabled",
                "order_history_enabled", "account_enabled", "support_enabled",
                "tutorial_enabled", "free_test_enabled", "festival_enabled",
            },
        )

        keyboard_source = ast.get_source_segment(
            (ROOT / "bot/admin_handlers.py").read_text(encoding="utf-8"),
            _function("bot/admin_handlers.py", "buttons_keyboard")
        )
        self.assertIn('config.get(key, True)', keyboard_source)

    def test_existing_customer_workflows_recheck_the_correct_feature_switch(self):
        cases = (
            ({"step": "pick_sub"}, "subscriptions_enabled"),
            ({"step": "pick_tutorial"}, "tutorial_enabled"),
            ({"step": "coupon"}, "coupon_enabled"),
            ({"step": "coupon_saved"}, "coupon_enabled"),
            ({"step": "pick_renew_sub"}, "renew_enabled"),
            ({"step": "username", "order_type": "buy"}, "buy_enabled"),
            ({"step": "pick_service", "order_type": "renew"}, "renew_enabled"),
        )
        for state, expected in cases:
            with self.subTest(state=state):
                self.assertEqual(_workflow_feature_key(state), expected)

        self.assertIsNone(_workflow_feature_key({"step": "waiting_receipt"}))

    def test_existing_sales_workflows_recheck_open_or_closed_store_state(self):
        self.assertEqual(
            _workflow_sales_gate_key({"step": "pick_service", "order_type": "buy"}),
            "purchase_open",
        )
        self.assertEqual(
            _workflow_sales_gate_key({"step": "confirm", "order_type": "renew"}),
            "renew_open",
        )
        # Legacy renew-confirm records do not always persist order_type.
        self.assertEqual(
            _workflow_sales_gate_key({"step": "renew_confirm"}),
            "renew_open",
        )
        self.assertIsNone(
            _workflow_sales_gate_key({"step": "waiting_receipt", "order_type": "buy"})
        )

    def test_switching_between_admin_panels_clears_the_other_persistent_state(self):
        admin_home = _function("bot/admin_handlers.py", "admin_home")
        panel_home = _function("bot/panel_admin.py", "panel_admin_home")

        self.assertTrue(
            any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "pop"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "_panel_admin_states"
                for node in ast.walk(admin_home)
            )
        )
        self.assertTrue(
            any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "pop"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "_admin_states"
                for node in ast.walk(panel_home)
            )
        )

    def test_start_and_admin_commands_reset_stale_input_states(self):
        for path, name in (
            ("bot/admin_handlers.py", "cancel_admin_input_on_customer_navigation"),
            ("bot/panel_admin.py", "cancel_panel_admin_input_on_customer_navigation"),
        ):
            with self.subTest(handler=name, path=path):
                source = ast.get_source_segment(
                    (ROOT / path).read_text(encoding="utf-8"),
                    _function(path, name)
                )
                self.assertIn('text in {"/start", "/admin"}', source)


if __name__ == "__main__":
    unittest.main()
