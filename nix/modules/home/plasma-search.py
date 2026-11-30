"""Application search for Plasma (the Start menu and KRunner) that learns from what you launch.

serve                   run the tech.shmuel.apps KRunner D-Bus runner
query TEXT              print the ranked matches for TEXT as JSON
launch APP [--query Q] [--new-window]
                        bring up APP (a desktop file id): its topmost open window, or, when it has
                        none or with --new-window, a new start; with Q, learn that Q led to it.
                        Prints {"app": APP, "action": "focused" | "launched"}
history                 print the learned launches as JSON
properties [--executable] TARGET
                        open the Properties dialog of TARGET (a path or file: URL) or, with
                        --executable, of the program that TARGET (a desktop file) runs

An application scores by how its name matches the query (whole name, name prefix, word prefix,
initials, letters in order from a word's start, substring, then keywords, generic name and command, then a fuzzy subsequence), plus
what it has learned: apps launched after typing this query, or one it extends or shortens, rank
higher, and so, a little, do apps launched often and recently. A declared preference
(~/.config/spawnkit/search.json, {"prefer": {"note": "org.kde.kate.desktop"}}) puts its app first
for that query, any start of it of three letters or more, and anything typed after it.
"""
import configparser
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

NAME = "tech.shmuel.apps"
PATH = "/runner"
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "spawnkit/search.json"
PREFERENCES = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "spawnkit/search.json"
LIMIT = 12
HALF_LIFE_DAYS = 14
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "spawnkit-search"
FOCUS_PATH = "/focus"
FOCUS_TIMEOUT = 0.5
NEW_WINDOW = "new-window"
# Desktop actions that open another window, for "Open a new window" (Ptyxis's Activate only
# presents the window it has).
NEW_WINDOW_ACTIONS = ("new-window", "new-empty-window")
# Brings forward the topmost window whose desktop file name or class is one of the app's names
# (minimized or on another desktop included), then reports back whether there was one.
FOCUS_SCRIPT = """
(function () {
    const p = PARAMS;
    function mine(w) {
        return w.normalWindow && !w.skipTaskbar
            && (p.names.indexOf((w.desktopFileName || "").toLowerCase()) >= 0
                || p.names.indexOf((w.resourceClass || "").toLowerCase()) >= 0);
    }
    const order = workspace.stackingOrder;
    let found = null;
    for (let i = order.length - 1; i >= 0 && !found; i--)
        if (mine(order[i])) found = order[i];
    if (found) {
        if (found.minimized) found.minimized = false;
        if (found.desktops.length && found.desktops.indexOf(workspace.currentDesktop) < 0)
            workspace.currentDesktop = found.desktops[0];
        workspace.activeWindow = found;
    }
    callDBus(p.service, p.path, "tech.shmuel.apps.Focus", "Done", p.token, found !== null);
})();
"""


def data_dirs():
    home = os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share"))
    rest = os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":")
    return [Path(d) / "applications" for d in [home, *rest] if d]


def words(text):
    return [w for w in re.split(r"[^\w]+", text.lower()) if w]


class App:
    def __init__(self, app_id, entry, path):
        self.id = app_id
        self.path = path
        self.name = entry.get("Name", app_id)
        self.icon = entry.get("Icon", "application-x-executable")
        self.comment = entry.get("Comment", "")
        self.generic = entry.get("GenericName", "")
        self.keywords = [k for k in entry.get("Keywords", "").split(";") if k]
        command = entry.get("Exec", "").split()
        self.command = os.path.basename(command[0]) if command else ""
        self.lname = self.name.lower()
        self.name_words = words(self.name)
        self.initials = "".join(w[0] for w in self.name_words)
        self.extra_words = words(" ".join([self.generic, self.command, *self.keywords]))
        # How its windows identify themselves: Wayland app ids follow the desktop file name,
        # X11 classes follow StartupWMClass.
        self.window_names = sorted({n.lower() for n in (app_id.removesuffix(".desktop"), entry.get("StartupWMClass", "")) if n})


def read_entry(path, section="Desktop Entry"):
    parser = configparser.RawConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    try:
        parser.read(path, encoding="utf-8")
        return dict(parser[section])
    except (configparser.Error, KeyError, UnicodeDecodeError, OSError):
        return None


def shown(entry):
    desktops = set(os.environ.get("XDG_CURRENT_DESKTOP", "KDE").split(":"))
    only = set(filter(None, entry.get("OnlyShowIn", "").split(";")))
    hidden = set(filter(None, entry.get("NotShowIn", "").split(";")))
    try_exec = entry.get("TryExec")
    return (
        entry.get("Type") == "Application"
        and entry.get("NoDisplay", "").lower() != "true"
        and entry.get("Hidden", "").lower() != "true"
        and (not only or only & desktops)
        and not hidden & desktops
        and (not try_exec or shutil.which(try_exec))
    )


class Catalog:
    """The visible desktop entries, rescanned whenever an applications directory changes."""

    def __init__(self):
        self.stamp = None
        self.apps = {}

    def current(self):
        stamp = tuple(d.stat().st_mtime_ns if d.is_dir() else 0 for d in data_dirs())
        if stamp != self.stamp:
            self.stamp, self.apps = stamp, self.scan()
        return self.apps

    @staticmethod
    def scan():
        apps, seen, names = {}, set(), set()
        for root in data_dirs():
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*.desktop")):
                app_id = str(path.relative_to(root)).replace("/", "-")
                if app_id in seen:  # an earlier directory overrides later ones
                    continue
                seen.add(app_id)
                entry = read_entry(path)
                if entry and shown(entry):
                    app = App(app_id, entry, path)
                    # One result per name: Firefox from the profile hides the snap's Firefox.
                    if app.lname not in names:
                        names.add(app.lname)
                        apps[app_id] = app
        return apps


def subsequence(query, text):
    position = 0
    for char in query:
        position = text.find(char, position) + 1
        if not position:
            return False
    return True


def term_score(term, app):
    """0-100 for how one query term matches the app, or 0."""
    if app.lname == term:
        return 100
    if app.lname.startswith(term):
        return 92
    for index, word in enumerate(app.name_words):
        if word.startswith(term):
            return 84 - 2 * index
    if len(term) > 1 and app.initials.startswith(term):
        return 76
    if len(term) > 1 and any(w.startswith(term[0]) and subsequence(term[1:], w[1:]) for w in app.name_words):
        return 68  # "wa" for WhatsApp, before "wa" inside Software
    if term in app.lname:
        return 64
    for word in app.extra_words:
        if word.startswith(term):
            return 56
    if any(term in word for word in app.extra_words):
        return 44
    if len(term) > 2 and subsequence(term, app.lname):
        return 30
    return 0


def text_score(query, app):
    if app.lname == query:
        return 100
    scores = [term_score(term, app) for term in query.split()]
    if not scores or not all(scores):
        return 0
    # Shorter names win ties: "System Settings" before "NVIDIA X Server Settings".
    return sum(scores) / len(scores) - min(len(app.name), 40) / 20


class History:
    def __init__(self):
        try:
            self.data = json.loads(STATE.read_text())
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("apps", {})
        self.data.setdefault("queries", {})

    def learn(self, query, app_id):
        now = time.time()
        app = self.data["apps"].setdefault(app_id, {"count": 0, "last": now})
        app["count"] += 1
        app["last"] = now
        if query:
            picks = self.data["queries"].setdefault(query, {})
            picks[app_id] = picks.get(app_id, 0) + 1
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, sort_keys=True))
        tmp.replace(STATE)

    def boost(self, query, app_id):
        """0-1 for apps picked after this query or one it extends or shortens."""
        weight = 0.0
        for typed, picks in self.data["queries"].items():
            count = picks.get(app_id)
            if not count:
                continue
            if typed == query:
                weight += 2 * count
            elif typed.startswith(query) or query.startswith(typed):
                weight += count
        return min(weight / 4, 1.0)

    def frecency(self, app_id):
        """0-1 from how often and how recently the app was launched through search."""
        app = self.data["apps"].get(app_id)
        if not app:
            return 0.0
        age_days = (time.time() - app["last"]) / 86400
        return min(app["count"] * 0.5 ** (age_days / HALF_LIFE_DAYS) / 10, 1.0)


def preferences():
    try:
        return json.loads(PREFERENCES.read_text())["prefer"]
    except (OSError, ValueError, KeyError):
        return {}


def preferred(query):
    """The apps declared for this query, a start of it, or a query it starts."""
    return {app_id for typed, app_id in preferences().items()
            if (len(query) > 2 and typed.lower().startswith(query)) or query.startswith(typed.lower())}


def search(catalog, history, text):
    query = " ".join(text.lower().split())
    if not query:
        return []
    results = []
    first = preferred(query)
    for app in catalog.current().values():
        base = 150 if app.id in first else text_score(query, app)
        if base:
            learned = 1.0 if app.id in first else history.boost(query, app.id)
            score = base + 40 * learned + 10 * history.frecency(app.id)
            results.append((score, learned, app))
    results.sort(key=lambda r: (-r[0], r[2].lname))
    return results[:LIMIT]


class Launcher:
    """Brings up an application: its open window when it has one, otherwise a new start.

    Starting does not go through kioclient, which spends about a second starting KIO before the
    application even begins: a D-Bus activatable application gets Activate, any other runs its
    Exec line in a scope of its own, as KIO would put it."""

    def __init__(self, bus):
        from dbus_next.service import ServiceInterface, method

        self.bus = bus
        self.pending = {}
        self.count = 0
        launcher = self

        class Reply(ServiceInterface):
            def __init__(self):
                super().__init__("tech.shmuel.apps.Focus")

            @method()
            def Done(self, token: "s", found: "b"):
                future = launcher.pending.get(token)
                if future and not future.done():
                    future.set_result(found)

        bus.export(FOCUS_PATH, Reply())

    async def call(self, destination, path, interface, member, signature="", body=()):
        from dbus_next import Message, MessageType
        from dbus_next.errors import DBusError

        reply = await self.bus.call(Message(destination=destination, path=path, interface=interface,
                                            member=member, signature=signature, body=list(body)))
        if reply.message_type == MessageType.ERROR:
            raise DBusError(reply.error_name, reply.body[0] if reply.body else "")
        return reply.body

    async def open(self, app, new_window=False):
        """"focused" when an open window of APP came forward, else "launched"."""
        if not new_window and await self.focus(app):
            return "focused"
        entry = read_entry(app.path) or {}
        declared = set(filter(None, entry.get("Actions", "").split(";")))
        action = next((a for a in NEW_WINDOW_ACTIONS if a in declared), None) if new_window else None
        await self.start(app, entry, action)
        return "launched"

    async def focus(self, app):
        """Raise and activate APP's topmost window through a one-shot KWin script."""
        import asyncio

        from dbus_next.errors import DBusError

        self.count += 1
        token = f"{os.getpid()}-{self.count}"
        name = f"spawnkit-focus-{token}"
        script = RUNTIME / f"{name}.js"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(FOCUS_SCRIPT.replace("PARAMS", json.dumps({
            "names": app.window_names, "service": self.bus.unique_name, "path": FOCUS_PATH, "token": token})))
        future = asyncio.get_running_loop().create_future()
        self.pending[token] = future
        try:
            await self.call("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "loadScript", "ss", [str(script), name])
            # KWin 6.6 ignores Script.run on a script loaded over D-Bus; start runs every loaded one.
            await self.call("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "start")
            return await asyncio.wait_for(future, FOCUS_TIMEOUT)
        except (asyncio.TimeoutError, DBusError) as err:
            print(f"focusing {app.id} failed ({err!r}); starting it", file=sys.stderr, flush=True)
            return False
        finally:
            self.pending.pop(token, None)
            try:
                await self.call("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "unloadScript", "s", [name])
            except DBusError:
                pass
            script.unlink(missing_ok=True)

    async def start(self, app, entry, action=None):
        """Start APP, or run its desktop ACTION."""
        from dbus_next.errors import DBusError

        if entry.get("Terminal", "").lower() == "true":
            # kioclient knows which terminal to run it in.
            subprocess.Popen(["kioclient", "exec", str(app.path)], start_new_session=True,
                             env=await self.environment(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        if entry.get("DBusActivatable", "").lower() == "true":
            stem = app.id.removesuffix(".desktop")
            path = "/" + stem.replace(".", "/").replace("-", "_")
            try:
                # The bus starts the application if it is not running.
                if action:
                    await self.call(stem, path, "org.freedesktop.Application", "ActivateAction",
                                    "sava{sv}", [action, [], {}])
                else:
                    await self.call(stem, path, "org.freedesktop.Application", "Activate", "a{sv}", [{}])
                return
            except DBusError as err:
                print(f"activating {stem} failed ({err!r}); running its Exec line", file=sys.stderr, flush=True)
        argv = exec_argv((read_entry(app.path, f"Desktop Action {action}") or {}) if action else entry, app)
        if not argv:
            print(f"{app.id} names no program", file=sys.stderr, flush=True)
            return
        env = await self.environment()
        cwd = entry.get("Path") or env.get("HOME") or str(Path.home())
        try:
            process = subprocess.Popen(argv, cwd=cwd, env=env, start_new_session=True,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as err:
            print(f"starting {app.id} failed: {err}", file=sys.stderr, flush=True)
            return
        # Out of this service's cgroup, so restarting the service never ends the application.
        from dbus_next import Variant

        unit = "app-spawnkit-" + re.sub(r"[^A-Za-z0-9_.:]", "_", app.id.removesuffix(".desktop")) + f"-{process.pid}.scope"
        try:
            await self.call("org.freedesktop.systemd1", "/org/freedesktop/systemd1",
                            "org.freedesktop.systemd1.Manager", "StartTransientUnit", "ssa(sv)a(sa(sv))",
                            [unit, "fail", [["PIDs", Variant("au", [process.pid])],
                                            ["Description", Variant("s", app.name)],
                                            ["CollectMode", Variant("s", "inactive-or-failed")]], []])
        except DBusError as err:
            print(f"no scope for {app.id}: {err!r}", file=sys.stderr, flush=True)

    async def environment(self):
        """The user manager's current environment. The service starts at boot, before the login
        session imports its PATH, so its own environment lacks the Nix profile and launchers that
        name a bare program (Exec=kate) failed with "Could not find the program"."""
        from dbus_next.errors import DBusError

        try:
            (value,) = await self.call("org.freedesktop.systemd1", "/org/freedesktop/systemd1",
                                       "org.freedesktop.DBus.Properties", "Get", "ss",
                                       ["org.freedesktop.systemd1.Manager", "Environment"])
            return dict(item.split("=", 1) for item in value.value if "=" in item)
        except DBusError:
            return dict(os.environ)

    async def record(self, app_id):
        """Plasma's recent and frequent lists read this usage database."""
        from dbus_next.errors import DBusError

        try:
            await self.call("org.kde.ActivityManager", "/ActivityManager/Resources",
                            "org.kde.ActivityManager.Resources", "RegisterResourceEvent", "susu",
                            ["org.kde.krunner", 0, f"applications:{app_id}", 0])
        except DBusError:
            pass


def exec_argv(entry, app):
    """The Exec line as a command, its field codes expanded or dropped as for a launch without files."""
    try:
        words = shlex.split(entry.get("Exec", ""))
    except ValueError:
        return []
    argv = []
    for word in words:
        if word == "%i":
            if entry.get("Icon"):
                argv += ["--icon", entry["Icon"]]
            continue
        if word in ("%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%v", "%m"):
            continue
        word = re.sub(r"%[fFuUdDnNvm]", "", word.replace("%c", app.name).replace("%k", str(app.path)))
        argv.append(word.replace("%%", "%"))
    return argv


async def open_app(launcher, history, catalog, app_id, query, new_window=False):
    app = catalog.current().get(app_id)
    if app is None:
        return None
    started = time.monotonic()
    action = await launcher.open(app, new_window)
    print(f"{action} {app_id} in {(time.monotonic() - started) * 1000:.0f} ms", flush=True)
    history.learn(" ".join(query.lower().split()), app_id)
    await launcher.record(app_id)
    return action


def local_path(target):
    return unquote(urlsplit(target).path) if target.startswith("file:") else target


def executable(desktop_file):
    """The real file behind a desktop file's Exec line."""
    command = shlex.split((read_entry(desktop_file) or {}).get("Exec", ""))
    if command[:1] == ["env"]:
        command = command[1:]
    while command and "=" in command[0]:
        command = command[1:]
    if not command:
        sys.exit(f"{desktop_file} names no program")
    found = shutil.which(command[0])
    if found is None:
        sys.exit(f"{command[0]} is not installed or not on PATH")
    return os.path.realpath(found)


def properties(target, program):
    path = local_path(target)
    if program:
        path = executable(path)
    if not os.path.lexists(path):
        sys.exit(f"{path} does not exist")
    # The file manager owns this dialog. It answers only once the dialog closes, so don't wait.
    subprocess.run(["dbus-send", "--session", "--type=method_call",
                    "--dest=org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                    "org.freedesktop.FileManager1.ShowItemProperties",
                    f"array:string:{Path(os.path.abspath(path)).as_uri()}", "string:"], check=True)


def serve():
    import asyncio

    from dbus_next import BusType, Variant
    from dbus_next.aio import MessageBus
    from dbus_next.service import ServiceInterface, method

    catalog, history = Catalog(), History()
    tasks = set()

    class Runner(ServiceInterface):
        def __init__(self, launcher):
            super().__init__("org.kde.krunner1")
            self.launcher = launcher
            self.query = ""

        @method()
        def Actions(self) -> "a(sss)":
            # Enter on a result brings up the app's open window; this starts another instance.
            return [[NEW_WINDOW, "Open a new window", "window-new"]]

        @method()
        def Match(self, query: "s") -> "a(sssida{sv})":
            self.query = query
            matches = []
            for score, learned, app in search(catalog, history, query):
                category = 100 if score >= 80 or learned else 70
                # Kickoff offers Properties for anything with a local URL.
                properties = {"category": Variant("s", "Applications"),
                              "urls": Variant("as", [Path(app.path).as_uri()])}
                if app.comment or app.generic:
                    properties["subtext"] = Variant("s", app.comment or app.generic)
                matches.append([app.id, app.name, app.icon, category, min(score / 150, 1.0), properties])
            return matches

        @method()
        def Run(self, match_id: "s", action_id: "s"):
            # Answer at once: the menu waits on this call, and the launch happens meanwhile.
            task = asyncio.get_running_loop().create_task(
                open_app(self.launcher, history, catalog, match_id, self.query, action_id == NEW_WINDOW))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    async def main():
        bus = await MessageBus(bus_type=BusType.SESSION).connect()
        bus.export(PATH, Runner(Launcher(bus)))
        await bus.request_name(NAME)
        await bus.wait_for_disconnect()

    asyncio.run(main())


def launch_once(app_id, query, new_window):
    import asyncio

    from dbus_next.aio import MessageBus

    async def run():
        bus = await MessageBus().connect()
        action = await open_app(Launcher(bus), History(), Catalog(), app_id, query, new_window)
        bus.disconnect()
        return action

    action = asyncio.run(run())
    if action is None:
        sys.exit(f"{app_id} is not a visible application")
    print(json.dumps({"app": app_id, "action": action}))


def main(argv):
    if argv == ["serve"]:
        serve()
    elif len(argv) == 2 and argv[0] == "query":
        history = History()
        print(json.dumps([
            {"id": app.id, "name": app.name, "score": round(score, 1), "learned": round(learned, 2)}
            for score, learned, app in search(Catalog(), history, argv[1])
        ], indent=1))
    elif len(argv) >= 2 and argv[0] == "launch":
        rest, query, new_window = argv[2:], "", False
        if "--new-window" in rest:
            rest.remove("--new-window")
            new_window = True
        if rest[:1] == ["--query"] and len(rest) == 2:
            query, rest = rest[1], []
        if rest:
            sys.exit(__doc__)
        launch_once(argv[1], query, new_window)
    elif argv == ["history"]:
        print(json.dumps(History().data, indent=1, sort_keys=True))
    elif len(argv) == 2 and argv[0] == "properties":
        properties(argv[1], False)
    elif argv[:2] == ["properties", "--executable"] and len(argv) == 3:
        properties(argv[2], True)
    else:
        sys.exit(__doc__)


main(sys.argv[1:])
