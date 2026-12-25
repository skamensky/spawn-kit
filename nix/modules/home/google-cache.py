"""One scheduled sync of Gmail, contacts and the Drive file list into the personal cloud (google-automation cache sync).

Being offline is normal for a laptop, so it is not a failure. A failure that lasts is told once a day,
not every five minutes.
"""
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request

HELPER = Path.home() / "repos/skamensky/personal-gcp/scripts/personal-secrets.py"
FAILING = Path.home() / ".local/state/google-cache/failing.json"
PATIENCE = 30 * 60
REPEAT = 24 * 60 * 60


def online():
    try:
        with urllib.request.urlopen("https://www.google.com/generate_204", timeout=10) as answer:
            return answer.status == 204  # a hotel's sign-in page answers 200
    except (urllib.error.URLError, OSError):
        return False


def alert_due(state, now):
    """Whether to tell the person, after adding this failure to the state."""
    state["count"] = state.get("count", 0) + 1
    state.setdefault("since", now)
    # Counting too: a night asleep between two failures is not a night of failing.
    if state["count"] < 5 or now - state["since"] < PATIENCE or now - state.get("told", 0) < REPEAT:
        return False
    state["told"] = now
    return True


def main(account):
    if not online():
        print("Offline; the next run catches up.")
        return 0
    code = subprocess.call([sys.executable, str(HELPER), "google", "--account", account, "--", "cache", "sync", "--account", account])
    if code == 0:
        FAILING.unlink(missing_ok=True)
        return 0
    if not online():
        print("The connection went away; the next run goes on from here.")
        return 0
    state = json.loads(FAILING.read_text()) if FAILING.exists() else {}
    due = alert_due(state, time.time())
    FAILING.parent.mkdir(parents=True, exist_ok=True)
    FAILING.write_text(json.dumps(state))
    if due:
        since = time.strftime("%d %b %H:%M", time.localtime(state["since"]))
        subprocess.run(["notify-send", "-a", "google-cache", "-i", "dialog-warning", "The copy of Gmail, contacts and Drive is not syncing",
                        f"Failing since {since}. See: journalctl --user -u google-cache"], check=False)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
