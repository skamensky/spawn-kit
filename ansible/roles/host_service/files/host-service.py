#!/usr/bin/python3 -I
"""host-service.py ACTION REVISION: run `host-config ACTION` (plan or apply) as root on REVISION.

Run by spawnkit-host-ACTION@REVISION.service, which polkit lets the Spawnkit user start without
a password. REVISION must be the tip of main on GitHub: the service fetches it into its own
root-owned clone, builds host-config from that clone's flake and runs it there, so it only ever
executes what is published on main, never the user's writable checkout or Nix profile.
"""
import fcntl
import os
import re
import subprocess
import sys
from pathlib import Path

REPOSITORY = "https://github.com/skamensky/spawn-kit"
STATE = Path("/var/lib/spawnkit/host-service")
CHECKOUT = STATE / "spawnkit"
NIX = "/nix/var/nix/profiles/default/bin/nix"


def git(*args):
    return subprocess.run(["/usr/bin/git", "-C", str(CHECKOUT), *args], check=True, text=True,
                          stdout=subprocess.PIPE).stdout.strip()


def main(argv):
    if len(argv) != 2 or argv[0] not in ("plan", "apply") or not re.fullmatch(r"[0-9a-f]{40}", argv[1]):
        sys.exit(__doc__)
    action, revision = argv
    STATE.mkdir(parents=True, exist_ok=True)
    # One run at a time: every run shares the clone.
    lock = open(STATE / "lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    if not (CHECKOUT / ".git").is_dir():
        subprocess.run(["/usr/bin/git", "clone", "--no-checkout", REPOSITORY, str(CHECKOUT)], check=True)
    git("fetch", "--prune", "origin", "+refs/heads/main:refs/remotes/origin/main")
    tip = git("rev-parse", "refs/remotes/origin/main")
    if tip != revision:
        sys.exit(f"{revision} is not the tip of main on GitHub ({tip}): push it first, or run the tip")
    git("checkout", "--quiet", "--force", "--detach", revision)
    git("clean", "-ffdxq")
    built = subprocess.run([NIX, "--extra-experimental-features", "nix-command flakes", "build", "--no-link",
                            "--print-out-paths", f"{CHECKOUT}#host-config"],
                           check=True, text=True, stdout=subprocess.PIPE).stdout.split()[-1]
    print(f"host-config {action} at {revision}", flush=True)
    os.execv(f"{built}/bin/host-config", ["host-config", action, "--repo", str(CHECKOUT)])


main(sys.argv[1:])
