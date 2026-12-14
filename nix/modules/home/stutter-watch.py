"""Catch Bluetooth mouse stutters in the background and keep a snapshot of each.

The mouse reports at a steady rate while it moves. A stutter is a gap in those reports that
cuts motion off: the reports on both sides of the gap still carry motion, where a hand that
pauses slows down first. kwin also logs "Pageflip timed out" when the display itself froze,
which looks the same on screen but leaves the reports untouched, so the journal is watched too.

Every freeze is one line in freezes.log. The first freeze of a burst also writes an incident
file holding the mouse timeline around it and the state of Wi-Fi, Bluetooth, load and the
journal at that moment; later freezes within a minute join the same incident.
"""

import argparse
import collections
import json
import os
import select
import struct
import subprocess
import sys
import time
from pathlib import Path

EVENT = struct.Struct("llHHi")
EV_SYN, EV_REL = 0, 2
REL_X, REL_Y = 0, 1
FREEZE_GAP = 0.15  # seconds without a report while the hand is moving
IDLE_GAP = 5.0  # longer gaps are the mouse going to sleep, not a stutter
MIN_MOTION = 4  # counts in the reports on both sides of a gap
BURST = 60.0  # freezes this close together share one incident
AFTER = 5.0  # seconds of context kept after the first freeze
HISTORY = 15.0  # seconds of mouse timeline kept in memory
KEEP_INCIDENTS = 300
JOURNAL_TRIGGERS = ("Pageflip timed out",)
JOURNAL_CONTEXT = "rtw89|Bluetooth|bluetoothd|wlp|wpa_supplicant|NetworkManager|kwin_wayland_drm|hid|btusb|i915|kdeconnect"


def state_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(base) / "spawnkit" / "stutter"


def find_mouse():
    """The first Bluetooth input device with a mouse handler: (event node, name) or None."""
    try:
        text = Path("/proc/bus/input/devices").read_text()
    except OSError:
        return None
    for block in text.split("\n\n"):
        name = handlers = None
        bluetooth = False
        for line in block.splitlines():
            if line.startswith("I:") and "Bus=0005" in line:
                bluetooth = True
            elif line.startswith("N: Name="):
                name = line[len("N: Name="):].strip('"')
            elif line.startswith("H: Handlers="):
                handlers = line.split("=", 1)[1].split()
        if bluetooth and handlers and any(h.startswith("mouse") for h in handlers):
            event = next((h for h in handlers if h.startswith("event")), None)
            if event:
                return f"/dev/input/{event}", name
    return None


def wifi_interface():
    for path in sorted(Path("/sys/class/net").glob("*/wireless")):
        return path.parent.name
    return None


def capture(argv, timeout=5):
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return (done.stdout + done.stderr).strip()
    except (OSError, subprocess.SubprocessError) as error:
        return f"<{error}>"


def busiest():
    """top's second frame: CPU use over half a second, not since each process started."""
    frames = capture(["top", "-b", "-n", "2", "-d", "0.5", "-o", "%CPU", "-w", "200"]).split("\ntop - ")
    return frames[-1].splitlines()[:22]


def stamp(t):
    return time.strftime("%H:%M:%S", time.localtime(t)) + f".{int(t % 1 * 1000):03d}"


class Watcher:
    def __init__(self, directory):
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)
        self.reports = collections.deque()  # (time, |dx|+|dy|)
        self.incident = None  # dict while a burst is open
        self.mouse = None
        self.mouse_name = None
        self.next_scan = 0.0
        self.dx = self.dy = 0

    # Input side.

    def open_mouse(self):
        found = find_mouse()
        if not found:
            return
        path, name = found
        try:
            self.mouse = open(path, "rb", buffering=0)
        except OSError as error:
            print(f"cannot open {path}: {error}", file=sys.stderr, flush=True)
            return
        self.mouse_name = name
        self.reports.clear()
        print(f"watching {name} at {path}", flush=True)

    def close_mouse(self):
        if self.mouse:
            self.mouse.close()
        self.mouse = None
        print("mouse gone; waiting for it to come back", flush=True)

    def read_mouse(self):
        try:
            data = self.mouse.read(EVENT.size * 64)
        except OSError:
            self.close_mouse()
            return
        if not data:
            self.close_mouse()
            return
        for offset in range(0, len(data) - EVENT.size + 1, EVENT.size):
            sec, usec, kind, code, value = EVENT.unpack_from(data, offset)
            if kind == EV_REL and code == REL_X:
                self.dx += value
            elif kind == EV_REL and code == REL_Y:
                self.dy += value
            elif kind == EV_SYN and code == 0:
                motion = abs(self.dx) + abs(self.dy)
                self.dx = self.dy = 0
                if motion:
                    self.report(sec + usec / 1e6, motion)

    def report(self, t, motion):
        if self.reports:
            last_t, last_motion = self.reports[-1]
            gap = t - last_t
            if FREEZE_GAP <= gap < IDLE_GAP and last_motion >= MIN_MOTION and motion >= MIN_MOTION:
                self.freeze("mouse", t, f"{gap * 1000:.0f} ms gap, {last_motion} counts before, {motion} after (jump)")
        self.reports.append((t, motion))
        while self.reports and self.reports[0][0] < t - HISTORY:
            self.reports.popleft()

    # Incidents.

    def freeze(self, kind, t, detail):
        line = f"{time.strftime('%Y-%m-%d', time.localtime(t))} {stamp(t)} {kind}: {detail}"
        with open(self.dir / "freezes.log", "a") as log:
            log.write(line + "\n")
        print(line, flush=True)
        if self.incident and t - self.incident["start"] < BURST:
            self.incident["freezes"].append(line)
            return
        self.finish()
        self.incident = {
            "start": t,
            "kind": kind,
            "freezes": [line],
            "snapshot_at": time.time() + AFTER,
            "snapshot": None,
        }

    def snapshot(self, incident):
        """The machine's state a few seconds after the first freeze of an incident."""
        start = incident["start"]
        incident["timeline"] = [
            f"{stamp(t)} {'+' if t >= start else '-'}{abs(t - start):6.3f}s motion={m}"
            for t, m in self.reports
            if start - 5 <= t
        ]
        wifi = wifi_interface()
        sections = [
            ("mouse", f"{self.mouse_name or 'not connected'}"),
            ("load", Path("/proc/loadavg").read_text().strip()),
            ("top processes (last 0.5 s)", busiest()),
        ]
        if wifi:
            sections += [
                ("wifi link", capture(["/usr/sbin/iw", "dev", wifi, "link"])),
                ("wifi station", capture(["/usr/sbin/iw", "dev", wifi, "station", "dump"])),
                ("wifi power save", capture(["/usr/sbin/iw", "dev", wifi, "get", "power_save"])),
            ]
        sections.append(("bluetooth", capture(["/usr/bin/bluetoothctl", "devices", "Connected"])))
        journal = capture([
            "/usr/bin/journalctl", "-b", "--no-pager", "-o", "short-precise",
            "--since", f"@{int(start - 60)}", "--grep", JOURNAL_CONTEXT,
        ], timeout=15)
        sections.append(("journal (60 s before, filtered)", journal.splitlines()[-80:]))
        incident["snapshot"] = sections

    def finish(self):
        """Write the open incident to disk."""
        incident, self.incident = self.incident, None
        if not incident:
            return
        if incident["snapshot"] is None:
            self.snapshot(incident)
        start = incident["start"]
        name = time.strftime("%Y%m%d-%H%M%S", time.localtime(start)) + f"-{incident['kind']}.txt"
        lines = [f"# {incident['kind']} stutter at {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(start))}", ""]
        lines += ["## freezes in this burst"] + incident["freezes"] + [""]
        for title, body in incident["snapshot"]:
            lines.append(f"## {title}")
            lines += body if isinstance(body, list) else [body]
            lines.append("")
        lines += ["## mouse reports from 5 s before to the snapshot"] + incident["timeline"]
        (self.dir / name).write_text("\n".join(lines) + "\n")
        old = sorted(self.dir.glob("2*.txt"))
        for path in old[:-KEEP_INCIDENTS]:
            path.unlink()

    def tick(self):
        now = time.time()
        if self.incident:
            if self.incident["snapshot"] is None and now >= self.incident["snapshot_at"]:
                self.snapshot(self.incident)
            if now - self.incident["start"] >= BURST:
                self.finish()
        if not self.mouse and now >= self.next_scan:
            self.next_scan = now + 5
            self.open_mouse()

    # Main loop.

    def run(self):
        journal = subprocess.Popen(
            ["/usr/bin/journalctl", "-b", "-f", "-n", "0", "-o", "json",
             "--output-fields=MESSAGE,__REALTIME_TIMESTAMP",
             "--grep", "|".join(JOURNAL_TRIGGERS)],
            stdout=subprocess.PIPE, text=True, bufsize=1,
        )
        try:
            while True:
                self.tick()
                watched = [journal.stdout] + ([self.mouse] if self.mouse else [])
                ready, _, _ = select.select(watched, [], [], 1.0)
                if self.mouse in ready:
                    self.read_mouse()
                if journal.stdout in ready:
                    line = journal.stdout.readline()
                    if not line:
                        raise SystemExit("journalctl ended")
                    entry = json.loads(line)
                    t = int(entry["__REALTIME_TIMESTAMP"]) / 1e6
                    self.freeze("display", t, entry.get("MESSAGE", ""))
        finally:
            self.finish()
            journal.terminate()


def incidents(directory):
    result = []
    for path in sorted(directory.glob("2*.txt")):
        lines = path.read_text().splitlines()
        freezes = []
        if "## freezes in this burst" in lines:
            for line in lines[lines.index("## freezes in this burst") + 1:]:
                if not line:
                    break
                freezes.append(line)
        result.append({"path": str(path), "title": lines[0].lstrip("# "), "freezes": freezes})
    return result


def main():
    parser = argparse.ArgumentParser(prog="spawnkit-stutter", description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, default=state_dir())
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="watch in the foreground (the user service runs this)")
    listing = commands.add_parser("list", help="the recorded incidents, oldest first")
    listing.add_argument("--json", action="store_true")
    freezes = commands.add_parser("freezes", help="every freeze seen, one per line")
    freezes.add_argument("-n", type=int, default=50)
    args = parser.parse_args()
    if args.command == "run":
        Watcher(args.dir).run()
    elif args.command == "list":
        found = incidents(args.dir)
        if args.json:
            print(json.dumps(found, indent=2))
        for item in [] if args.json else found:
            print(f"{item['title']}  ({len(item['freezes'])} freezes)  {item['path']}")
    elif args.command == "freezes":
        log = args.dir / "freezes.log"
        if log.exists():
            print("\n".join(log.read_text().splitlines()[-args.n:]))


if __name__ == "__main__":
    main()
