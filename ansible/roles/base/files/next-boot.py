#!/usr/bin/python3 -I
"""spawnkit-next-boot: commands queued now that run once, as root, early in the next boot.

  spawnkit-next-boot add NAME [--description TEXT] [--script FILE | -- COMMAND ARGS...]
  spawnkit-next-boot list [--json]          queued tasks, in the order they will run
  spawnkit-next-boot remove ID              drop a queued task
  spawnkit-next-boot history [--json]       tasks already run, with exit status and log
  spawnkit-next-boot run                    run the queue now (spawnkit-next-boot.service at boot)

The service starts after the local file systems and before the login screen, so a task runs
before any desktop session, without the network. Each task leaves the queue before it starts,
so one that fails or hangs the boot is never repeated; its log and status stay in the history.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

STATE = Path("/var/lib/spawnkit/next-boot")
HISTORY_KEPT = 50


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def queue_dir(state):
    return state / "queue"


def history_dir(state):
    return state / "history"


def read(task_dir):
    return json.loads((task_dir / "task.json").read_text()) | {"id": task_dir.name}


def queued(state):
    root = queue_dir(state)
    return [read(d) for d in sorted(root.iterdir())] if root.is_dir() else []


def history(state):
    root = history_dir(state)
    return [read(d) for d in sorted(root.iterdir())] if root.is_dir() else []


def add(state, name, command=None, script=None, description=""):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
        raise ValueError("NAME is lower-case letters, digits and hyphens")
    if bool(command) == bool(script):
        raise ValueError("give either --script FILE or -- COMMAND")
    root = queue_dir(state)
    root.mkdir(parents=True, exist_ok=True)
    # The sequence number keeps tasks in the order they were added.
    number = max((int(d.name.split("-", 1)[0]) for d in root.iterdir()), default=0) + 1
    task = root / f"{number:04d}-{name}"
    task.mkdir()
    if script:
        shutil.copyfile(script, task / "script")
        (task / "script").chmod(0o700)
    (task / "task.json").write_text(json.dumps(
        {"name": name, "description": description, "command": command or ["./script"], "added": now()},
        indent=2) + "\n")
    return read(task)


def remove(state, task_id):
    task = queue_dir(state) / task_id
    if not (task / "task.json").is_file():
        raise ValueError(f"no queued task {task_id}")
    shutil.rmtree(task)


def run(state):
    """Run every queued task once, in order. Returns how many failed."""
    failures = 0
    runs = history_dir(state)
    runs.mkdir(parents=True, exist_ok=True)
    for task in queued(state):
        done = runs / f"{datetime.datetime.now():%Y%m%dT%H%M%S}-{task['id']}"
        # Out of the queue before it starts: a task that hangs or reboots the machine runs only once.
        (queue_dir(state) / task["id"]).rename(done)
        command = task["command"]
        started = now()
        print(f"spawnkit-next-boot: {task['id']}: {' '.join(command)}", flush=True)
        with open(done / "log", "w") as log:
            try:
                status = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                        cwd=done).returncode
            except OSError as error:
                log.write(f"{error}\n")
                status = 127
        result = {"started": started, "finished": now(), "status": status}
        (done / "task.json").write_text(json.dumps(read(done) | result, indent=2) + "\n")
        print(f"spawnkit-next-boot: {task['id']}: exit {status}", flush=True)
        failures += status != 0
    for old in sorted(runs.iterdir())[:-HISTORY_KEPT]:
        shutil.rmtree(old)
    return failures


def show(tasks, as_json, fields):
    if as_json:
        print(json.dumps(tasks, indent=2))
        return
    for task in tasks:
        print("  ".join([task["id"], *(str(task.get(f, "")) for f in fields)]))
        if task.get("description"):
            print(f"    {task['description']}")


def main(argv):
    parser = argparse.ArgumentParser(prog="spawnkit-next-boot", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("add")
    p.add_argument("name")
    p.add_argument("--description", default="")
    p.add_argument("--script", type=Path)
    for name in ("list", "history"):
        sub.add_parser(name).add_argument("--json", action="store_true")
    sub.add_parser("remove").add_argument("id")
    sub.add_parser("run")
    # Everything after `--` is the task's command, whatever options it contains.
    split = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:split])
    command = argv[split + 1:]
    state = Path(os.environ.get("SPAWNKIT_NEXT_BOOT_STATE", STATE))
    try:
        if command and args.action != "add":
            raise ValueError("only add takes a command after --")
        if args.action == "add":
            print(json.dumps(add(state, args.name, command, args.script, args.description), indent=2))
        elif args.action == "list":
            show(queued(state), args.json, ["added", "command"])
        elif args.action == "history":
            show(history(state), args.json, ["finished", "status"])
        elif args.action == "remove":
            remove(state, args.id)
        else:
            return 1 if run(state) else 0
    except (ValueError, OSError) as error:
        sys.exit(f"spawnkit-next-boot: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
