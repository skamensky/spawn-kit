import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlencode, urlsplit


class AccessibilityError(Exception):
    domain = "atspi_error"
    code = 1
    message = "The object does not exist: sensitive-test-value"


def load_login():
    gi = SimpleNamespace(require_version=lambda *_: None)
    repo = SimpleNamespace(Atspi=SimpleNamespace(), GLib=SimpleNamespace(Error=AccessibilityError))
    path = Path(__file__).resolve().parents[1] / "nix/modules/home/claude-login.py"
    with patch.dict(sys.modules, {"gi": gi, "gi.repository": repo}):
        return runpy.run_path(str(path))["main"].__globals__


class ClaudeLoginRetryTests(unittest.TestCase):
    def setUp(self):
        self.login = load_login()
        self.email = "user@example.com"
        self.clock = Mock()
        self.clock.monotonic.return_value = 100
        self.login["time"] = self.clock

    def test_discards_stale_document_and_uses_current_tab(self):
        stale = Mock()
        stale.get_name.side_effect = AccessibilityError()
        form = Mock()
        form.get_name.return_value = (
            f"Claude Code would like to connect Signed in as {self.email}"
        )
        code_page = Mock()
        query = urlencode({
            "client_id": self.login["CLIENT"],
            "scope": " ".join(self.login["SCOPES"]),
            "code": "true",
            "redirect_uri": "https://platform.claude.com/oauth/code/callback",
            "state": "test-request-state",
        })
        form_url = urlsplit("https://claude.ai/oauth/authorize?" + query)
        code_url = urlsplit("https://platform.claude.com/oauth/code/callback")
        scan = Mock(side_effect=[[(stale, form_url)], [(form, form_url)], [(code_page, code_url)]])
        exchange = Mock()
        button = Mock(return_value=True)
        self.login.update(
            owned_window=Mock(return_value=((42, "key"), "window", [])),
            documents=scan,
            walk=lambda node: [node],
            authorize=button,
            displayed_code=Mock(return_value="test-code"),
            exchange_code=exchange,
        )
        cli = Mock()
        opener = Mock()
        cli.poll.return_value = opener.poll.return_value = None
        with patch("builtins.print") as output:
            self.login["take_authorization_code"](cli, opener, set(), "marker", self.email, Mock())
        self.assertEqual(scan.call_count, 3)
        button.assert_called_once_with("window", [form])
        exchange.assert_called_once_with(cli, "test-code")
        self.assertIn("accessibility object disappeared", str(output.call_args_list))
        self.assertNotIn("sensitive-test-value", str(output.call_args_list))

    def test_refuses_a_page_signed_in_to_another_account(self):
        form = Mock()
        form.get_name.return_value = "Claude Code would like to connect Signed in as other@example.com"
        query = urlencode({
            "client_id": self.login["CLIENT"],
            "scope": " ".join(self.login["SCOPES"]),
            "code": "true",
            "redirect_uri": "https://platform.claude.com/oauth/code/callback",
            "state": "test-request-state",
        })
        button = Mock()
        self.login.update(
            owned_window=Mock(return_value=((42, "key"), "window", [])),
            documents=Mock(return_value=[(form, urlsplit("https://claude.ai/oauth/authorize?" + query))]),
            walk=lambda node: [node],
            authorize=button,
        )
        cli = Mock()
        opener = Mock()
        cli.poll.return_value = opener.poll.return_value = None
        with patch("builtins.print"), self.assertRaisesRegex(self.login["LoginError"], "different Claude account"):
            self.login["take_authorization_code"](cli, opener, set(), "marker", self.email, Mock())
        button.assert_not_called()

    def test_retries_transient_whole_attempt_with_backoff(self):
        failed = self.login["RetryableLoginError"]("temporary")
        attempt = Mock(side_effect=[failed, failed, None])
        self.login.update(login_once=attempt, wait_for_desktop=Mock())
        with patch("builtins.print"):
            self.login["login_with_retries"](self.email, True)
        self.assertEqual(attempt.call_count, 3)
        self.assertEqual([call.args[0] for call in self.clock.sleep.call_args_list], [15, 45])

    def test_stops_after_three_transient_failures(self):
        attempt = Mock(side_effect=self.login["RetryableLoginError"]("temporary"))
        self.login.update(login_once=attempt, wait_for_desktop=Mock())
        with patch("builtins.print"), self.assertRaisesRegex(self.login["LoginError"], "All 3"):
            self.login["login_with_retries"](self.email, True)
        self.assertEqual(attempt.call_count, 3)

    def test_never_retries_account_or_permissions_rejection(self):
        attempt = Mock(side_effect=self.login["LoginError"]("different account"))
        self.login.update(login_once=attempt, wait_for_desktop=Mock())
        with patch("builtins.print"), self.assertRaisesRegex(self.login["LoginError"], "different account"):
            self.login["login_with_retries"](self.email, True)
        attempt.assert_called_once_with(self.email)
        self.clock.sleep.assert_not_called()


class ClaudeLoginDisplayTests(unittest.TestCase):
    def setUp(self):
        self.login = load_login()
        self.command = Mock()
        self.login["subprocess"] = self.command

    def test_uses_an_already_awake_display(self):
        self.login["display_power"] = Mock(return_value="on")
        with patch("builtins.print"):
            self.login["wake_display"]()
        self.command.run.assert_not_called()

    def test_wakes_and_confirms_a_powered_off_display(self):
        power = Mock(side_effect=["off", "on"])
        self.login["display_power"] = power
        self.command.run.return_value.returncode = 0
        with patch("builtins.print"):
            self.login["wake_display"]()
        self.command.run.assert_called_once_with(
            ["kscreen-doctor", "--dpms", "on"], capture_output=True, timeout=5,
        )
        self.assertEqual(power.call_count, 2)


class ClaudeGoogleSignInTests(unittest.TestCase):
    def setUp(self):
        self.login = load_login()

    def test_google_popup_must_be_for_claude_with_identity_scopes_only(self):
        query = {
            "client_id": "test-client.apps.googleusercontent.com",
            "redirect_uri": "https://claude.ai/login/popup-google-auth",
            "scope": "openid profile email",
        }

        def matches():
            return self.login["google_popup_request"](urlsplit(
                "https://accounts.google.com/v3/signin/accountchooser?" + urlencode(query)
            ))

        self.assertTrue(matches())
        query["scope"] += " https://www.googleapis.com/auth/drive"
        self.assertFalse(matches())
        query["scope"] = "openid profile email"
        query["redirect_uri"] = "https://other.example/login"
        self.assertFalse(matches())

    def test_chrome_google_chooser_selects_only_the_configured_account(self):
        self.login["Atspi"].Role = SimpleNamespace(DIALOG="dialog", PUSH_BUTTON="button")
        self.login["Atspi"].StateType = SimpleNamespace(SHOWING="showing")
        dialog = Mock()
        dialog.get_role.return_value = "dialog"
        dialog.get_name.return_value = "Continue to claude.ai with google.com"
        dialog.get_state_set.return_value.contains.return_value = True
        personal = Mock()
        personal.get_role.return_value = "button"
        personal.get_name.return_value = "Personal Account\npersonal@example.com"
        work = Mock()
        work.get_role.return_value = "button"
        work.get_name.return_value = "Work Account\nwork@example.com"
        action = Mock(return_value=True)
        self.login.update(
            walk=lambda node, **_: [dialog] if node == "window" else [dialog, work, personal],
            action=action,
        )
        flow = self.login["GoogleSignIn"]("personal@example.com")
        with patch("builtins.print"):
            self.assertTrue(flow.browser_account_chooser("window"))
            self.assertTrue(flow.browser_account_chooser("window"))
        action.assert_called_once_with([dialog, work, personal], "Personal Account\npersonal@example.com")


if __name__ == "__main__":
    unittest.main()
