"""spawnkit-keyboard: drive the Personal Cloud keyboard on the phone from this machine.

The keyboard listens on the phone itself (127.0.0.1) and speaks one JSON object per line.
This reaches it through SSH (`ssh -W`, so the phone needs no extra tools) and presents the
pairing token that the keyboard's settings show. Every subcommand prints the keyboard's JSON
answer and exits 1 when the answer is not ok.
"""
import argparse
import json
import os
import pathlib
import re
import subprocess
import sys

STATE = pathlib.Path(os.environ.get("XDG_STATE_HOME", pathlib.Path.home() / ".local/state")) / "spawnkit/keyboard-remote.json"
TOKEN = re.compile(r"[0-9a-f]{48}")


def load():
    try:
        return json.loads(STATE.read_text())
    except FileNotFoundError:
        sys.exit("Not paired. Copy the pairing token in the keyboard's settings, then run: spawnkit-keyboard pair")


def save(state):
    STATE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(STATE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as out:
        json.dump(state, out)
    os.chmod(STATE, 0o600)


def ask(state, requests):
    """Sends the requests over one connection and returns the answers, one per request."""
    lines = "".join(json.dumps({**request, "token": state["token"]}, ensure_ascii=False) + "\n" for request in requests)
    command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-W", f"127.0.0.1:{state['port']}", state["host"]]
    try:
        done = subprocess.run(command, input=lines.encode(), capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        sys.exit("The phone did not answer in time.")
    answers = [json.loads(line) for line in done.stdout.decode().splitlines() if line.strip()]
    if not answers:
        reason = done.stderr.decode(errors="replace").strip().splitlines()[-1:] or ["no answer"]
        sys.exit(f"The keyboard could not be reached ({reason[0]}). Is remote input on and the keyboard the phone's current one?")
    return answers


def show(answers):
    answer = answers[-1]
    print(json.dumps(answer, ensure_ascii=False, indent=2))
    sys.exit(0 if all(each.get("ok") for each in answers) else 1)


def pair(arguments):
    if arguments.token_stdin or not sys.stdin.isatty():
        token = sys.stdin.read().strip()
    else:
        token = subprocess.run(["copyq", "clipboard"], capture_output=True, text=True).stdout.strip()
    if not TOKEN.fullmatch(token):
        sys.exit("No pairing token found. Tap Copy beside Pairing token in the keyboard's settings (it arrives in this clipboard), or pipe it in with --token-stdin.")
    state = {"token": token, "host": arguments.host, "port": arguments.port}
    answers = ask(state, [{"op": "status"}])
    if not answers[0].get("ok"):
        print(json.dumps(answers[0]))
        sys.exit("The keyboard refused the token.")
    save(state)
    print(json.dumps({"ok": True, "paired": arguments.host, "port": arguments.port}))


def text_of(value):
    return sys.stdin.read() if value == "-" else value


def main():
    parser = argparse.ArgumentParser(prog="spawnkit-keyboard", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    pairing = commands.add_parser("pair", help="store the pairing token (from the clipboard, or stdin)")
    pairing.add_argument("--host", default="phone", help="SSH host of the phone")
    pairing.add_argument("--port", type=int, default=8765)
    pairing.add_argument("--token-stdin", action="store_true")
    commands.add_parser("status", help="whether the keyboard is up, the app in front and the language")
    typing = commands.add_parser("type", help="type text into the focused field ('-' reads stdin)")
    typing.add_argument("text")
    key = commands.add_parser("key", help="send keys or combos: enter, ctrl+c, ctrl+shift+left, f5")
    key.add_argument("keys", nargs="+")
    key.add_argument("--repeat", type=int, default=1)
    commands.add_parser("read", help="the focused field's text and selection")
    select = commands.add_parser("select", help="move the cursor or select a range")
    select.add_argument("start", type=int)
    select.add_argument("end", type=int, nargs="?")
    replace = commands.add_parser("replace", help="put text in place of a range of the field ('-' reads stdin)")
    replace.add_argument("start", type=int)
    replace.add_argument("end", type=int)
    replace.add_argument("text")
    language = commands.add_parser("language", help="show or switch the typing language")
    language.add_argument("to", nargs="?", choices=["en", "he"])
    clips = commands.add_parser("clips", help="search the phone's clipboard history (latest first without a query)")
    clips.add_argument("query", nargs="?", default="")
    clips.add_argument("--limit", type=int, default=20)
    clip = commands.add_parser("clip", help="one clip with its whole text")
    clip.add_argument("id", type=int)
    paste = commands.add_parser("paste", help="type a text clip into the focused field")
    paste.add_argument("id", type=int)
    arguments = parser.parse_args()

    if arguments.command == "pair":
        return pair(arguments)
    state = load()
    if arguments.command == "status":
        requests = [{"op": "status"}]
    elif arguments.command == "type":
        requests = [{"op": "type", "text": text_of(arguments.text)}]
    elif arguments.command == "key":
        requests = [{"op": "key", "key": each, "repeat": arguments.repeat} for each in arguments.keys]
    elif arguments.command == "read":
        requests = [{"op": "read"}]
    elif arguments.command == "select":
        requests = [{"op": "select", "start": arguments.start, "end": arguments.start if arguments.end is None else arguments.end}]
    elif arguments.command == "replace":
        requests = [{"op": "replace", "start": arguments.start, "end": arguments.end, "text": text_of(arguments.text)}]
    elif arguments.command == "language":
        requests = [{"op": "language", "to": arguments.to or ""}]
    elif arguments.command == "clips":
        requests = [{"op": "clips", "query": arguments.query, "limit": arguments.limit}]
    else:
        requests = [{"op": arguments.command, "id": arguments.id}]
    show(ask(state, requests))


if __name__ == "__main__":
    main()
