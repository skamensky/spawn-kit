#!/usr/bin/python3 -I
"""spawnkit-boot-status: say on the boot and shutdown splash what the machine is waiting for.

  spawnkit-boot-status watch    while the splash is up, show any job that runs for a while
  spawnkit-boot-status jobs     the jobs systemd is running now, as JSON

Ubuntu's splash is a spinner with no text, so a boot held by a file system check, a disk that
never appears, a kernel module rebuild or a slow service looks hung, and so does a shutdown
waiting for a virtual machine or a service that is slow to stop. Every second this reads
systemd's job queue and, once a job has run for SLOW seconds, puts one line under the spinner:
"Starting <description>... 12s". A unit can supply a better line than its description by
writing it to /run/spawnkit/boot-status/<unit> (spawnkit-next-boot writes its task's latest
log line there). The watcher stops once the splash has gone.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

DETAILS = Path(os.environ.get("SPAWNKIT_BOOT_STATUS_DIR", "/run/spawnkit/boot-status"))
SLOW = 3  # seconds a job runs before it is named on the splash
WIDTH = 110  # characters the splash line keeps
# The splash's own units wait for the whole boot; naming them would say nothing.
IGNORED = ("plymouth-", "spawnkit-boot-status")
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


def detail(unit):
    try:
        return (DETAILS / unit).read_text().strip()
    except OSError:
        return ""


def line(running, seen, now, describe, detail):
    """The splash line for the running jobs: the longest-running slow one, and how many more."""
    slow = sorted((seen[job], unit, kind) for job, unit, kind in running if now - seen[job] >= SLOW)
    if not slow:
        return ""
    since, unit, kind = slow[0]
    text = detail(unit) or f"{VERBS.get(kind, kind.capitalize())} {describe(unit)}..."
    text = f"{text} {int(now - since)}s"
    if len(slow) > 1:
        text += f" (+{len(slow) - 1} more)"
    return text if len(text) <= WIDTH else text[:WIDTH - 3] + "..."


def splash_up():
    return run(["plymouth", "--ping"]).returncode == 0


def watch():
    seen, names, shown = {}, {}, ""
    # The shutdown splash may start a moment after this does.
    for _ in range(20):
        if splash_up():
            break
        time.sleep(0.5)
    while splash_up():
        now = time.monotonic()
        running = jobs()
        for job, _, _ in running:
            seen.setdefault(job, now)
        current = {job for job, _, _ in running}
        for job in [j for j in seen if j not in current]:
            del seen[job]
        text = line(running, seen, now, lambda unit: describe(unit, names), detail)
        if text != shown:
            if shown:
                run(["plymouth", "hide-message", f"--text={shown}"])
            if text:
                run(["plymouth", "display-message", f"--text={text}"])
            shown = text
        time.sleep(1)
    return 0


def main(argv):
    if argv == ["watch"]:
        return watch()
    if argv == ["jobs"]:
        print(json.dumps([{"job": j, "unit": u, "type": t} for j, u, t in jobs()], indent=2))
        return 0
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
