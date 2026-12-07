import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

CLIENT = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
SCOPES = frozenset("""
org:create_api_key user:profile user:inference user:sessions:claude_code
user:mcp_servers user:file_upload user:plugins user:privacy_consents:write
org:desktop_config
""".split())
DOC = "org.a11y.atspi.Document"
SETTINGS = "org.a11y.Status"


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


def documents(atspi, pid):
    desktop = atspi.get_desktop(0)
    for index in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(index)
        if app is None or app.get_process_id() != pid:
            continue
        for node in walk(app):
            if node.get_role() == atspi.Role.DOCUMENT_WEB:
                uri = node.get_document_attribute_value("URI")
                if uri:
                    yield node, urlsplit(uri)


def action(nodes, name, pattern=None):
    matches = [
        node for node in nodes
        if node.get_role_name() in {"button", "link", "push button"}
        and (
            node.get_name() == name if pattern is None
            else pattern.fullmatch(node.get_name()) is not None
        )
    ]
    if len(matches) != 1:
        return False
    (node,) = matches
    for index in range(node.get_n_actions()):
        if node.get_action_name(index) in {"click", "press", "activate", "jump"}:
            return node.do_action(index)
    return False


@contextmanager
def accessibility():
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi, Gio, GLib

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def access(method, args):
        return bus.call_sync(
            "org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties",
            method, args, None, Gio.DBusCallFlags.NONE, 3000, None
        )

    def assign(name, enabled):
        access("Set", GLib.Variant("(ssv)", (SETTINGS, name, GLib.Variant("b", enabled))))

    changed = []
    try:
        for name in ("IsEnabled", "ScreenReaderEnabled"):
            if not access("Get", GLib.Variant("(ss)", (SETTINGS, name))).unpack()[0]:
                assign(name, True)
                changed.append(name)
        yield Atspi
    finally:
        for name in reversed(changed):
            assign(name, False)


def automate(atspi, browser, cli, email, url):
    state = parse_qs(urlsplit(url).query)["state"]
    deadline = time.monotonic() + 60
    approved = False
    last_action = None
    saw_browser = False
    account_row = re.compile(rf"(?:Shmuel Kamensky\s+)?{re.escape(email)}")
    while time.monotonic() < deadline:
        if cli.poll() is not None:
            if cli.returncode == 0 and approved:
                return
            raise LoginError("Claude Code exited before confirming authorization.")
        if browser.poll() is not None:
            raise LoginError("Chrome closed before sign-in finished.")

        for doc, page in documents(atspi, browser.pid):
            saw_browser = True
            page_id = (page.hostname, page.path, doc.get_name())
            if page.scheme != "https" or page_id == last_action or approved:
                continue
            nodes = list(walk(doc))
            names = " ".join(" ".join(node.get_name().split()) for node in nodes)
            if page.hostname == "claude.ai":
                if "Just a moment" in doc.get_name() or "Verify you are human" in names:
                    raise LoginError("Claude's browser verification needs a person.")
                if page.path == "/oauth/authorize" and parse_qs(page.query).get("state") == state:
                    if (
                        "Claude Code would like to connect" in names
                        and f"Logged in as {email}" in names
                        and action(nodes, "Authorize")
                    ):
                        approved = True
                    elif "Logged in as" in names and f"Logged in as {email}" not in names:
                        raise LoginError("Chrome is signed into a different Claude account.")
                    elif not action(nodes, "Continue with Google"):
                        continue
                elif page.path == "/login" and action(nodes, "Continue with Google"):
                    pass
                else:
                    continue
            elif page.hostname == "accounts.google.com":
                if "Choose an account" in names and action(nodes, None, account_row):
                    pass
                elif (
                    "You're signing back in to Claude" in names
                    and email in names and action(nodes, "Continue")
                ):
                    pass
                else:
                    continue
            else:
                continue
            last_action = page_id
        time.sleep(.5)

    if not saw_browser:
        raise LoginError("Chrome did not expose an accessible sign-in page on the virtual display.")
    if approved:
        raise LoginError("Claude Code did not confirm the browser callback.")
    raise LoginError("Chrome needs a first sign-in or additional verification in its dedicated profile.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", required=True)
    parser.add_argument("--setup", action="store_true", help="open the dedicated Chrome profile for interactive sign-in")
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
        before = login_status()
        if before.get("loggedIn") and before.get("email") != args.email:
            raise LoginError("Claude Code is currently using a different account.")

        with tempfile.TemporaryDirectory(prefix="claude-login-", dir=os.environ["XDG_RUNTIME_DIR"]) as directory:
            request = Path(directory) / "authorization-url"
            env = dict(os.environ, BROWSER=os.environ["SPAWNKIT_CLAUDE_BROWSER_HOOK"], SPAWNKIT_CLAUDE_BROWSER_REQUEST=str(request))
            with process(["claude", "auth", "login", "--claudeai"], env=env) as cli:
                url = read_login_url(request, cli)
                chrome = [
                    "google-chrome", f"--user-data-dir={state / 'chrome'}",
                    "--no-first-run", "--no-default-browser-check", "--new-window",
                ]
                if args.setup:
                    print("Finish signing into Claude in the dedicated Chrome window.", flush=True)
                    with process([*chrome, url]):
                        if cli.wait(timeout=480) != 0:
                            raise LoginError("The interactive Claude Code sign-in did not succeed.")
                else:
                    with accessibility() as atspi:
                        with process([
                            *chrome, "--ozone-platform=x11",
                            "--force-renderer-accessibility=complete", url,
                        ]) as browser:
                            automate(atspi, browser, cli, args.email, url)

        status = login_status()
        if not status.get("loggedIn") or status.get("authMethod") != "claude.ai" or status.get("email") != args.email:
            raise LoginError("Claude Code did not report the expected subscription account.")
        print(f"Claude Code sign-in verified for {args.email}.")


if __name__ == "__main__":
    try:
        main()
    except LoginError as error:
        sys.exit(str(error))
    except (OSError, KeyError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(f"Claude Code sign-in could not finish ({type(error).__name__}).")
