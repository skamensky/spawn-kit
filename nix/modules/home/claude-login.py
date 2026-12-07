import argparse
import fcntl
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib  # noqa: E402

CLIENT = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
SCOPES = frozenset("""
org:create_api_key user:profile user:inference user:sessions:claude_code
user:mcp_servers user:file_upload user:plugins user:privacy_consents:write
org:desktop_config
""".split())


class LoginError(Exception):
    pass


@contextmanager
def process(command, **kwargs):
    child = subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, **kwargs
    )
    try:
        yield child
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def read_login_url(request, cli):
    deadline = time.monotonic() + 20
    while not request.exists():
        if cli.poll() is not None or time.monotonic() >= deadline:
            raise LoginError("Claude Code did not open its authorization URL.")
        time.sleep(.2)
    url = request.read_text().strip()
    request.unlink()
    origin = urlsplit(url)
    query = parse_qs(origin.query)
    callback = urlsplit(query.get("redirect_uri", [""])[0])
    if (
        origin.scheme != "https" or origin.netloc != "claude.ai"
        or origin.path != "/oauth/authorize"
        or query.get("client_id") != [CLIENT]
        or frozenset(query.get("scope", [""])[0].split()) != SCOPES
        or len(query.get("state", [])) != 1
        or callback.scheme != "http" or callback.hostname != "localhost"
        or callback.path != "/callback" or callback.port is None
    ):
        raise LoginError("Claude Code requested an unfamiliar authorization flow or permissions.")
    return url


def login_status():
    result = subprocess.run(
        ["claude", "auth", "status"], capture_output=True, text=True, timeout=15
    )
    return json.loads(result.stdout)


def walk(node):
    yield node
    for index in range(node.get_child_count()):
        child = node.get_child_at_index(index)
        if child is not None:
            yield from walk(child)


def windows():
    desktop = Atspi.get_desktop(0)
    for index in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(index)
        if app is None or app.get_name() != "Google Chrome":
            continue
        for child_index in range(app.get_child_count()):
            window = app.get_child_at_index(child_index)
            if window is not None and window.get_role() == Atspi.Role.FRAME:
                yield (app.get_process_id(), window.path), window


def documents(window):
    for node in walk(window):
        if node.get_role() == Atspi.Role.DOCUMENT_WEB:
            uri = node.get_document_attribute_value("URI")
            if uri:
                yield node, urlsplit(uri)


def close(window):
    # The native window control is shallower than the tab close buttons.
    level = [window]
    for _ in range(4):
        if action(level, "Close"):
            return True
        level = [
            child for node in level for index in range(node.get_child_count())
            if (child := node.get_child_at_index(index)) is not None
        ]
    return False


def tabs(window):
    return [node for node in walk(window) if node.get_role() == Atspi.Role.PAGE_TAB]


def owned_window(existing, marker):
    for key, window in windows():
        if key in existing:
            continue
        window_tabs = tabs(window)
        if any(tab.get_name().startswith(marker) for tab in window_tabs):
            return key, window, window_tabs
    return None


def cleanup_window(existing, marker):
    # Close the window we created even if Claude redirects to a login or error page.
    target = owned_window(existing, marker)
    if target is None:
        return
    key, window, window_tabs = target
    if len(window_tabs) > 2:
        print("The Claude sign-in window has additional tabs and was left open.", file=sys.stderr)
        return
    for _ in range(3):
        if close(window):
            time.sleep(.3)
            if key not in {window_key for window_key, _ in windows()}:
                return
        time.sleep(.3)
    print("Chrome did not close the Claude sign-in window.", file=sys.stderr)


def action(nodes, name):
    matches = [
        node for node in nodes
        if node.get_role_name() in {"button", "link", "push button"}
        and node.get_name() == name
    ]
    if len(matches) != 1:
        return False
    (node,) = matches
    for index in range(node.get_n_actions()):
        if node.get_action_name(index) in {"doDefault", "click", "press", "activate"}:
            return node.do_action(index)
    return False


def desktop_ready():
    display = subprocess.run(
        ["loginctl", "show-user", str(os.getuid()), "-p", "Display", "--value"],
        capture_output=True, text=True, timeout=5,
    )
    session = display.stdout.strip()
    if display.returncode != 0 or not session:
        return False
    result = subprocess.run(
        ["loginctl", "show-session", session, "-p", "Active", "-p", "LockedHint"],
        capture_output=True, text=True, timeout=5,
    )
    properties = set(result.stdout.splitlines())
    return result.returncode == 0 and {"Active=yes", "LockedHint=no"} <= properties


def authorize(window, nodes):
    buttons = [
        node for node in nodes
        if node.get_role() == Atspi.Role.PUSH_BUTTON and node.get_name() == "Authorize"
    ]
    if len(buttons) != 1:
        return False
    (button,) = buttons
    if not button.grab_focus():
        return False
    # Chrome reports success for the accessibility action without submitting this
    # particular form. Send Enter only to the verified, focused Chrome button.
    if not (
        desktop_ready()
        and window.get_state_set().contains(Atspi.StateType.ACTIVE)
        and button.get_state_set().contains(Atspi.StateType.FOCUSED)
    ):
        return False
    result = subprocess.run(
        ["ydotool", "key", "--key-delay=100", "28:1", "28:0"], capture_output=True, timeout=5,
        env=dict(os.environ, YDOTOOL_SOCKET=str(Path(os.environ["XDG_RUNTIME_DIR"]) / "ydotool.socket")),
    )
    if result.returncode != 0:
        raise LoginError("The Plasma session could not deliver the Chrome authorization keystroke.")
    return True


def automate(cli, email, url):
    state = parse_qs(urlsplit(url).query)["state"]
    expected_account = re.compile(rf"Logged in as {re.escape(email)}(?=\s|$)")
    before = list(windows())
    if before and not any(tabs(window) for _, window in before):
        raise LoginError("Chrome needs to be restarted to enable browser accessibility.")
    existing = {key for key, _ in before}
    marker = f"spawn-kit Claude login {secrets.token_hex(8)}"
    marker_url = "data:text/html," + quote(f"<title>{marker}</title>")
    with process([
        "google-chrome", "--profile-directory=Default", "--new-window", url, marker_url
    ]) as opener:
        try:
            wait_for_authorization(cli, opener, existing, marker, state, expected_account)
        finally:
            cleanup_window(existing, marker)


def wait_for_authorization(cli, opener, existing, marker, state, expected_account):
    deadline = time.monotonic() + 55
    attempts = 0
    last_attempt = 0.0
    while time.monotonic() < deadline:
        if cli.poll() is not None:
            if cli.returncode == 0 and attempts:
                return
            raise LoginError("Claude Code exited before confirming authorization.")
        if opener.poll() not in (None, 0):
            raise LoginError("Chrome could not open the authorization window.")

        target = owned_window(existing, marker)
        if target and attempts < 3 and time.monotonic() - last_attempt >= 5:
            _, window, _ = target
            for doc, page in documents(window):
                if page.scheme != "https" or page.netloc != "claude.ai":
                    continue
                if page.path == "/login" or "Just a moment" in doc.get_name():
                    raise LoginError("The personal Chrome profile needs to sign back in to Claude.")
                if page.path != "/oauth/authorize" or parse_qs(page.query).get("state") != state:
                    continue
                nodes = list(walk(doc))
                names = " ".join(" ".join(node.get_name().split()) for node in nodes)
                if "Logged in as" in names and not expected_account.search(names):
                    raise LoginError("The browser shows a different Claude account.")
                if (
                    "Claude Code would like to connect" in names
                    and expected_account.search(names)
                    and authorize(window, nodes)
                ):
                    attempts += 1
                    last_attempt = time.monotonic()
                    break
        time.sleep(.5)

    if attempts:
        raise LoginError("Claude Code did not confirm the browser callback.")
    raise LoginError("Chrome did not expose the expected personal authorization page.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", required=True)
    parser.add_argument("--wait-for-desktop", action="store_true")
    args = parser.parse_args()
    if not desktop_ready():
        if not args.wait_for_desktop:
            raise LoginError("Claude Code sign-in needs an active, unlocked laptop session.")
        print("Waiting for an active, unlocked laptop session.", flush=True)
        while not desktop_ready():
            time.sleep(30)
    os.umask(0o077)
    state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    state = state / "spawnkit/claude-login"
    state.mkdir(parents=True, exist_ok=True)
    with (state / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LoginError("Claude Code sign-in is already running.") from None
        before = login_status()
        if before.get("loggedIn") and before.get("email") != args.email:
            raise LoginError("Claude Code is currently using a different account.")

        with tempfile.TemporaryDirectory(prefix="claude-login-", dir=os.environ["XDG_RUNTIME_DIR"]) as directory:
            request = Path(directory) / "authorization-url"
            env = dict(os.environ, BROWSER=os.environ["SPAWNKIT_CLAUDE_BROWSER_HOOK"], SPAWNKIT_CLAUDE_BROWSER_REQUEST=str(request))
            with process(["claude", "auth", "login", "--claudeai"], env=env) as cli:
                url = read_login_url(request, cli)
                automate(cli, args.email, url)

        status = login_status()
        if not status.get("loggedIn") or status.get("authMethod") != "claude.ai" or status.get("email") != args.email:
            raise LoginError("Claude Code did not report the expected subscription account.")
        print(f"Claude Code sign-in verified for {args.email}.")


if __name__ == "__main__":
    try:
        main()
    except LoginError as error:
        sys.exit(str(error))
    except (GLib.Error, OSError, KeyError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(f"Claude Code sign-in could not finish ({type(error).__name__}).")
