#!/usr/bin/python3 -I
"""spawnkit-next-boot: tasks queued now for the next boot, as commands, specs for an agent, or both.

  spawnkit-next-boot add NAME [--description TEXT] [--spec FILE.md] [--script FILE | -- COMMAND ARGS...]
  spawnkit-next-boot list [--json]          queued tasks, in the order they will run
  spawnkit-next-boot remove ID              drop a queued task
  spawnkit-next-boot history [--json]       tasks already run, with exit status, log and agent state
  spawnkit-next-boot run                    run the queue now (spawnkit-next-boot.service at boot)
  spawnkit-next-boot agent-queue [--json]   run tasks waiting for an agent
  spawnkit-next-boot agent-prompt           the first message for that agent; exit 1 when none waits
  spawnkit-next-boot resolve ID [--note TEXT] [--unresolved]   record the agent's outcome

A command runs once, as root, after the local file systems and before the login screen, without
the network. Each task leaves the queue before it starts, so one that fails or hangs the boot is
never repeated; its log and status stay in the history. A task whose run is killed (the machine
powered off mid-task) keeps the status "interrupted" and waits for an agent like a failed one.
While a command runs, spawnkit-boot-status shows its name and latest log line on the boot splash,
so a slow module build does not look like a hang.

A spec is Markdown for an agent: the goal, how to verify it, and what to do when the command
failed. After login, spawnkit-next-boot-agent.service (Home Manager) opens the Spawnkit Agent on
every task that has a spec or whose command failed, until the agent resolves it. A task can be a
spec alone, for work that needs the network, a session or judgment.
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
STATUS = Path(os.environ.get("SPAWNKIT_BOOT_STATUS_DIR", "/run/spawnkit/boot-status")) / "spawnkit-next-boot.service"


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


def add(state, name, command=None, script=None, description="", spec=None):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
        raise ValueError("NAME is lower-case letters, digits and hyphens")
    if command and script:
        raise ValueError("give --script FILE or -- COMMAND, not both")
    if not (command or script or spec):
        raise ValueError("give a command (--script FILE or -- COMMAND), a --spec FILE.md, or both")
    root = queue_dir(state)
    root.mkdir(parents=True, exist_ok=True)
    # The sequence number keeps tasks in the order they were added.
    number = max((int(d.name.split("-", 1)[0]) for d in root.iterdir()), default=0) + 1
    task = root / f"{number:04d}-{name}"
    task.mkdir()
    if script:
        shutil.copyfile(script, task / "script")
        (task / "script").chmod(0o700)
        command = ["./script"]
    if spec:
        shutil.copyfile(spec, task / "spec.md")
    (task / "task.json").write_text(json.dumps(
        {"name": name, "description": description, "command": command or None, "spec": bool(spec),
         "added": now()}, indent=2) + "\n")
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
        command, status, started = task["command"], None, now()
        if command:
            # Recorded before it starts: if the run is killed (a power-off during a slow module
            # build), the task still reads as interrupted and waits for an agent at the next login.
            update(done, {"started": started, "status": "interrupted", "agent": "pending"})
            print(f"spawnkit-next-boot: {task['id']}: {' '.join(command)}", flush=True)
            with open(done / "log", "w") as log:
                try:
                    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                               stderr=subprocess.STDOUT, cwd=done)
                    while (status := poll(process)) is None:
                        progress(task["name"], done / "log")
                except OSError as error:
                    log.write(f"{error}\n")
                    status = 127
                finally:
                    progress(None, None)
            print(f"spawnkit-next-boot: {task['id']}: exit {status}", flush=True)
            failures += status != 0
        agent = "pending" if task.get("spec") or status else "none"
        result = {"started": started, "finished": now(), "status": status, "agent": agent}
        update(done, result)
    # Work still waiting for an agent is never pruned.
    finished = [d for d in sorted(runs.iterdir()) if read(d).get("agent") != "pending"]
    for old in finished[:-HISTORY_KEPT]:
        shutil.rmtree(old)
    return failures


def poll(process):
    try:
        return process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        return None


def last_line(log):
    """The task's latest output: what a module build is doing, its dots still growing."""
    with open(log, "rb") as stream:
        stream.seek(max(0, stream.seek(0, os.SEEK_END) - 4096))
        tail = stream.read().decode(errors="replace").replace("\r", "\n")
    return next((part.strip() for part in reversed(tail.split("\n")) if part.strip()), "")


def progress(name, log):
    """How spawnkit-boot-status lists the running task on the boot splash (None clears it)."""
    try:
        if name is None:
            STATUS.unlink(missing_ok=True)
            return
        STATUS.parent.mkdir(parents=True, exist_ok=True)
        STATUS.write_text(json.dumps({"label": f"Next-boot task {name}", "key": name,
                                      "detail": last_line(log)[-70:], "keep_power": True}))
    except OSError:
        pass


def update(task_dir, fields):
    (task_dir / "task.json").write_text(json.dumps(
        {k: v for k, v in (read(task_dir) | fields).items() if k != "id"}, indent=2) + "\n")


def agent_queue(state):
    """Run tasks that wait for an agent, with the paths it reads."""
    waiting = []
    for task in history(state):
        if task.get("agent") != "pending":
            continue
        where = history_dir(state) / task["id"]
        waiting.append(task | {"directory": str(where),
                               "spec_file": str(where / "spec.md") if task.get("spec") else None,
                               "log_file": str(where / "log") if task["command"] else None})
    return waiting


def agent_prompt(state):
    waiting = agent_queue(state)
    if not waiting:
        return None
    lines = ["Tasks queued for this boot with spawnkit-next-boot are waiting for you."
             " For each one, read its spec (when it has one) and its command's log (when it ran one).",
             "Carry out the spec: verify what it asks, and when the command failed, find out why and"
             " finish the job, through Spawnkit where the change belongs there.",
             "Then record the outcome with `sudo spawnkit-next-boot resolve ID --note \"...\"`"
             " (add --unresolved when it still needs Shmuel) and tell Shmuel what happened.", ""]
    for task in waiting:
        ran = "spec only" if task["command"] is None else f"command exited {task['status']}"
        lines.append(f"- {task['id']} ({ran}): {task['description'] or task['name']}")
        for key in ("spec_file", "log_file"):
            if task[key]:
                lines.append(f"  {key.replace('_file', '')}: {task[key]}")
    lines.append("")
    lines.append("`spawnkit-next-boot agent-queue --json` lists the same tasks.")
    return "\n".join(lines)


def resolve(state, task_id, note="", resolved=True):
    task = history_dir(state) / task_id
    if read(task).get("agent") != "pending":
        raise ValueError(f"{task_id} is not waiting for an agent")
    update(task, {"agent": "resolved" if resolved else "unresolved", "agent_note": note, "agent_at": now()})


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
    p.add_argument("--spec", type=Path)
    for name in ("list", "history", "agent-queue"):
        sub.add_parser(name).add_argument("--json", action="store_true")
    sub.add_parser("remove").add_argument("id")
    sub.add_parser("run")
    sub.add_parser("agent-prompt")
    p = sub.add_parser("resolve")
    p.add_argument("id")
    p.add_argument("--note", default="")
    p.add_argument("--unresolved", action="store_true")
    # Everything after `--` is the task's command, whatever options it contains.
    split = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:split])
    command = argv[split + 1:]
    state = Path(os.environ.get("SPAWNKIT_NEXT_BOOT_STATE", STATE))
    try:
        if command and args.action != "add":
            raise ValueError("only add takes a command after --")
        if args.action == "add":
            print(json.dumps(add(state, args.name, command, args.script, args.description, args.spec), indent=2))
        elif args.action == "list":
            show(queued(state), args.json, ["added", "command", "spec"])
        elif args.action == "history":
            show(history(state), args.json, ["finished", "status", "agent"])
        elif args.action == "agent-queue":
            show(agent_queue(state), args.json, ["status", "spec_file", "log_file"])
        elif args.action == "agent-prompt":
            prompt = agent_prompt(state)
            if prompt is None:
                return 1
            print(prompt)
        elif args.action == "resolve":
            resolve(state, args.id, args.note, not args.unresolved)
        elif args.action == "remove":
            remove(state, args.id)
        else:
            return 1 if run(state) else 0
    except (ValueError, OSError) as error:
        sys.exit(f"spawnkit-next-boot: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
