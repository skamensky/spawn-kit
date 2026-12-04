"""spawnkit-passwords: a password picker for the desktop, fed from the personal-secrets bundle.

sync                    pull the bundle, keep its logins and keys in the Secret Service keyring and
                        tell the picker; prints {"entries": N, "changed": bool} as JSON
search [QUERY] [--context TEXT] [--limit N]
                        print the ranked matches for QUERY as JSON (never the secrets themselves)
show                    open the picker (the wrapper sends this straight over D-Bus)
serve                   run the picker: a resident window that opens in a frame on Ctrl+Alt+P
                        (a shortcut its KWin script registers)

Nothing waits on the network: the picker reads the index from the keyring once, holds it in
memory and redraws on each keystroke; sync runs on a timer and swaps the index in when it lands.
Secrets never touch the disk outside the keyring (gnome-keyring, encrypted with the login
password), never reach stdout, and go to the clipboard marked as a password, so CopyQ keeps
them out of its history.

A second card beside the list shows every field of the highlighted entry and follows the
highlight (secrets masked until Ctrl+R); Tab moves into it, where Enter types the chosen field
and Ctrl+C copies it.

Enter types the pick into the field you were in: the picker hides, focus returns to that window,
spawnkit-paste presses Ctrl+V there (Ctrl+Shift+V in a terminal), and PASTE_SECONDS later the
clipboard holds what it held before. Pasting rather than typing keystrokes is right under any
keyboard layout (Hebrew included) and for any character. Ctrl+C only copies; that copy is cleared
after CLEAR_SECONDS. The picker has no focus by then, so wl-copy (Wayland's data-control
protocol) restores and clears the clipboard rather than Qt.

An entry is every object in the bundle with a password (Chrome's /logins, /banks, ...) and every
token, key or password that stands alone (/github/GITHUB_TOKEN). The search reads intent:
- each word typed must match the site, the account or the path, ranked exact > prefix > inside a
  word > one typo > letters in order, and "gh" finds github through its initials;
- the site counts most: amazon.com's records answer "amazon", not "com" or "www";
- what you picked after typing this query (or any query it extends) comes first, and frequent,
  recent picks rank higher;
- the window you came from steers the order: a browser tab titled "Sign in - Amazon" puts the
  Amazon logins on top before you type anything.
"""
import argparse
import gzip
import hashlib
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
from pathlib import Path

NAME = "tech.shmuel.passwords"
PATH = "/passwords"
APP_ID = "spawnkit-passwords"
HELPER = Path.home() / "repos/skamensky/personal-gcp/scripts/personal-secrets.py"
KEYRING_ATTRS = {"application": APP_ID, "kind": "index"}
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "spawnkit/passwords.json"
QML = Path(os.environ.get("SPAWNKIT_PASSWORDS_QML", Path(__file__).with_name("passwords.qml")))
CLEAR_SECONDS = 30
PASTE_SECONDS = 1.5
# The previous window has keyboard focus again this long after the picker hides.
REFOCUS_MS = 220
LIMIT = 40
HALF_LIFE_DAYS = 21

# Leaves that are a credential on their own, outside a record with a password.
LONE_SECRET = re.compile(r"(token|api_?key|secret|password|passphrase)$", re.I)
# Fields the details view masks until Ctrl+R.
SECRET_FIELD = re.compile(r"pass|pin|cvv|cvc|secret|token|key|answer|otp|ssn|account.?num|routing|card", re.I)
# Top-level groups that only sort records; a record's name is what follows them.
CATEGORIES = {"logins", "banks", "identity", "hosting"}
# Rotating OAuth state, not something a person pastes.
SKIP_PATHS = ("/google/accounts/",)
SKIP_LEAVES = {"access_token", "refresh_token", "token_type", "id_token"}
# Host labels that say nothing about which site it is.
NOISE = {"www", "www2", "m", "login", "logins", "signin", "sign", "auth", "sso", "account", "accounts",
         "secure", "my", "app", "apps", "portal", "online", "web", "id", "idp", "home",
         "com", "net", "org", "io", "co", "il", "uk", "us", "de", "fr", "me", "ai", "app", "dev", "gov",
         "edu", "info", "biz", "tv", "cloud", "site", "xyz", "ac", "ca", "au", "in", "eu"}
# Browser and app chrome in window titles.
TITLE_NOISE = NOISE | {"google", "chrome", "chromium", "mozilla", "firefox", "brave", "edge", "microsoft",
                       "sign", "in", "to", "log", "the", "your", "and", "of", "for", "new", "tab", "page",
                       "welcome", "password", "username", "email", "dashboard", "settings"}
# What people call a site when its records say something else.
ALIASES = {
    "google": ["gmail", "youtube", "gcp", "drive"],
    "amazon": ["aws", "prime"],
    "microsoft": ["outlook", "office", "azure", "live", "hotmail", "msft"],
    "live": ["outlook", "hotmail", "microsoft"],
    "facebook": ["fb", "meta", "instagram"],
    "github": ["gh", "git"],
    "linkedin": ["li"],
    "paypal": ["pp"],
    "wellsfargo": ["wells"],
    "wells": ["wellsfargo"],
    "schwab": ["charles"],
    "americanexpress": ["amex"],
    "amex": ["americanexpress"],
    "israel_tax_authority": ["mas", "misim", "tax"],
    "gov": ["misim"],
}


def fold(text):
    """Lower case without accents; Hebrew letters stay."""
    return "".join(c for c in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(c)).lower()


def words(text):
    return [w for w in re.split(r"[^0-9a-z֐-׿]+", fold(text)) if w]


def unescape(segment):
    return segment.replace("~1", "/").replace("~0", "~")


def host_of(url):
    try:
        return (urllib.parse.urlsplit(url if "://" in url else "https://" + url).hostname or "").lower()
    except ValueError:
        return ""


def site_label(host):
    """The label that names the site: accounts.google.com -> google, my.wellsfargo.com -> wellsfargo."""
    labels = [label for label in host.split(".") if label]
    meaningful = [label for label in labels if label not in NOISE and not label.isdigit()]
    return meaningful[-1] if meaningful else (labels[0] if labels else "")


# ---------------------------------------------------------------------------------------------
# The index: built at sync time from the bundle, the only shape the picker ever reads.

def entries_from(document):
    out = []

    def walk(value, path):
        if any(path.startswith(skip) for skip in SKIP_PATHS):
            return
        if isinstance(value, dict):
            if isinstance(value.get("password"), str) and value["password"]:
                out.append(record_entry(path, value))
                return
            for key, child in value.items():
                child_path = path + "/" + key.replace("~", "~0").replace("/", "~1")
                if isinstance(child, str) and child and key not in SKIP_LEAVES and LONE_SECRET.search(key):
                    out.append(lone_entry(child_path, key, child))
                elif isinstance(child, dict):
                    walk(child, child_path)

    walk(document, "")
    return out


def flat_fields(record, prefix=""):
    """Every scalar in a record as [label, value], nested objects as "outer / inner"."""
    out = []
    for key, value in record.items():
        label = f"{prefix}{key}"
        if isinstance(value, dict):
            out += flat_fields(value, label + " / ")
        elif isinstance(value, list):
            text = ", ".join(str(v) for v in value if not isinstance(v, (dict, list)))
            if text:
                out.append([label, text])
        elif value not in (None, ""):
            out.append([label, str(value)])
    return out


def record_entry(path, record):
    segments = [unescape(s) for s in path.strip("/").split("/")]
    url = str(record.get("url") or "")
    host = host_of(url) if url else ""
    username = str(record.get("username") or record.get("email") or "")
    service = segments[1] if segments[0] == "logins" and len(segments) > 1 else segments[-1]
    site = site_label(host) if host else fold(service)
    title = host.removeprefix("www.") if host else " ".join(segments[1:] if segments[0] in CATEGORIES else segments)
    title = title.replace("_", " ").replace("-", " ") if not host else title
    return {"id": path, "kind": "login", "title": title, "site": site, "host": host, "url": url,
            "username": username, "name": str(record.get("name") or ""), "group": segments[0],
            "path": segments, "password": record["password"], "note": str(record.get("note") or ""),
            "fields": flat_fields(record)}


def lone_entry(path, key, value):
    segments = [unescape(s) for s in path.strip("/").split("/")]
    owner = " ".join(segments[:-1]).replace("_", " ").replace("-", " ")
    return {"id": path, "kind": "key", "title": f"{owner} {key}".strip(), "site": segments[0], "host": "",
            "url": "", "username": "", "name": key, "group": segments[0], "path": segments,
            "password": value, "note": "", "fields": [[key, value]]}


def keyring():
    """The Secret Service (gnome-keyring, unlocked at login) and a plain session on it; the
    session bus is local, so the secret needs no transport encryption."""
    import dbus
    bus = dbus.SessionBus()
    service = dbus.Interface(bus.get_object("org.freedesktop.secrets", "/org/freedesktop/secrets"),
                             "org.freedesktop.Secret.Service")
    _, session = service.OpenSession("plain", dbus.String("", variant_level=1))
    return dbus, bus, service, session


def keyring_read():
    dbus, bus, service, session = keyring()
    unlocked, _ = service.SearchItems(KEYRING_ATTRS)
    if not unlocked:
        return []
    item = dbus.Interface(bus.get_object("org.freedesktop.secrets", unlocked[0]), "org.freedesktop.Secret.Item")
    try:
        return json.loads(gzip.decompress(bytes(item.GetSecret(session)[2])))
    except (OSError, EOFError, ValueError):
        return []  # not written by this version: the next sync replaces it


def keyring_write(entries):
    dbus, bus, service, session = keyring()
    collection = dbus.Interface(bus.get_object("org.freedesktop.secrets", "/org/freedesktop/secrets/aliases/default"),
                                "org.freedesktop.Secret.Collection")
    properties = {"org.freedesktop.Secret.Item.Label": "spawnkit passwords",
                  "org.freedesktop.Secret.Item.Attributes": dbus.Dictionary(KEYRING_ATTRS, signature="ss")}
    data = gzip.compress(json.dumps(entries, separators=(",", ":")).encode(), mtime=0)
    secret = dbus.Struct((session, dbus.ByteArray(b""), dbus.ByteArray(data), "application/gzip"))
    collection.CreateItem(properties, secret, True)


def load_helper():
    spec = importlib.util.spec_from_file_location("personal_secrets", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sync():
    helper = load_helper()
    _, document = helper.Store().read()
    entries = sorted(entries_from(document), key=lambda e: e["id"])
    digest = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    changed = digest != hashlib.sha256(json.dumps(keyring_read(), sort_keys=True).encode()).hexdigest()
    if changed:
        keyring_write(entries)
    # The picker, if it runs, swaps the new index in; a sync never starts it.
    subprocess.run(["busctl", "--user", "--auto-start=no", "call", NAME, PATH, NAME, "Reload"],
                   capture_output=True)
    return {"entries": len(entries), "changed": changed}


# ---------------------------------------------------------------------------------------------
# Search.

class Index:
    def __init__(self, entries, state):
        self.entries = entries
        self.by_id = {e["id"]: e for e in entries}
        self.state = state
        self.fields = [self._fields(e) for e in entries]

    @staticmethod
    def _fields(e):
        """(word, weight, is_site) for every word the entry answers to, best weight kept."""
        found = {}

        def add(ws, weight, site=False):
            for w in ws:
                if found.get(w, (0,))[0] < weight:
                    found[w] = (weight, site)

        site = fold(e["site"])
        add([site], 1.0, True)
        add(ALIASES.get(site, []), 0.85, True)
        labels = [x for x in e["host"].split(".") if x]
        add([x for x in labels if x not in NOISE], 0.9, True)
        add(words(e["title"]), 0.85)
        add(words(e["name"]), 0.8)
        for segment in e["path"]:
            add(words(segment), 0.6)
            add(ALIASES.get(fold(segment), []), 0.7)
        user = fold(e["username"])
        add([user], 0.75)
        add(words(user.split("@")[0]), 0.7)
        add(words(user.split("@")[1]) if "@" in user else [], 0.4)
        add(words(e["note"]), 0.3)
        add(labels, 0.25)
        joined = "".join(labels[:-1]) if len(labels) > 1 else ""
        add([joined] if joined else [], 0.5)
        return [(w, weight, is_site) for w, (weight, is_site) in found.items()]

    @staticmethod
    def match(token, word):
        if word == token:
            return 1.0
        if word.startswith(token):
            return 0.92 - 0.1 * (1 - len(token) / len(word))
        if len(token) >= 3 and token in word:
            return 0.62
        if len(token) >= 4 and typo(token, word[:len(token) + 1]):
            return 0.55
        if len(token) >= 2 and subsequence(token, word):
            return 0.3 * len(token) / len(word) + 0.2
        return 0.0

    def initials(self, token, fields):
        """gh -> github? No: initials of a multi-word title, ita -> israel tax authority."""
        letters = "".join(w[0] for w, _, _ in fields if w)
        return len(token) >= 2 and token in letters

    def search(self, query, context=(), limit=LIMIT):
        tokens = words(query)
        uses = self.state.get("uses", {})
        learned = learned_picks(self.state, fold(query).strip())
        now = time.time()
        scored = []
        for entry, fields in zip(self.entries, self.fields):
            score = 0.0
            for token in tokens:
                best = max((self.match(token, w) * weight for w, weight, _ in fields), default=0.0)
                if best == 0.0 and self.initials(token, fields):
                    best = 0.4
                if best == 0.0:
                    break
                score += best
            else:
                if tokens:
                    score /= len(tokens)
                score += 0.6 * learned.get(entry["id"], 0)
                score += 0.25 * frecency(uses.get(entry["id"], []), now)
                score += (0.5 if not tokens else 0.15) * context_match(context, fields)
                # A login over a lone token of the same site, a record of its own over a browser copy.
                score += 0.04 * (entry["kind"] == "login") + 0.02 * (entry["group"] != "logins")
                if not tokens and score == 0:
                    score = -1
                scored.append((score, entry))
        scored.sort(key=lambda pair: (-pair[0], pair[1]["title"], pair[1]["username"]))
        return [public(e) for _, e in scored[:limit]]


def public(e):
    where = "/" + "/".join(e["path"][:-1]) if e["kind"] == "key" else e["group"] if e["group"] in CATEGORIES - {"logins"} else ""
    subtitle = " · ".join(x for x in (e["username"], where) if x)
    return {"id": e["id"], "title": e["title"], "subtitle": subtitle, "kind": e["kind"],
            "username": e["username"], "url": e["url"], "monogram": (e["site"] or e["title"] or "?")[:1].upper()}


def typo(a, b):
    """Within one edit (substitution, insertion, deletion or swap) of b or b's prefix."""
    if abs(len(a) - len(b)) > 1:
        b = b[:len(a)]
    if a == b:
        return True
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long = (a, b) if len(a) < len(b) else (b, a)
    for i in range(len(long)):
        if long[:i] + long[i + 1:] == short:
            return True
    return False


def subsequence(token, word):
    if not word or token[0] != word[0]:
        return False
    it = iter(word)
    return all(ch in it for ch in token)


def frecency(stamps, now):
    return min(1.0, sum(math.pow(0.5, (now - t) / 86400 / HALF_LIFE_DAYS) for t in stamps) / 4)


def learned_picks(state, query):
    """Picks after this query or any it extends, so "amaz" remembers what "am" led to."""
    weights = {}
    if not query:
        return weights
    for q, picks in state.get("queries", {}).items():
        if query.startswith(q) or (len(query) >= 2 and q.startswith(query)):
            closeness = min(len(q), len(query)) / max(len(q), len(query))
            total = sum(picks.values())
            for entry_id, count in picks.items():
                weights[entry_id] = max(weights.get(entry_id, 0), closeness * count / total)
    return weights


def context_match(context, fields):
    if not context:
        return 0.0
    sites = {w for w, _, is_site in fields if is_site and len(w) >= 3}
    return 1.0 if sites & set(context) else 0.0


def context_words(caption, resource_class=""):
    found = [w for w in words(caption) + words(resource_class) if w not in TITLE_NOISE and len(w) >= 3]
    # "amazon.com" in a title is one word to words(); its site label is the useful part.
    for raw in re.findall(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", fold(caption)):
        found.append(site_label(raw))
    return found


def load_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def record_pick(state, entry_id, query):
    now = time.time()
    state.setdefault("uses", {}).setdefault(entry_id, []).append(now)
    state["uses"][entry_id] = state["uses"][entry_id][-20:]
    query = fold(query).strip()
    if query:
        picks = state.setdefault("queries", {}).setdefault(query, {})
        picks[entry_id] = picks.get(entry_id, 0) + 1
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(STATE)


# ---------------------------------------------------------------------------------------------
# The resident picker.

# KWin runs this for the whole session: it tells the picker which window is active, and it owns the
# global shortcut, so the shortcut works the moment the picker first starts (a shortcut on a
# launcher's .desktop action only takes effect after the next login).
SHORTCUT = "Ctrl+Alt+P"
CONTEXT_SCRIPT = """
function report(w) {
    if (!w || w.resourceClass === "spawnkit-passwords" || w.desktopFileName === "spawnkit-passwords")
        return;
    callDBus("tech.shmuel.passwords", "/passwords", "tech.shmuel.passwords", "Context",
             w.caption || "", w.resourceClass || "");
}
workspace.windowActivated.connect(report);
report(workspace.activeWindow);
registerShortcut("spawnkit-passwords", "Passwords: open the picker", "%s", function () {
    callDBus("tech.shmuel.passwords", "/passwords", "tech.shmuel.passwords", "Show");
});
""" % SHORTCUT


def serve():
    import dbus
    import dbus.service
    from dbus.mainloop.glib import DBusGMainLoop
    from PySide6.QtCore import QByteArray, QMimeData, QObject, QTimer, QUrl, Property, Signal, Slot
    from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon
    from PySide6.QtQml import QQmlApplicationEngine

    # Qt's event loop on Linux is GLib's, so dbus-python's GLib integration runs inside it.
    DBusGMainLoop(set_as_default=True)
    app = QGuiApplication(sys.argv[:1])
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName("Passwords")
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(QIcon.fromTheme("dialog-password"))
    app.setQuitOnLastWindowClosed(False)

    class Picker(QObject):
        """The window's backend. Keyring reads, indexing and ranking run on one worker thread,
        newest request first, so typing never waits; results come back as a queued signal."""
        shown = Signal()
        resultsChanged = Signal()
        statusChanged = Signal()
        delivered = Signal("QVariantList")
        reported = Signal(str)

        def __init__(self):
            super().__init__()
            self.state = load_state()
            self.index = Index([], self.state)
            self._results = []
            self._status = "Loading…"
            self.query = ""
            self.context = []
            self.copied = None
            self.clear_timer = QTimer(self, singleShot=True, interval=CLEAR_SECONDS * 1000)
            self.clear_timer.timeout.connect(lambda: self._clipboard(None))
            self.delivered.connect(self._deliver)
            self.reported.connect(self._report)
            self.jobs = {}
            self.wake = threading.Condition()
            threading.Thread(target=self._work, daemon=True).start()

        def _queue(self, kind, *args):
            with self.wake:
                self.jobs[kind] = args
                self.wake.notify()

        def _work(self):
            while True:
                with self.wake:
                    while not self.jobs:
                        self.wake.wait()
                    # A reload goes before the search that should see its entries.
                    kind = next(k for k in ("load", "remember", "search") if k in self.jobs)
                    args = self.jobs.pop(kind)
                try:
                    if kind == "load":
                        entries = keyring_read()
                        self.index = Index(entries, self.state)
                        self._queue("search", self.query, self.context)
                        self.reported.emit("" if entries else "Nothing synced yet: run spawnkit-passwords sync")
                    elif kind == "remember":
                        record_pick(self.state, *args)
                    else:
                        query, context = args
                        results = self.index.search(query, context)
                        if query == self.query:
                            self.delivered.emit(results)
                except Exception as exc:  # the picker outlives one failed read
                    self.reported.emit(f"Could not read the keyring: {exc}")

        def _deliver(self, results):
            self._results = results
            self.resultsChanged.emit()

        def _report(self, status):
            if status != self._status:
                self._status = status
                self.statusChanged.emit()

        def load(self):
            self._queue("load")

        @Property("QVariantList", notify=resultsChanged)
        def results(self):
            return self._results

        @Property(str, notify=statusChanged)
        def status(self):
            return self._status

        @Slot(str)
        def search(self, query):
            self.query = query
            self._queue("search", query, self.context)

        @Slot(str, result="QVariantList")
        def details(self, entry_id):
            """Every field of the entry for the details view, secrets included (they stay in
            this process); the view masks those marked secret."""
            entry = self.index.by_id.get(entry_id)
            if entry is None:
                return []
            return [{"label": label, "value": value, "secret": bool(SECRET_FIELD.search(label))}
                    for label, value in entry["fields"]]

        @Slot(str, str, bool)
        def pick(self, entry_id, field, inject):
            """Copy the password, the username or any field the details view lists by its label;
            with inject, paste it into the window the picker was opened over, then put back what
            the clipboard held."""
            entry = self.index.by_id.get(entry_id)
            if entry is None:
                return
            if field == "password":
                text, secret = entry["password"], True
            elif field == "username":
                text, secret = entry["username"], False
            else:
                text = next((v for label, v in entry["fields"] if label == field), None)
                if text is None:
                    return
                secret = bool(SECRET_FIELD.search(field))
            # Read while the picker still has focus: Wayland gives the clipboard only to it.
            before = QGuiApplication.clipboard().text() if inject else None
            self.put(text, secret)
            if inject:
                self.clear_timer.stop()
                self.copied = text
                QTimer.singleShot(REFOCUS_MS, lambda: self._paste(before))
            self._queue("remember", entry_id, self.query)

        @Slot(str)
        def openSite(self, entry_id):
            entry = self.index.by_id.get(entry_id)
            if entry and entry["url"]:
                QDesktopServices.openUrl(QUrl(entry["url"] if "://" in entry["url"] else "https://" + entry["url"]))
                self._queue("remember", entry_id, self.query)

        def _paste(self, before):
            def run():
                subprocess.run(["spawnkit-paste"], stdout=subprocess.DEVNULL, check=False)
                time.sleep(PASTE_SECONDS)
                self._restore(before)
            threading.Thread(target=run, daemon=True).start()

        def _clipboard(self, before):
            threading.Thread(target=self._restore, args=(before,), daemon=True).start()

        def _restore(self, before):
            """Put back the earlier clipboard text (None empties it), unless something else was
            copied since the secret went in."""
            secret, self.copied = self.copied, None
            if secret is None:
                return
            now = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, text=True, check=False).stdout
            if now != secret:
                return
            if before:
                subprocess.run(["wl-copy"], input=before, text=True, check=False)
            else:
                subprocess.run(["wl-copy", "--clear"], check=False)

        def put(self, text, secret):
            data = QMimeData()
            data.setText(text)
            if secret:
                # KDE's mark for a password: CopyQ and Klipper leave it out of their history.
                data.setData("x-kde-passwordManagerHint", QByteArray(b"secret"))
                self.copied = text
                self.clear_timer.start()
            QGuiApplication.clipboard().setMimeData(data)

        def show(self):
            self.shown.emit()
            self.search("")

    picker = Picker()
    engine = QQmlApplicationEngine()
    engine.addImportPath(os.environ.get("SPAWNKIT_UI", str(Path(__file__).parents[3] / "scripts/spawnkit-ui")))
    engine.rootContext().setContextProperty("picker", picker)
    engine.load(str(QML))
    if not engine.rootObjects():
        raise SystemExit("spawnkit-passwords: the window failed to load")

    bus = dbus.SessionBus()

    class Service(dbus.service.Object):
        @dbus.service.method(NAME)
        def Show(self):
            QTimer.singleShot(0, picker.show)
            watch_kwin()

        @dbus.service.method(NAME)
        def Reload(self):
            QTimer.singleShot(0, picker.load)

        @dbus.service.method(NAME, in_signature="ss")
        def Context(self, caption, resource_class):
            picker.context = context_words(caption, resource_class)

    script = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "spawnkit-passwords-context.js"
    script.write_text(CONTEXT_SCRIPT)

    def watch_kwin(fresh=False):
        """Keep the KWin script loaded; it is gone after a KWin restart. With fresh, replace the
        copy a previous picker loaded, so a new version takes over."""
        try:
            scripting = dbus.Interface(bus.get_object("org.kde.KWin", "/Scripting"), "org.kde.kwin.Scripting")
            if fresh and scripting.isScriptLoaded(APP_ID):
                scripting.unloadScript(APP_ID)
            if not scripting.isScriptLoaded(APP_ID):
                scripting.loadScript(str(script), APP_ID, signature="ss")
                scripting.start()
        except dbus.DBusException:
            pass

    name = dbus.service.BusName(NAME, bus, do_not_queue=True)  # noqa: F841 (held for the process' life)
    Service(bus, PATH)
    watch_kwin(fresh=True)
    QTimer.singleShot(0, picker.load)
    sys.exit(app.exec())


def main():
    parser = argparse.ArgumentParser(prog="spawnkit-passwords", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("sync")
    search = sub.add_parser("search")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--context", default="")
    search.add_argument("--limit", type=int, default=LIMIT)
    sub.add_parser("show")
    sub.add_parser("serve")
    args = parser.parse_args()
    if args.command == "serve":
        serve()
    elif args.command == "sync":
        print(json.dumps(sync()))
    elif args.command == "search":
        index = Index(keyring_read(), load_state())
        print(json.dumps(index.search(args.query, context_words(args.context), args.limit), ensure_ascii=False))
    elif args.command == "show":
        # D-Bus activation starts the picker if it is not running.
        result = subprocess.run(["busctl", "--user", "call", NAME, PATH, NAME, "Show"], capture_output=True, text=True)
        if result.returncode:
            raise SystemExit(result.stderr.strip())
        print(json.dumps({"shown": True}))


if __name__ == "__main__":
    main()
