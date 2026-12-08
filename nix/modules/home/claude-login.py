import argparse
import fcntl
import json
import os
import re
import secrets
import select
import subprocess
import sys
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
    defaults = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    child = subprocess.Popen(command, **(defaults | kwargs))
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


def read_login_url(cli):
    deadline = time.monotonic() + 20
    output = b""
    while time.monotonic() < deadline:
        ready, _, _ = select.select([cli.stdout], [], [], max(0, deadline - time.monotonic()))
        if not ready:
            break
        chunk = os.read(cli.stdout.fileno(), 4096)
        if not chunk:
            break
        output += chunk
        link = re.search(rb"(?m)^\s*(https://claude\.ai/oauth/authorize\?\S+)\s*\r?\n", output)
        if link:
            return link[1].decode("ascii")
        if len(output) > 32768:
            break
    raise LoginError("Claude Code did not print its authorization-code link.")


def manual_state(page):
    query = parse_qs(page.query)
    redirect = query.get("redirect_uri")
    if (
        query.get("client_id") != [CLIENT]
        or frozenset(query.get("scope", [""])[0].split()) != SCOPES
        or query.get("code") != ["true"]
        or redirect != ["https://platform.claude.com/oauth/code/callback"]
        or len(query.get("state", [])) != 1
    ):
        raise LoginError("Claude Code requested an unfamiliar authorization flow or permissions.")
    return query["state"][0]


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


def send_keys(window, keys):
    if not (desktop_ready() and window.get_state_set().contains(Atspi.StateType.ACTIVE)):
        return False
    result = subprocess.run(
        ["ydotool", "key", "--key-delay=100", *keys], capture_output=True, timeout=5,
        env=dict(os.environ, YDOTOOL_SOCKET=str(Path(os.environ["XDG_RUNTIME_DIR"]) / "ydotool.socket")),
    )
    if result.returncode != 0:
        raise LoginError("The Plasma session could not deliver the Chrome keystroke.")
    return True


def authorize(window, nodes):
    buttons = [
        node for node in nodes
        if node.get_role() == Atspi.Role.PUSH_BUTTON and node.get_name() == "Authorize"
    ]
    if len(buttons) != 1:
        return False
    (button,) = buttons
    return (
        button.grab_focus()
        and button.get_state_set().contains(Atspi.StateType.FOCUSED)
        and send_keys(window, ["28:1", "28:0"])
    )


def displayed_code(doc, state):
    pattern = re.compile(rf"[A-Za-z0-9_~.+/=%-]{{16,}}#{re.escape(state)}")
    codes = set()
    for node in walk(doc):
        text = node.get_text_iface()
        for value in (node.get_name(), Atspi.Text.get_text(text, 0, -1) if text else ""):
            value = value.strip()
            if pattern.fullmatch(value):
                codes.add(value)
    if len(codes) == 1:
        return codes.pop()
    return None


def exchange_code(cli, code):
    # Keep the single-use code in memory and send it to Claude's own prompt.
    cli.stdin.write((code + "\n").encode("ascii"))
    cli.stdin.flush()
    if cli.wait(timeout=25) != 0:
        raise LoginError("Claude Code rejected the browser's authorization code.")


def automate(cli, email, url):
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
            take_authorization_code(cli, opener, existing, marker, email)
        finally:
            cleanup_window(existing, marker)


def take_authorization_code(cli, opener, existing, marker, email):
    expected_account = re.compile(rf"Logged in as {re.escape(email)}(?=\s|$)")
    started = time.monotonic()
    deadline = started + 90
    attempts = 0
    last_attempt = 0.0
    reloaded = False
    state = None
    reached_code_page = False
    while time.monotonic() < deadline:
        if cli.poll() is not None:
            raise LoginError("Claude Code exited before receiving its authorization code.")
        if opener.poll() not in (None, 0):
            raise LoginError("Chrome could not open the authorization window.")

        target = owned_window(existing, marker)
        if not target:
            time.sleep(.5)
            continue
        _, window, _ = target
        for doc, page in documents(window):
            if page.scheme != "https":
                continue
            if page.netloc == "platform.claude.com" and page.path == "/oauth/code/callback" and state:
                reached_code_page = True
                code = displayed_code(doc, state)
                if code:
                    exchange_code(cli, code)
                    print("Claude Code accepted the browser authorization code.", flush=True)
                    return
            if page.netloc != "claude.ai":
                continue
            if page.path == "/login" or "Just a moment" in doc.get_name():
                raise LoginError("The personal Chrome profile needs to sign in to Claude or verify the browser.")
            if page.path != "/oauth/authorize" or not parse_qs(page.query):
                continue

            current_state = manual_state(page)
            if state is not None and current_state != state:
                raise LoginError("Chrome changed to a different Claude sign-in request.")
            nodes = list(walk(doc))
            names = " ".join(" ".join(node.get_name().split()) for node in nodes)
            if "Logged in as" in names and not expected_account.search(names):
                raise LoginError("The browser shows a different Claude account.")
            if "Claude Code would like to connect" in names and expected_account.search(names):
                if attempts < 4 and time.monotonic() - last_attempt >= 5 and authorize(window, nodes):
                    state = current_state
                    attempts += 1
                    last_attempt = time.monotonic()
            elif not reloaded and time.monotonic() - started >= 8:
                # An authorized page may load without its form when Chrome uses stale assets.
                reloaded = send_keys(window, ["29:1", "42:1", "19:1", "19:0", "42:0", "29:0"])
                if reloaded:
                    print("Reloaded the incomplete Claude authorization page.", flush=True)
        time.sleep(.5)

    if reached_code_page:
        raise LoginError("The browser did not show a code matching the Claude Code sign-in request.")
    if attempts:
        raise LoginError("Chrome did not reach Claude's authorization-code page.")
    raise LoginError("Chrome did not expose the expected personal authorization form.")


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

        with process(
            ["claude", "auth", "login", "--claudeai"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=dict(os.environ, BROWSER="/usr/bin/true"),
        ) as cli:
            automate(cli, args.email, read_login_url(cli))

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
