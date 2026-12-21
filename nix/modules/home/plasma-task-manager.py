"""spawnkit-task-manager: Windows' Ctrl+Shift+Esc, which answers even when memory has run out.

serve           the resident daemon (the spawnkit-task-manager user service): watches the keyboards
                for Ctrl+Shift+Esc, owns tech.shmuel.TaskManager on the session bus and keeps the
                rescue window ready, locked in RAM
show [--rescue | --normal]
                ask the daemon to show a task manager; prints its JSON answer. Without a flag it
                picks by memory pressure: the rescue window when memory is short, otherwise every
                window is minimized and the panel stats widget's process window opens
pressure        the memory pressure reading that choice is made on, as JSON

When memory runs out, everything that is not in RAM has to be read back from swap or disk before it
can run, which is what froze the desktop: the panel's process window (inside plasmashell) and every
helper it starts were stuck behind that. The daemon instead loads all it needs at login and locks
itself in RAM (mlockall, allowed by the memory_guard host role's memlock limit); its unit sits in
the session slice with reserved memory and a large CPU and IO weight. Its rescue window lists the
top processes from `spawnkit-stats top`'s reader, which never waits on a swapping process, and
ends the chosen ones through spawnkit-stats' pidfd signalling.

The keys arrive two ways and both end up here. The daemon reads the keyboards' evdev devices (a udev
rule from the base host role lets the seat's user read them) without grabbing them, which also
works while Citrix or a VM viewer holds the keyboard and KWin's shortcuts are off, and while KWin is
slow. KWin's hotkey for the same keys (plasma.nix) keeps them from the focused window and calls
Show("hotkey") over D-Bus with busctl, a fallback for when the evdev path is missing; the daemon
ignores it when the keyboards already reported the press.
"""
import ctypes
import json
import os
import selectors
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spawnkit_stats as stats  # noqa: E402  (plasma-stats.py, installed beside this file)

BUS_NAME = "tech.shmuel.TaskManager"
OBJECT_PATH = "/tech/shmuel/TaskManager"
INTROSPECTION = f"""<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
 <interface name="{BUS_NAME}">
  <method name="Show"><arg name="mode" type="s" direction="in"/><arg name="result" type="s" direction="out"/></method>
  <method name="Status"><arg name="result" type="s" direction="out"/></method>
 </interface>
 <interface name="org.freedesktop.DBus.Introspectable">
  <method name="Introspect"><arg name="xml" type="s" direction="out"/></method>
 </interface>
</node>"""
MODES = ("auto", "rescue", "normal", "keys", "hotkey")
# A press shows once: the same source within DEBOUNCE, the other source within ECHO (KWin's hotkey
# command can arrive seconds late when the machine is struggling).
DEBOUNCE = 1.0
ECHO = 10.0
ROWS = 25


# ---------------------------------------------------------------------------------------------------
# Memory pressure


def pressure():
    info = stats.meminfo()
    psi = stats.pressure()
    available = info["MemAvailable"] / info["MemTotal"]
    swap_free = info["SwapFree"] / info["SwapTotal"] if info["SwapTotal"] else 1.0
    reasons = []
    if psi.get("memory_some_percent", 0) >= 10:
        reasons.append(f"tasks waited on memory {psi['memory_some_percent']:.0f}% of the last 10 s")
    if available < 0.08:
        reasons.append(f"only {available:.0%} of RAM available")
    if available < 0.15 and swap_free < 0.2:
        reasons.append(f"RAM {available:.0%} available and swap {swap_free:.0%} free")
    return {
        "rescue": bool(reasons),
        "reasons": reasons,
        "memory_available_bytes": info["MemAvailable"],
        "memory_total_bytes": info["MemTotal"],
        "swap_free_bytes": info["SwapFree"],
        "swap_total_bytes": info["SwapTotal"],
        "pressure": psi,
    }


# ---------------------------------------------------------------------------------------------------
# The panel's process window, shown when memory is fine


# Every normal window but plasmashell's own, which includes the process window being shown.
MINIMIZE_ALL = """
for (const w of workspace.windowList()) {
    if (w.normalWindow && w.minimizable && !w.minimized && w.resourceClass !== "org.kde.plasmashell")
        w.minimized = true;
}
"""

# Wayland lets a window take focus only with an activation token, which a key read from evdev has
# not got; KWin's scripting activates the rescue window instead.
ACTIVATE = """
for (const w of workspace.windowList()) {
    if (w.resourceClass === "spawnkit-task-manager") { w.minimized = false; workspace.activeWindow = w; }
}
"""

STATS_WIDGETS = """
var ids = [];
panels().forEach(function (p) { p.widgets("tech.shmuel.stats").forEach(function (w) { ids.push(w.id) }) });
print(ids.join(" "));
"""
STATE = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))


def busctl(*args):
    out = subprocess.run(["busctl", "--user", "--json=short", "--timeout=5", "call", *args],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out)["data"] if out.strip() else []


def kwin_script(name, source):
    # KWin may run the script after start returns, so it stays loaded (and its file in place)
    # until the next run unloads it.
    script = STATE / f"{name}.js"
    script.write_text(source)
    busctl("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "unloadScript", "s", name)
    busctl("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "loadScript", "ss", str(script), name)
    # KWin 6.6 ignores Script.run on a script loaded over D-Bus; start runs every loaded one.
    busctl("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting", "start")


def minimize_all():
    kwin_script("spawnkit-minimize-all", MINIMIZE_ALL)


def activate():
    try:
        kwin_script("spawnkit-task-manager-activate", ACTIVATE)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as err:
        log(f"KWin did not activate the rescue window: {err}")


def open_process_window():
    # The stats widget opens its process window when activated (main.qml); kglobalaccel invokes
    # its activation action, which the widget registers without keys.
    ids = busctl("org.kde.plasmashell", "/PlasmaShell", "org.kde.PlasmaShell", "evaluateScript", "s", STATS_WIDGETS)[0].split()
    if not ids:
        raise RuntimeError("no System stats widget on any panel")
    busctl("org.kde.kglobalaccel", "/component/plasmashell", "org.kde.kglobalaccel.Component",
           "invokeShortcut", "s", f"activate widget {ids[0]}")


# ---------------------------------------------------------------------------------------------------
# The daemon


def log(*parts):
    print(*parts, flush=True)


def lock_memory():
    """Keep every page this process has, and every one it gets later, in RAM."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.mlockall(1 | 2 | 4) != 0:  # MCL_CURRENT | MCL_FUTURE | MCL_ONFAULT: only pages in use
        err = ctypes.get_errno()
        log(f"mlockall failed: {os.strerror(err)}; the rescue window can be swapped out. "
            "Is the memory_guard host role's LimitMEMLOCK applied (it needs a new login)?")
        return False
    return True


def locked_bytes():
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmLck:"):
            return int(line.split()[1]) * 1024
    return 0


def size_text(n):
    return f"{n / 2**30:.1f} GiB" if n >= 2**30 else f"{n / 2**20:.0f} MiB"


def serve():
    # earlyoom passes over this name (memory_guard host role); the process is otherwise python3.
    ctypes.CDLL(None).prctl(15, b"spawnkit-taskmg", 0, 0, 0)  # PR_SET_NAME
    # Small thread stacks and one malloc arena: with mlockall every reserved page is real RAM.
    threading.stack_size(1 << 20)
    from PySide6.QtCore import QItemSelectionModel, QObject, Qt, QTimer, Signal
    from PySide6.QtGui import QColor, QFont, QGuiApplication, QKeySequence, QShortcut
    from PySide6.QtWidgets import (QAbstractItemView, QApplication, QHBoxLayout, QHeaderView, QLabel,
                                   QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

    app = QApplication([sys.argv[0]])
    QGuiApplication.setDesktopFileName("spawnkit-task-manager")
    app.setQuitOnLastWindowClosed(False)

    class Bridge(QObject):
        show = Signal(str)  # "rescue" or "normal", emitted from the D-Bus and keyboard threads

    class RescueWindow(QWidget):
        COLUMNS = ("Name", "PID", "CPU", "RAM", "Swap", "Unit", "User")

        def __init__(self):
            super().__init__()
            self.setWindowTitle("Task Manager")
            self.resize(900, 640)
            self.sort = "memory"
            self.sample = None
            self.rows = []
            self.users = {}
            layout = QVBoxLayout(self)
            self.summary = QLabel()
            self.summary.setWordWrap(True)
            layout.addWidget(self.summary)
            self.table = QTableWidget(0, len(self.COLUMNS))
            self.table.setHorizontalHeaderLabels(self.COLUMNS)
            self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
            self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            self.table.verticalHeader().hide()
            header = self.table.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.ResizeToContents)
            header.setSectionResizeMode(self.COLUMNS.index("Unit"), QHeaderView.Stretch)
            self.table.horizontalHeader().sectionClicked.connect(self.header_clicked)
            layout.addWidget(self.table)
            self.status = QLabel("Delete ends the selected processes, Shift+Delete kills them, Esc closes.")
            self.status.setWordWrap(True)
            layout.addWidget(self.status)
            buttons = QHBoxLayout()
            self.sort_button = QPushButton()
            self.sort_button.clicked.connect(self.toggle_sort)
            end = QPushButton("End (Delete)")
            end.clicked.connect(lambda: self.signal(stats.signals.SIGTERM))
            kill = QPushButton("Kill (Shift+Delete)")
            kill.clicked.connect(lambda: self.signal(stats.signals.SIGKILL))
            full = QPushButton("Full task manager")
            full.clicked.connect(lambda: (self.hide(), bridge.show.emit("normal")))
            close = QPushButton("Close (Esc)")
            close.clicked.connect(self.hide)
            for button in (self.sort_button, end, kill, full):
                buttons.addWidget(button)
            buttons.addStretch()
            buttons.addWidget(close)
            layout.addLayout(buttons)
            QShortcut(QKeySequence(Qt.Key_Delete), self, lambda: self.signal(stats.signals.SIGTERM))
            QShortcut(QKeySequence(Qt.SHIFT | Qt.Key_Delete), self, lambda: self.signal(stats.signals.SIGKILL))
            QShortcut(QKeySequence(Qt.Key_Escape), self, self.hide)
            self.timer = QTimer(self)
            self.timer.setInterval(1000)
            self.timer.timeout.connect(self.refresh)
            self.update_sort_button()

        def update_sort_button(self):
            self.sort_button.setText("Sorted by memory (CPU)" if self.sort == "memory" else "Sorted by CPU (memory)")

        def header_clicked(self, column):
            if self.COLUMNS[column] in ("CPU", "RAM", "Swap"):
                self.sort = "cpu" if self.COLUMNS[column] == "CPU" else "memory"
                self.update_sort_button()
                self.refresh()

        def toggle_sort(self):
            self.sort = "cpu" if self.sort == "memory" else "memory"
            self.update_sort_button()
            self.refresh()

        def user(self, uid):
            if uid not in self.users:
                try:
                    self.users[uid] = stats.pwd.getpwuid(uid).pw_name
                except KeyError:
                    self.users[uid] = str(uid)
            return self.users[uid]

        def refresh(self):
            now = time.monotonic()
            after = stats.light_sample()
            if self.sample is None:
                before, elapsed = after, 0
            else:
                before, elapsed = self.sample[0], now - self.sample[1]
            self.sample = (after, now)
            procs = stats.top_processes(before, after, elapsed, self.sort, ROWS)
            reading = pressure()
            psi = reading["pressure"]
            self.summary.setText(
                f"RAM {size_text(reading['memory_total_bytes'] - reading['memory_available_bytes'])} of "
                f"{size_text(reading['memory_total_bytes'])} used · swap "
                f"{size_text(reading['swap_total_bytes'] - reading['swap_free_bytes'])} of "
                f"{size_text(reading['swap_total_bytes'])} · waiting on memory "
                f"{psi.get('memory_some_percent', 0):.0f}% · load {os.getloadavg()[0]:.0f}"
                + (" · memory is short: " + "; ".join(reading["reasons"]) if reading["reasons"] else ""))
            selected = {self.rows[i.row()]["pid"] for i in self.table.selectionModel().selectedRows()
                        if i.row() < len(self.rows)}
            self.rows = procs
            self.table.setUpdatesEnabled(False)
            self.table.setRowCount(len(procs))
            for row, proc in enumerate(procs):
                cells = (proc["name"], str(proc["pid"]), f"{proc['cpu_percent']:.1f}%",
                         size_text(proc["memory_bytes"]), size_text(proc["swap_bytes"]),
                         proc["unit"] or "", self.user(proc["uid"]))
                for column, text in enumerate(cells):
                    item = QTableWidgetItem(text)
                    if column in (1, 2, 3, 4):
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if proc["critical"]:
                        item.setForeground(QColor("#c0392b"))
                    self.table.setItem(row, column, item)
            model = self.table.selectionModel()
            model.clearSelection()
            for row, proc in enumerate(procs):
                if proc["pid"] in selected:
                    model.select(self.table.model().index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
            self.table.setUpdatesEnabled(True)

        def signal(self, sig):
            chosen = [self.rows[i.row()] for i in self.table.selectionModel().selectedRows() if i.row() < len(self.rows)]
            critical = [p for p in chosen if p["critical"]]
            if critical:
                self.status.setText(f"{critical[0]['name']} is part of the desktop session; ending it would end the "
                                    f"session. Use `spawnkit-stats signal {critical[0]['pid']}:{critical[0]['start']} --kill` if you mean it.")
                return
            if not chosen:
                return
            results = stats.send([f"{p['pid']}:{p['start']}" for p in chosen], sig, 0)
            names = {p["pid"]: p["name"] for p in chosen}
            log(json.dumps({"signalled": results}))
            text = []
            for result in results:
                state = "sent" if result["sent"] else result.get("error", "not sent")
                text.append(f"{names[result['pid']]} ({result['pid']}): {result['signal']} {state}")
            self.status.setText("; ".join(text))
            self.table.clearSelection()
            QTimer.singleShot(300, self.refresh)

        def present(self):
            self.sample = None
            self.refresh()
            self.show()
            self.raise_()
            self.activateWindow()
            self.table.setFocus()
            self.timer.start()

        def hideEvent(self, event):
            self.timer.stop()
            super().hideEvent(event)

    bridge = Bridge()
    window = RescueWindow()

    def normal():
        try:
            minimize_all()
            open_process_window()
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, RuntimeError, IndexError) as err:
            log(f"the panel's process window did not open ({err}); showing the rescue window")
            bridge.show.emit("rescue")

    def on_show(mode):
        if mode == "rescue":
            shown = time.monotonic()
            window.present()
            log(json.dumps({"shown": "rescue", "seconds": round(time.monotonic() - shown, 3)}))
            # After the compositor has mapped the window.
            QTimer.singleShot(50, lambda: threading.Thread(target=activate, daemon=True).start())
        else:
            threading.Thread(target=normal, daemon=True).start()

    bridge.show.connect(on_show, Qt.QueuedConnection)

    lock = threading.Lock()
    last = {"source": None, "at": -ECHO}

    def request(mode):
        """Decide what a show request does; called from the D-Bus and keyboard threads."""
        now = time.monotonic()
        if mode in ("keys", "hotkey"):
            with lock:
                since = now - last["at"]
                if since < DEBOUNCE or (since < ECHO and last["source"] != mode):
                    return {"shown": False, "reason": f"the same press was handled {since:.1f} s ago"}
                last.update(source=mode, at=now)
        reading = None
        if mode in ("rescue", "normal"):
            chosen = mode
        elif window.isVisible():
            chosen = "rescue"  # already up: bring it forward rather than switching
        else:
            reading = pressure()
            chosen = "rescue" if reading["rescue"] else "normal"
        bridge.show.emit(chosen)
        result = {"shown": True, "mode": chosen, "source": mode}
        if reading and reading["reasons"]:
            result["reasons"] = reading["reasons"]
        return result

    def status():
        return {"pid": os.getpid(), "locked_bytes": locked_bytes(), "visible": window.isVisible(), **pressure()}

    # Load every code path the window uses before locking: the first refresh and paint import, read
    # fonts and fill caches that would otherwise have to come from disk while the machine is stuck.
    window.refresh()
    window.grab()
    window.toggle_sort()
    window.toggle_sort()
    window.grab()
    pressure()
    locked = lock_memory()
    log(json.dumps({"serving": True, "locked": locked, "locked_bytes": locked_bytes()}))

    threading.Thread(target=serve_dbus, args=(request, status), daemon=True).start()
    threading.Thread(target=watch_keys, args=(request,), daemon=True).start()
    sys.exit(app.exec())


def serve_dbus(request, status):
    from jeepney import new_error, new_method_return
    from jeepney.bus_messages import message_bus
    from jeepney.io.blocking import open_dbus_connection
    from jeepney.low_level import HeaderFields, MessageType

    conn = open_dbus_connection(bus="SESSION")
    owner = conn.send_and_get_reply(message_bus.RequestName(BUS_NAME, 4)).body[0]  # DO_NOT_QUEUE
    if owner != 1:
        log(f"{BUS_NAME} is owned by another process; exiting")
        os._exit(1)
    while True:
        msg = conn.receive()
        if msg.header.message_type != MessageType.method_call:
            continue
        fields = msg.header.fields
        member = fields.get(HeaderFields.member)
        interface = fields.get(HeaderFields.interface)
        try:
            if member == "Introspect" and interface in (None, "org.freedesktop.DBus.Introspectable"):
                conn.send(new_method_return(msg, "s", (INTROSPECTION,)))
            elif member == "Show" and interface in (None, BUS_NAME):
                mode = msg.body[0] if msg.body else "auto"
                if mode not in MODES:
                    conn.send(new_error(msg, "org.freedesktop.DBus.Error.InvalidArgs", "s", (f"mode is one of {', '.join(MODES)}",)))
                else:
                    conn.send(new_method_return(msg, "s", (json.dumps(request(mode)),)))
            elif member == "Status" and interface in (None, BUS_NAME):
                conn.send(new_method_return(msg, "s", (json.dumps(status()),)))
            else:
                conn.send(new_error(msg, "org.freedesktop.DBus.Error.UnknownMethod", "s", (f"no method {member}",)))
        except Exception as err:  # one bad call must not end the daemon
            log(f"D-Bus call {member} failed: {err!r}")


def watch_keys(request):
    import evdev
    import pyudev
    from evdev import ecodes

    ctrl = {ecodes.KEY_LEFTCTRL, ecodes.KEY_RIGHTCTRL}
    shift = {ecodes.KEY_LEFTSHIFT, ecodes.KEY_RIGHTSHIFT}
    other = {ecodes.KEY_LEFTALT, ecodes.KEY_RIGHTALT, ecodes.KEY_LEFTMETA, ecodes.KEY_RIGHTMETA}
    sel = selectors.DefaultSelector()
    devices = {}
    held = set()

    def add(path):
        if path in devices or not path.startswith("/dev/input/event"):
            return
        try:
            device = evdev.InputDevice(path)
        except OSError as err:
            log(f"skipping {path}: {err}")
            return
        keys = device.capabilities().get(ecodes.EV_KEY, [])
        if ecodes.KEY_ESC not in keys or ecodes.KEY_LEFTCTRL not in keys:
            device.close()
            return
        devices[path] = device
        sel.register(device, selectors.EVENT_READ)
        log(f"watching {path} ({device.name})")

    def remove(path):
        device = devices.pop(path, None)
        if device:
            sel.unregister(device)
            device.close()
            held.clear()

    monitor = pyudev.Monitor.from_netlink(pyudev.Context())
    monitor.filter_by("input")
    monitor.start()
    sel.register(monitor, selectors.EVENT_READ)
    for path in evdev.list_devices():
        add(path)
    if not devices:
        log("no readable keyboard: is the base host role's udev rule applied?")

    while True:
        for key, _ in sel.select():
            if key.fileobj is monitor:
                while (event := monitor.poll(0)) is not None:
                    if event.device_node:
                        if event.action == "add":
                            # udev applies the access rule after the node appears.
                            time.sleep(0.2)
                            add(event.device_node)
                        elif event.action == "remove":
                            remove(event.device_node)
                continue
            device = key.fileobj
            try:
                events = list(device.read())
            except OSError:
                remove(device.path)
                continue
            for event in events:
                if event.type != ecodes.EV_KEY:
                    continue
                if event.value == 0:
                    held.discard(event.code)
                elif event.value == 1:
                    held.add(event.code)
                    if event.code == ecodes.KEY_ESC and held & ctrl and held & shift and not held & other:
                        log(json.dumps(request("keys")))


def call(method, *args):
    from jeepney import DBusAddress, new_method_call
    from jeepney.io.blocking import open_dbus_connection

    address = DBusAddress(OBJECT_PATH, bus_name=BUS_NAME, interface=BUS_NAME)
    with open_dbus_connection(bus="SESSION") as conn:
        reply = conn.send_and_get_reply(new_method_call(address, method, "s" if args else None, args), timeout=10)
    if reply.header.message_type.name == "error":
        raise SystemExit(f"spawnkit-task-manager: {reply.body[0] if reply.body else 'D-Bus error'}")
    return reply.body[0]


def main():
    args = sys.argv[1:]
    if args == ["serve"]:
        serve()
    elif args and args[0] == "show" and args[1:] in ([], ["--rescue"], ["--normal"]):
        print(call("Show", args[1][2:] if len(args) > 1 else "auto"))
    elif args == ["status"]:
        print(call("Status"))
    elif args == ["pressure"]:
        print(json.dumps(pressure()))
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
