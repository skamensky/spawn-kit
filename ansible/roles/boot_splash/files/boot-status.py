#!/usr/bin/python3 -I
"""spawnkit-boot-status: list on the boot and shutdown splash the steps that are taking a while.

  spawnkit-boot-status watch                  while the splash is up, send it the slow steps
  spawnkit-boot-status jobs                   the jobs systemd is running now, as JSON
  spawnkit-boot-status art --out DIR          draw the theme's spinner and coloured logo frames
  spawnkit-boot-status preview [--shutdown] [--record FILE.mp4]
                                              play a sample boot on a hidden display (root)

Ubuntu's splash is a spinner with no text, so a boot held by a file system check, a disk that
never appears, a kernel module rebuild or a slow service looks hung, and so does a shutdown
waiting for a virtual machine or a service that is slow to stop. Every second this reads
systemd's job queue and sends the spawnkit theme (spawnkit.script beside this file) every job
that has run for SLOW seconds: running ones with a bar filled from how long the same step took
on earlier boots (kept in HISTORY), finished ones with how long they took.

A unit can describe itself better than systemd can by writing JSON to
/run/spawnkit/boot-status/<unit>: {"label": ..., "detail": ..., "key": ..., "keep_power": true}.
label replaces "Starting <description>", detail is a second line (spawnkit-next-boot puts its
task's latest log line there), key names the step in HISTORY, and keep_power asks the splash
to warn against powering off while it runs. The watcher stops once the splash has gone.
"""
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

DETAILS = Path(os.environ.get("SPAWNKIT_BOOT_STATUS_DIR", "/run/spawnkit/boot-status"))
HISTORY = Path(os.environ.get("SPAWNKIT_BOOT_HISTORY", "/var/lib/spawnkit/boot-status/durations.json"))
SLOW = 3  # seconds a job runs before it is listed
RUNNING_ROWS = 2  # running steps listed; the rest become "and N more"
DONE_ROWS = 3  # finished steps listed, the latest last
KEPT = 5  # durations remembered per step; the estimate is their median
WIDTH = 70  # characters a label or detail keeps
# The splash's own units wait for the whole boot; listing them would say nothing.
IGNORED = ("plymouth-", "spawnkit-boot-status", "spawnkit-shutdown-status")
VERBS = {"start": "Starting", "stop": "Stopping", "restart": "Restarting", "reload": "Reloading"}


def run(argv):
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True)


def jobs():
    """Running jobs as (id, unit, type)."""
    listing = run(["systemctl", "list-jobs", "--no-legend", "--plain", "--no-pager"]).stdout
    found = []
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) >= 4 and fields[3] == "running" and not fields[1].startswith(IGNORED):
            found.append((fields[0], fields[1], fields[2]))
    return found


def describe(unit, cache):
    if unit not in cache:
        cache[unit] = run(["systemctl", "show", "--property=Description", "--value", unit]).stdout.strip() or unit
    return cache[unit]


def override(unit):
    try:
        found = json.loads((DETAILS / unit).read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def load_history():
    try:
        found = json.loads(HISTORY.read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def save_history(history):
    # At shutdown the root file system may already be read-only; the next run records again.
    try:
        HISTORY.parent.mkdir(parents=True, exist_ok=True)
        HISTORY.write_text(json.dumps(history, indent=1, sort_keys=True) + "\n")
    except OSError:
        pass


def clean(text):
    """A field the theme can split on: its separators removed, cut to WIDTH."""
    text = " ".join(str(text).replace("|", "/").replace("^", " ").split())
    return text if len(text) <= WIDTH else text[:WIDTH - 3] + "..."


def clock(seconds):
    seconds = int(seconds)
    return f"{seconds}s" if seconds < 60 else f"{seconds // 60}:{seconds % 60:02d}"


class Board:
    """The slow steps of one boot or shutdown, fed systemd's running jobs once a second."""

    def __init__(self, history, describe, override, save=save_history):
        self.history, self.describe, self.override, self.save = history, describe, override, save
        self.running = {}  # job id -> {"since", "label", "key", "detail", "keep_power"}
        self.done = []  # (label, seconds), in the order they finished

    def tick(self, running, now):
        """Take the jobs running now; return the splash status for them."""
        current = {job for job, _, _ in running}
        for job in [job for job in self.running if job not in current]:
            step = self.running.pop(job)
            seconds = now - step["since"]
            if seconds >= SLOW:
                self.done.append((step["label"], seconds))
                durations = self.history.get(step["key"], [])[-(KEPT - 1):] + [round(seconds)]
                self.history[step["key"]] = durations
                self.save(self.history)
        for job, unit, kind in running:
            mine = self.override(unit)
            step = self.running.setdefault(job, {"since": now})
            step["label"] = mine.get("label") or f"{VERBS.get(kind, kind.capitalize())} {self.describe(unit)}"
            step["key"] = mine.get("key") or f"{kind} {unit}"
            step["detail"] = mine.get("detail", "")
            step["keep_power"] = bool(mine.get("keep_power"))
        return self.status(now)

    def estimate(self, key):
        durations = self.history.get(key)
        return statistics.median(durations) if durations else None

    def status(self, now):
        slow = sorted((step for step in self.running.values() if now - step["since"] >= SLOW),
                      key=lambda step: step["since"])
        warning = ""
        keeping = [step for step in slow if step["keep_power"]]
        if keeping:
            warning = "Do not power off until this finishes"
        rows = []
        for step in slow[:RUNNING_ROWS]:
            elapsed, typical = now - step["since"], self.estimate(step["key"])
            if typical and elapsed < typical:
                percent, time_text = min(99, int(100 * elapsed / typical)), f"{clock(elapsed)} of ~{clock(typical)}"
            elif typical:
                percent, time_text = -1, f"{clock(elapsed)}, usually {clock(typical)}"
            else:
                percent, time_text = -1, clock(elapsed)
            rows.append(("r", percent, step["label"], time_text, step["detail"]))
        if len(slow) > RUNNING_ROWS:
            rows.append(("m", -1, f"and {len(slow) - RUNNING_ROWS} more", "", ""))
        for label, seconds in self.done[-DONE_ROWS:]:
            rows.append(("d", 100, label, clock(seconds), ""))
        return payload(warning, rows)


def payload(warning, rows):
    """The `plymouth update --status` text spawnkit.script reads."""
    lines = [clean(warning)] + ["^".join([state, str(percent), clean(label), clean(time_text), clean(detail)])
                                for state, percent, label, time_text, detail in rows]
    return "spawnkit^" + "|".join(lines)


def splash_up():
    return run(["plymouth", "--ping"]).returncode == 0


def send(status):
    run(["plymouth", "update", f"--status={status}"])


def watch():
    names = {}
    board = Board(load_history(), lambda unit: describe(unit, names), override)
    # The shutdown splash may start a moment after this does.
    for _ in range(20):
        if splash_up():
            break
        time.sleep(0.5)
    shown = None
    while splash_up():
        status = board.tick(jobs(), time.monotonic())
        if status != shown:
            send(status)
            shown = status
        time.sleep(1)
    return 0


BGRT = Path("/sys/firmware/acpi/bgrt/image")
SPINNER_FRAMES = 60
SHINE_FRAMES = 24
# The logo's gradient, left to right.
LOGO_COLOURS = [(111, 211, 255), (138, 125, 255), (232, 107, 214)]


def blend(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def gradient(t):
    t = min(max(t, 0.0), 1.0) * (len(LOGO_COLOURS) - 1)
    i = min(int(t), len(LOGO_COLOURS) - 2)
    return blend(LOGO_COLOURS[i], LOGO_COLOURS[i + 1], t - i)


def spinner_frames():
    """A thin faint ring with a bright arc that fades along its tail, one frame per 6 degrees."""
    from PIL import Image, ImageDraw
    size, ss = 128, 4
    big, width = size * ss, 6 * ss
    box = (width, width, big - width, big - width)
    frames = []
    for n in range(SPINNER_FRAMES):
        image = Image.new("RGBA", (big, big))
        draw = ImageDraw.Draw(image)
        draw.ellipse(box, outline=(255, 255, 255, 48), width=width)
        head = n * 360 / SPINNER_FRAMES
        for i in range(90):  # a 135-degree tail in 1.5-degree steps, brightest at the head
            start = head - 135 + i * 1.5
            draw.arc(box, start, start + 2, fill=(255, 255, 255, round(255 * ((i + 1) / 90) ** 2)), width=width)
        frames.append(image.resize((size, size), Image.LANCZOS))
    return frames


def logo_frames(bgrt):
    """The firmware logo coloured with a gradient, then SHINE_FRAMES of a light band crossing it.

    The firmware draws its logo light on black, so its brightness becomes the alpha; the frames
    are cropped to the logo and the crop's offset inside the BGRT image is returned with them."""
    from PIL import Image
    grey = Image.open(bgrt).convert("L")
    left, top, right, bottom = grey.point(lambda v: 255 if v > 24 else 0).getbbox()
    pad = 4
    box = (max(left - pad, 0), max(top - pad, 0), min(right + pad, grey.width), min(bottom + pad, grey.height))
    alpha = grey.crop(box)
    w, h = alpha.size
    colours = [gradient(x / (w - 1)) for x in range(w)]
    frames = []
    for n in range(SHINE_FRAMES + 1):
        # Frame 0 has no shine; the band then travels from off the left edge to off the right.
        centre = None if n == 0 else -0.25 + 1.5 * (n - 1) / (SHINE_FRAMES - 1)
        image = Image.new("RGBA", (w, h))
        pixels, mask = image.load(), alpha.load()
        for y in range(h):
            for x in range(w):
                a = mask[x, y]
                if not a:
                    continue
                colour = colours[x]
                if centre is not None:
                    # A soft band leaning 20 degrees, in logo widths.
                    d = (x + (h - y) * 0.36 - centre * w) / (0.09 * w)
                    colour = blend(colour, (255, 255, 255), 0.85 * math.exp(-d * d))
                pixels[x, y] = colour + (a,)
        frames.append(image)
    return frames, box[0], box[1]


def write_if_changed(path, image):
    import io
    data = io.BytesIO()
    image.save(data, "PNG", optimize=True)
    if path.exists() and path.read_bytes() == data.getvalue():
        return False
    path.write_bytes(data.getvalue())
    return True


def art(out):
    """Draw the theme's frames into OUT; print the logo's geometry and whether anything changed."""
    out = Path(out)
    changed = False
    for n, frame in enumerate(spinner_frames()):
        changed |= write_if_changed(out / f"spinner-{n:02d}.png", frame)
    logo = {"x": 0, "y": 0, "frames": 0}
    if BGRT.exists():
        frames, x, y = logo_frames(BGRT)
        for n, frame in enumerate(frames):
            changed |= write_if_changed(out / f"logo-{n:02d}.png", frame)
        logo = {"x": x, "y": y, "frames": len(frames)}
    print(json.dumps({"logo": logo, "changed": changed}))
    return 0


SAMPLE = [
    # (seconds into the sample, jobs running then)
    (0, [("1", "systemd-fsck@home.service", "start"), ("2", "spawnkit-next-boot.service", "start")]),
    (5, [("2", "spawnkit-next-boot.service", "start"), ("3", "NetworkManager-wait-online.service", "start")]),
    (12, [("2", "spawnkit-next-boot.service", "start")]),
    (18, []),
]


def preview(mode, record=None, size="2560x1600"):
    """Play SAMPLE on a second plymouthd with the spawnkit theme, drawn on a hidden X display.

    Xvfb gives plymouth's X11 renderer a screen nobody sees; with record, ffmpeg films it."""
    if os.geteuid() != 0:
        sys.exit("preview runs as root: sudo spawnkit-boot-status preview")
    if splash_up():
        sys.exit("a splash is already running")
    read, write = os.pipe()
    xvfb = subprocess.Popen(["Xvfb", "-displayfd", str(write), "-screen", "0", f"{size}x24", "-nolisten", "tcp"],
                            pass_fds=[write], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.close(write)
    with os.fdopen(read) as displayfd:
        display = ":" + displayfd.readline().strip()
    env = {**os.environ, "DISPLAY": display}
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("XAUTHORITY", None)
    camera = None
    try:
        started = subprocess.run(["plymouthd", f"--mode={mode}", "--no-boot-log", "--pid-file=/run/spawnkit-preview-plymouthd.pid",
                                  "--kernel-command-line=plymouth.splash=spawnkit plymouth.graphical"], env=env)
        if started.returncode:
            return started.returncode
        if record:
            ffmpeg = "/usr/bin/ffmpeg"  # Ubuntu's build has x11grab
            camera = subprocess.Popen([ffmpeg, "-loglevel", "error", "-y", "-f", "x11grab", "-framerate", "50", "-draw_mouse", "0",
                                       "-video_size", size, "-i", display, "-c:v", "libx264", "-preset", "ultrafast",
                                       "-crf", "18", "-pix_fmt", "yuv420p", record],
                                      env=env, stdin=subprocess.PIPE)
        descriptions = {"systemd-fsck@home.service": "File System Check on /home",
                        "NetworkManager-wait-online.service": "Network Manager Wait Online"}
        history = {"start systemd-fsck@home.service": [6, 7, 6], "restore-nvidia-580-196": [20]}
        build = "Building module(s)" + "." * 8

        def sample_override(unit):
            if unit != "spawnkit-next-boot.service":
                return {}
            return {"label": "Next-boot task restore-nvidia-580-196", "key": "restore-nvidia-580-196",
                    "detail": build, "keep_power": True}
        board = Board(history, lambda unit: descriptions.get(unit, unit), sample_override, save=lambda history: None)
        run(["plymouth", "show-splash"])
        for second in range(SAMPLE[-1][0] + 4):
            running = [entry for at, entry in SAMPLE if at <= second][-1]
            build += "." if second % 2 else ""
            send(board.tick(running, float(second)))
            time.sleep(1)
    finally:
        if camera:
            camera.communicate(b"q")
        run(["plymouth", "quit"])
        xvfb.terminate()
        xvfb.wait()
    return 0


def main(argv):
    if argv == ["watch"]:
        return watch()
    if argv == ["jobs"]:
        print(json.dumps([{"job": j, "unit": u, "type": t} for j, u, t in jobs()], indent=2))
        return 0
    if argv[:1] == ["art"] and len(argv) == 3 and argv[1] == "--out":
        return art(argv[2])
    if argv[:1] == ["preview"]:
        options = argv[1:]
        record = None
        if "--record" in options:
            at = options.index("--record")
            record = options[at + 1] if at + 1 < len(options) else sys.exit(__doc__)
            del options[at:at + 2]
        if options not in ([], ["--shutdown"]):
            sys.exit(__doc__)
        return preview("shutdown" if options else "boot", record)
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
