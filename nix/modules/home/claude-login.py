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


class RetryableLoginError(LoginError):
    pass


class BrowserAccessError(RetryableLoginError):
    pass


@contextmanager
def browser_step(step):
    try:
        yield
    except GLib.Error as error:
        # D-Bus error messages can include application data. Report fixed labels and metadata.
        reason = "accessibility request failed"
        if any(text in error.message.lower() for text in ("does not exist", "unknownobject", "defunct")):
            reason = "accessibility object disappeared"
        raise BrowserAccessError(f"{step}: {reason} ({error.domain}, {error.code}).") from None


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
    raise RetryableLoginError("Claude Code did not print its authorization-code link.")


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
    try:
        result = subprocess.run(
            ["claude", "auth", "status"], capture_output=True, text=True, timeout=15
        )
        return json.loads(result.stdout)
    except (subprocess.TimeoutExpired, json.JSONDecodeError):
        raise RetryableLoginError("Claude Code did not return its sign-in status.") from None


def walk(node, *, descend_into_web=True):
    yield node
    if not descend_into_web and node.get_role() == Atspi.Role.DOCUMENT_WEB:
        return
    for index in range(node.get_child_count()):
        child = node.get_child_at_index(index)
        if child is not None:
            yield from walk(child, descend_into_web=descend_into_web)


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
    for node in walk(window, descend_into_web=False):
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
    return [
        node for node in walk(window, descend_into_web=False)
        if node.get_role() == Atspi.Role.PAGE_TAB
    ]


def owned_window(existing, marker):
    for key, window in windows():
        if key in existing:
            continue
        window_tabs = tabs(window)
        if any(tab.get_name().startswith(marker) for tab in window_tabs):
            return key, window, window_tabs
    return None


def cleanup_window(existing, marker):
    # Reacquire the window after a close request. Chrome can destroy its accessible
    # object before removing the corresponding frame from the application list.
    deadline = time.monotonic() + 3
    last_error = None
    saw_window = False
    misses = 0
    while True:
        try:
            with browser_step("close the temporary Chrome window"):
                target = owned_window(existing, marker)
                if target:
                    saw_window = True
                    _, window, window_tabs = target
                    if len(window_tabs) > 2:
                        raise LoginError("The temporary Chrome window has additional tabs and was left open.")
                    close(window)
                else:
                    misses += 1
                    if saw_window or misses >= 3:
                        return
        except BrowserAccessError as error:
            last_error = error
        if time.monotonic() >= deadline:
            detail = f" {last_error}" if last_error else ""
            raise LoginError(f"Chrome did not close the temporary sign-in window.{detail}")
        time.sleep(.3)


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


def display_power():
    result = subprocess.run(
        ["kscreen-doctor", "--dpms", "show"], capture_output=True, text=True,
        timeout=5, env=dict(os.environ, LC_ALL="C"),
    )
    modes = re.findall(r"(?m)^dpms mode for screen .+: (on|off)$", result.stdout)
    if result.returncode != 0 or not modes:
        return "unknown"
    return "on" if "on" in modes else "off"


def wake_display():
    power = display_power()
    print(f"Display power before opening Chrome: {power}.", flush=True)
    if power != "off":
        return
    # Wayland Chrome can wait for compositor frames indefinitely on a powered-off output.
    result = subprocess.run(["kscreen-doctor", "--dpms", "on"], capture_output=True, timeout=5)
    if result.returncode != 0:
        raise RetryableLoginError("Plasma did not accept the display wake request.")
    for _ in range(10):
        if display_power() == "on":
            print("Woke the display before opening Chrome.", flush=True)
            return
        time.sleep(.25)
    raise RetryableLoginError("The display did not wake for Chrome sign-in.")


def send_keys(window, keys):
    if not (desktop_ready() and window.get_state_set().contains(Atspi.StateType.ACTIVE)):
        return False
    try:
        result = subprocess.run(
            ["ydotool", "key", "--key-delay=100", *keys], capture_output=True, timeout=5,
            env=dict(os.environ, YDOTOOL_SOCKET=str(Path(os.environ["XDG_RUNTIME_DIR"]) / "ydotool.socket")),
        )
    except subprocess.TimeoutExpired:
        raise RetryableLoginError("The Plasma keyboard request timed out.") from None
    if result.returncode != 0:
        raise RetryableLoginError("The Plasma session could not deliver the Chrome keystroke.")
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
    # Each full attempt starts a new CLI process and gets a fresh single-use code.
    try:
        cli.stdin.write((code + "\n").encode("ascii"))
        cli.stdin.flush()
        exit_status = cli.wait(timeout=25)
    except (BrokenPipeError, subprocess.TimeoutExpired):
        raise RetryableLoginError("Claude Code did not confirm the authorization-code exchange.") from None
    if exit_status != 0:
        raise RetryableLoginError("Claude Code rejected the browser's authorization code.")


def automate(cli, email, url):
    with browser_step("list existing Chrome windows"):
        before = list(windows())
        if before and not any(tabs(window) for _, window in before):
            raise LoginError("Chrome needs to be restarted to enable browser accessibility.")
    existing = {key for key, _ in before}
    marker = f"spawn-kit Claude login {secrets.token_hex(8)}"
    marker_url = "data:text/html," + quote(f"<title>{marker}</title>")
    with process([
        "google-chrome", "--profile-directory=Default", "--new-window", url, marker_url
    ]) as opener:
        failure = None
        try:
            take_authorization_code(cli, opener, existing, marker, email)
        except LoginError as error:
            failure = error
            raise
        finally:
            try:
                cleanup_window(existing, marker)
            except LoginError as error:
                if failure:
                    raise LoginError(f"{failure} {error}") from None
                raise


def take_authorization_code(cli, opener, existing, marker, email):
    expected_account = re.compile(rf"Logged in as {re.escape(email)}(?=\s|$)")
    started = time.monotonic()
    deadline = started + 90
    attempts = 0
    last_attempt = 0.0
    reloads = 0
    last_reload = started
    state = None
    reached_code_page = False
    saw_window = False
    saw_authorization_page = False
    consecutive_errors = 0
    while time.monotonic() < deadline:
        if cli.poll() is not None:
            raise RetryableLoginError("Claude Code exited before receiving its authorization code.")
        if opener.poll() not in (None, 0):
            raise RetryableLoginError("Chrome could not open the authorization window.")

        try:
            with browser_step("find the temporary Chrome window"):
                target = owned_window(existing, marker)
                if target and not saw_window:
                    saw_window = True
                    print("Found the temporary Chrome window.", flush=True)
            with browser_step("read the active Chrome documents"):
                pages = list(documents(target[1])) if target else []
            for doc, page in pages:
                if page.scheme != "https":
                    continue
                if page.netloc == "platform.claude.com" and page.path == "/oauth/code/callback" and state:
                    reached_code_page = True
                    with browser_step("read the authorization code"):
                        code = displayed_code(doc, state)
                    if code:
                        exchange_code(cli, code)
                        print("Claude Code accepted the browser authorization code.", flush=True)
                        return
                if page.netloc != "claude.ai":
                    continue
                with browser_step("check the Claude authorization page"):
                    needs_sign_in = page.path == "/login" or "Just a moment" in doc.get_name()
                if needs_sign_in:
                    raise LoginError("The personal Chrome profile needs to sign in to Claude or verify the browser.")
                if page.path != "/oauth/authorize" or not parse_qs(page.query):
                    continue

                current_state = manual_state(page)
                if not saw_authorization_page:
                    saw_authorization_page = True
                    print("Chrome loaded the authorization page.", flush=True)
                if state is not None and current_state != state:
                    raise LoginError("Chrome changed to a different Claude sign-in request.")
                with browser_step("read the account and authorization controls"):
                    nodes = list(walk(doc))
                    names = " ".join(" ".join(node.get_name().split()) for node in nodes)
                if "Logged in as" in names and not expected_account.search(names):
                    raise LoginError("The browser shows a different Claude account.")
                if "Claude Code would like to connect" in names and expected_account.search(names):
                    if attempts < 4 and time.monotonic() - last_attempt >= 5:
                        with browser_step("focus and activate Authorize"):
                            if authorize(target[1], nodes):
                                state = current_state
                                attempts += 1
                                last_attempt = time.monotonic()
                elif reloads < 2 and time.monotonic() - last_reload >= 8:
                    # Chrome can load the site shell before the signed-in form appears.
                    with browser_step("reload the incomplete authorization page"):
                        if send_keys(target[1], ["29:1", "42:1", "19:1", "19:0", "42:0", "29:0"]):
                            reloads += 1
                            last_reload = time.monotonic()
                            print(f"Reloaded the incomplete Claude authorization page ({reloads}/2).", flush=True)
        except BrowserAccessError as error:
            consecutive_errors += 1
            if consecutive_errors >= 6:
                raise RetryableLoginError(f"Chrome accessibility failed six times. {error}") from None
            print(f"{error} Finding the current browser controls again ({consecutive_errors}/6).", flush=True)
        else:
            consecutive_errors = 0
        time.sleep(.5)

    if reached_code_page:
        raise RetryableLoginError("The browser did not show a code matching the Claude Code sign-in request.")
    if attempts:
        raise RetryableLoginError("Chrome did not reach Claude's authorization-code page.")
    if not saw_window:
        raise RetryableLoginError("Chrome did not expose the temporary sign-in window.")
    if not saw_authorization_page:
        raise RetryableLoginError("The Chrome window never exposed the authorization page.")
    raise RetryableLoginError("The Chrome authorization page never exposed the expected account and controls.")


def wait_for_desktop(allow_wait):
    if desktop_ready():
        return
    if not allow_wait:
        raise LoginError("Claude Code sign-in needs an active, unlocked laptop session.")
    print("Waiting for an active, unlocked laptop session.", flush=True)
    while not desktop_ready():
        time.sleep(30)


def login_once(email):
    before = login_status()
    if before.get("loggedIn") and before.get("email") != email:
        raise LoginError("Claude Code is currently using a different account.")

    try:
        wake_display()
    except subprocess.TimeoutExpired:
        raise RetryableLoginError("Plasma did not respond to the display power request.") from None

    with process(
        ["claude", "auth", "login", "--claudeai"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env=dict(os.environ, BROWSER="/usr/bin/true"),
    ) as cli:
        automate(cli, email, read_login_url(cli))

    status = login_status()
    if not status.get("loggedIn") or status.get("authMethod") != "claude.ai" or status.get("email") != email:
        raise LoginError("Claude Code did not report the expected subscription account.")
    print(f"Claude Code sign-in verified for {email}.", flush=True)


def login_with_retries(email, allow_wait):
    delays = (0, 15, 45)
    for attempt, delay in enumerate(delays, start=1):
        if delay:
            time.sleep(delay)
        wait_for_desktop(allow_wait)
        print(f"Starting Claude Code sign-in attempt {attempt}/{len(delays)}.", flush=True)
        try:
            login_once(email)
            return
        except RetryableLoginError as error:
            if attempt == len(delays):
                raise LoginError(f"All {attempt} Claude Code sign-in attempts failed. {error}") from None
            print(f"Attempt {attempt} failed. {error} Starting a fresh sign-in in {delays[attempt]} seconds.", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", required=True)
    parser.add_argument("--wait-for-desktop", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    state = state / "spawnkit/claude-login"
    state.mkdir(parents=True, exist_ok=True)
    with (state / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LoginError("Claude Code sign-in is already running.") from None
        login_with_retries(args.email, args.wait_for_desktop)


if __name__ == "__main__":
    try:
        main()
    except LoginError as error:
        sys.exit(str(error))
    except (GLib.Error, OSError, KeyError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(f"Claude Code sign-in could not finish ({type(error).__name__}).")
