"""Spawnkit events: programs subscribe hooks to named events, and emit runs them.

Home Manager modules declare hooks with personal.events.<event>.<hook>; each is an
executable at ~/.config/spawnkit/events/<event>/<hook>. emit runs an event's hooks in
hook-name order, every one of them even when an earlier one fails, and prints JSON.
Anything that cannot run this command (a root service) starts the user unit
spawnkit-event@<event>.service instead, which runs the same emit.
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "spawnkit/events"
NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
# A hook that hangs must not hold up whatever emitted the event.
TIMEOUT = 60


def event_name(value):
    if not NAME.fullmatch(value):
        raise argparse.ArgumentTypeError(f"{value!r} is not an event name (lower case, digits, dashes)")
    return value


def hooks(event):
    directory = ROOT / event
    return sorted(p for p in directory.iterdir() if os.access(p, os.X_OK)) if directory.is_dir() else []


def emit(event):
    results = []
    for hook in hooks(event):
        try:
            done = subprocess.run([str(hook)], capture_output=True, text=True, timeout=TIMEOUT,
                                  env=os.environ | {"SPAWNKIT_EVENT": event})
            code, output = done.returncode, (done.stdout + done.stderr).strip()
        except subprocess.TimeoutExpired:
            code, output = None, f"timed out after {TIMEOUT} s"
        results.append({"hook": hook.name, "exit": code, "output": output})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="JSON: each event and the hooks subscribed to it")
    listing.add_argument("event", nargs="?", type=event_name)
    emitting = commands.add_parser("emit", help="Run an event's hooks; JSON results, exit 1 if any failed")
    emitting.add_argument("event", type=event_name)
    args = parser.parse_args()
    if args.command == "list":
        events = [args.event] if args.event else sorted(p.name for p in ROOT.iterdir()) if ROOT.is_dir() else []
        print(json.dumps({event: [h.name for h in hooks(event)] for event in events}, indent=2))
        return
    results = emit(args.event)
    print(json.dumps({"event": args.event, "hooks": results}, indent=2))
    sys.exit(1 if any(r["exit"] != 0 for r in results) else 0)


if __name__ == "__main__":
    main()
