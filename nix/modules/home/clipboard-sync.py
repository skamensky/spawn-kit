"""The clipboard shared with the phone, through the personal Supabase project.

A copy is a row of app.clipboard_items. serve holds a Realtime socket subscribed
to inserts there; when the phone adds one it calls take_clipboard, which returns
and deletes everything the phone copied, and hands the newest to CopyQ. Every
connect takes first, so what was copied while the laptop was off arrives at once.

push (which CopyQ runs on each copy) queues stdin in an outbox and pokes serve,
which sends it; nothing is lost while offline. CopyQ reports the copy serve
makes too, and some copies twice, so push skips text serve just received and
text it queued a moment ago (by hash; CopyQ's monitor never sees custom formats,
so a marker cannot do this). status prints the daemon's state
as JSON. No Tailscale: everything goes over HTTPS to Supabase.

Every copy that passes through, from either device, is also kept for good in
app.clipboard_history, with the pictures the phone copied. history lists or
searches it as JSON and copy puts one of its entries back on the clipboard. Both
ask serve over its socket, which already holds a session, and sign in themselves
when it is not running.

import adds what CopyQ already holds to that history: the copies made before the
history existed, or while serve was not installed. A clip's id comes from its
text, so importing again adds nothing.
"""
import argparse
import hashlib
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import websockets

URL = "https://hektjzqidoxtmlqocqbo.supabase.co"
# The project's publishable key, the same one the phone app is built with; not a secret.
KEY = "sb_publishable_BufW7Fl1SqNo5OvJCe5S9A_WYHXUfWd"
ORIGIN = "laptop"
MAX_CHARS = 1_048_576
TOPIC = "realtime:clipboard"
HELPER = Path.home() / "repos/skamensky/personal-gcp/scripts/personal-secrets.py"
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "spawnkit-clipboard"
OUTBOX = STATE / "outbox"
STATUS = STATE / "status.json"
RECENT = STATE / "recent.json"
REPEAT_SECONDS = 5
ECHO_SECONDS = 60
SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "spawnkit-clipboard.sock"


def log(message):
    print(message, file=sys.stderr, flush=True)


class Session:
    """The owner's Supabase session: a password sign-in with the central credentials, then refreshes."""

    def __init__(self):
        self.access = None
        self.refresh = None
        self.expires = 0.0

    def _token(self, grant, body):
        request = urllib.request.Request(
            f"{URL}/auth/v1/token?grant_type={grant}", json.dumps(body).encode(),
            {"apikey": KEY, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            answer = json.load(response)
        self.access = answer["access_token"]
        self.refresh = answer["refresh_token"]
        self.expires = time.time() + answer.get("expires_in", 3600)

    def _sign_in(self):
        with tempfile.TemporaryDirectory(prefix="spawnkit-clipboard-") as folder:
            path = Path(folder) / "owner.json"
            subprocess.run(
                [sys.executable, str(HELPER), "get", "/supabase/personal_cloud/owner_auth", "--output", str(path)],
                check=True, capture_output=True,
            )
            owner = json.loads(path.read_text())
        self._token("password", {"email": owner["email"], "password": owner["password"]})

    def token(self):
        """A valid access token, refreshed a few minutes before it expires."""
        if self.access and time.time() < self.expires - 300:
            return self.access
        if self.refresh:
            try:
                self._token("refresh_token", {"refresh_token": self.refresh})
                return self.access
            except (urllib.error.URLError, KeyError, ValueError) as error:
                log(f"Refreshing the session failed ({error}); signing in again.")
        self._sign_in()
        return self.access


def rest(session, path, body=None):
    """Posts body to the app schema, or reads path when there is no body."""
    request = urllib.request.Request(
        f"{URL}/rest/v1/{path}", None if body is None else json.dumps(body).encode(),
        {
            "apikey": KEY,
            "Authorization": f"Bearer {session.token()}",
            "Content-Type": "application/json",
            "Accept-Profile": "app",
            "Content-Profile": "app",
            "Prefer": "return=minimal",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode()


FIELDS = "clip_id,origin,kind,content,image_path,mime,source_app,copied_at"
ID = "0123456789abcdef-"


def quote(value):
    return urllib.parse.quote(value, safe="")


def history_path(query, limit, origin, before):
    """The request for the newest copies, optionally those holding query, from one device, or older than a time."""
    path = f"clipboard_history?select={FIELDS}&order=copied_at.desc,id.desc&limit={max(1, min(int(limit), 1000))}"
    if query:
        # The user's own % and _ are literal; * is theirs to mean anything.
        literal = "".join("\\" + c if c in "\\%_" else c for c in query)
        path += "&content=ilike." + quote("*" + literal + "*")
    if origin:
        path += "&origin=eq." + quote(origin)
    if before:
        path += "&copied_at=lt." + quote(before)
    return path


def history(session, query=None, limit=50, origin=None, before=None):
    return json.loads(rest(session, history_path(query, limit, origin, before)))


def entry(session, clip_id):
    """One copy by its id, with a picture's bytes fetched from storage. None when there is no such copy."""
    if not clip_id or any(c not in ID for c in clip_id.lower()):
        return None
    rows = json.loads(rest(session, f"clipboard_history?select={FIELDS}&clip_id=eq.{clip_id.lower()}&limit=1"))
    if not rows:
        return None
    row = rows[0]
    if row["kind"] == "image":
        request = urllib.request.Request(
            f"{URL}/storage/v1/object/authenticated/keyboard-media/" + urllib.parse.quote(row["image_path"]),
            headers={"apikey": KEY, "Authorization": f"Bearer {session.token()}"},
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            row["bytes"] = response.read()
    return row


def to_clipboard(row):
    """Hands a copy to CopyQ: a picture as its own type, anything else as text."""
    if row["kind"] == "image":
        command, data = ["copyq", "copy", row.get("mime") or "image/png", "-"], row["bytes"]
    else:
        command, data = ["copyq", "copy", "-"], row["content"].encode()
    subprocess.run(command, input=data, stdout=subprocess.DEVNULL, check=True)


def answer(session, request):
    """What history and copy ask for, whoever holds the session."""
    if request["op"] == "history":
        return {"clips": history(session, request.get("query"), request.get("limit", 50), request.get("origin"), request.get("before"))}
    if request["op"] == "copy":
        row = entry(session, request["clip_id"])
        if row is None:
            return {"copied": False}
        to_clipboard(row)
        return {"copied": True, "kind": row["kind"]}
    raise ValueError("unknown request")


def ask(request):
    """serve's answer to request, or None when serve is not running."""
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(90)
            client.connect(str(SOCKET))
            client.sendall(json.dumps(request).encode() + b"\n")
            with client.makefile("rb") as file:
                line = file.readline()
    except OSError:
        return None
    return json.loads(line) if line else None


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def recent():
    try:
        return json.loads(RECENT.read_text())
    except (OSError, ValueError):
        return {"received": [], "pushed": None, "pushed_at": 0}


def remember(**changes):
    state = recent() | changes
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    part = RECENT.with_suffix(f".{os.getpid()}.part")
    part.write_text(json.dumps(state))
    part.replace(RECENT)


def waiting():
    return sorted(OUTBOX.glob("*.txt")) if OUTBOX.is_dir() else []


class Daemon:
    def __init__(self):
        self.session = Session()
        self.status = {"state": "connecting", "received_at": None, "sent_at": None}
        self.flushing = asyncio.Lock()
        if STATUS.exists():
            try:
                old = json.loads(STATUS.read_text())
                self.status.update({k: old.get(k) for k in ("received_at", "sent_at")})
            except ValueError:
                pass

    def save(self, **changes):
        self.status.update(changes)
        STATE.mkdir(parents=True, exist_ok=True)
        part = STATUS.with_suffix(".part")
        part.write_text(json.dumps(self.status))
        part.replace(STATUS)

    async def take(self):
        items = json.loads(await asyncio.to_thread(rest, self.session, "rpc/take_clipboard", {"p_device": ORIGIN}))
        if not items:
            return
        newest = items[-1]["content"]
        # Remembered first, so push recognises the copy CopyQ is about to report.
        now = time.time()
        kept = [entry for entry in recent()["received"] if now - entry[1] < ECHO_SECONDS]
        remember(received=kept + [[digest(item["content"]), now] for item in items])
        process = await asyncio.create_subprocess_exec(
            "copyq", "copy", "-",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL,
        )
        await process.communicate(newest.encode())
        log(f"Took {len(items)} copied items from the phone.")
        self.save(received_at=time.time())

    async def flush(self):
        """Sends the outbox oldest first; whatever fails stays for the next try."""
        async with self.flushing:
            for path in waiting():
                text = path.read_text()
                try:
                    await asyncio.to_thread(rest, self.session, "clipboard_items", {"origin": ORIGIN, "content": text})
                except (urllib.error.URLError, OSError) as error:
                    log(f"Could not send the clipboard yet: {error}")
                    return
                path.unlink()
                self.save(sent_at=time.time())

    async def request(self, reader, writer):
        """One JSON line in, one out: flush from push, or what history and copy ask for."""
        try:
            request = json.loads(await reader.readline())
            if request.get("op") == "flush":
                asyncio.create_task(self.flush())
                reply = {}
            else:
                reply = await asyncio.to_thread(answer, self.session, request)
        except (ValueError, KeyError, TypeError, OSError, urllib.error.URLError, subprocess.CalledProcessError) as error:
            reply = {"error": type(error).__name__}
        try:
            writer.write(json.dumps(reply).encode() + b"\n")
            await writer.drain()
        except OSError:
            pass
        writer.close()

    async def realtime(self):
        backoff = 2
        while True:
            try:
                await self.connect()
                backoff = 2
            except (OSError, websockets.WebSocketException, urllib.error.URLError, subprocess.CalledProcessError) as error:
                log(f"The clipboard connection dropped: {error}")
            self.save(state="waiting")
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 300)

    async def connect(self):
        token = await asyncio.to_thread(self.session.token)
        ws_url = URL.replace("https://", "wss://") + f"/realtime/v1/websocket?apikey={KEY}&vsn=1.0.0"
        async with websockets.connect(ws_url, ping_interval=None, max_size=None, open_timeout=20) as ws:
            ref = 0

            async def send(topic, event, payload):
                nonlocal ref
                ref += 1
                await ws.send(json.dumps({"topic": topic, "event": event, "payload": payload, "ref": str(ref)}))

            change = {"event": "INSERT", "schema": "app", "table": "clipboard_items"}
            await send(TOPIC, "phx_join", {"config": {"broadcast": {"self": False}, "presence": {"key": ""}, "postgres_changes": [change]}, "access_token": token})

            async def heartbeat():
                sent = token
                while True:
                    await asyncio.sleep(25)
                    await send("phoenix", "heartbeat", {})
                    fresh = await asyncio.to_thread(self.session.token)
                    if fresh != sent:
                        sent = fresh
                        await send(TOPIC, "access_token", {"access_token": fresh})

            beat = asyncio.create_task(heartbeat())
            try:
                async for raw in ws:
                    message = json.loads(raw)
                    if message.get("topic") != TOPIC:
                        continue
                    payload = message.get("payload") or {}
                    event = message.get("event")
                    if event == "phx_reply":
                        if payload.get("status") != "ok":
                            raise OSError("Realtime refused the clipboard channel")
                        if "postgres_changes" in (payload.get("response") or {}):
                            self.save(state="connected")
                            await self.take()
                            asyncio.create_task(self.flush())
                    elif event == "postgres_changes":
                        if payload.get("data", {}).get("record", {}).get("origin") != ORIGIN:
                            await self.take()
                    elif event in ("phx_error", "phx_close"):
                        raise OSError(f"Realtime sent {event}")
            finally:
                beat.cancel()

    async def retry_outbox(self):
        while True:
            await asyncio.sleep(60)
            if waiting():
                await self.flush()


async def serve(_args):
    daemon = Daemon()
    daemon.save(state="connecting")
    SOCKET.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(daemon.request, path=str(SOCKET), limit=1 << 16)
    os.chmod(SOCKET, 0o600)
    async with server:
        await asyncio.gather(daemon.realtime(), daemon.retry_outbox())


def push(_args):
    text = sys.stdin.buffer.read().decode("utf-8", "replace")
    if not text.strip() or len(text) > MAX_CHARS:
        print(json.dumps({"queued": False}))
        return
    seen = recent()
    hashed = digest(text)
    now = time.time()
    echo = any(entry[0] == hashed and now - entry[1] < ECHO_SECONDS for entry in seen["received"])
    if echo or (hashed == seen["pushed"] and now - seen["pushed_at"] < REPEAT_SECONDS):
        print(json.dumps({"queued": False}))
        return
    remember(pushed=hashed, pushed_at=now)
    OUTBOX.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = f"{time.time_ns():020d}-{uuid.uuid4()}"
    part = OUTBOX / f"{name}.part"
    part.write_text(text)
    part.replace(OUTBOX / f"{name}.txt")
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(1)
            client.connect(str(SOCKET))
            client.sendall(b'{"op": "flush"}\n')
    except OSError:
        pass  # serve is not running; it sends the outbox when it starts.
    print(json.dumps({"queued": True}))


def asked(request):
    """The answer from serve, or from a session of this command's own when serve is not running."""
    reply = ask(request)
    if reply is None:
        try:
            reply = answer(Session(), request)
        except (OSError, urllib.error.URLError, subprocess.CalledProcessError) as error:
            reply = {"error": type(error).__name__}
    if "error" in reply:
        print(json.dumps(reply))
        sys.exit(1)
    return reply


def show_history(args):
    request = {"op": "history", "query": args.query, "limit": args.limit, "origin": args.origin, "before": args.before}
    print(json.dumps(asked(request)["clips"], ensure_ascii=False))


def copy(args):
    reply = asked({"op": "copy", "clip_id": args.clip_id})
    print(json.dumps(reply))
    if not reply["copied"]:
        sys.exit(1)


# What import reads: the text of every item CopyQ holds, newest first, without the ones it hides
# and the secrets password managers mark.
COPYQ_TEXTS = """
var texts = []
for (var row = 0; row < size(); row++) {
    var item = getItem(row)
    if (str(item['application/x-copyq-hidden']) === '1') continue
    if (str(item['x-kde-passwordManagerHint']) === 'secret') continue
    var text = item['text/plain']
    if (text && text.length) texts.push(str(text))
}
JSON.stringify(texts)
"""
IMPORT_NAMESPACE = uuid.UUID("6f0b6a43-6e0e-4c55-9d0c-2f6f3f3b7a11")
IMPORT_ROWS = 200
IMPORT_CHARS = 1_500_000


def import_clips(texts, now):
    """The history rows for CopyQ's texts, newest first. CopyQ keeps no copy times, so each is a second older than the one above it."""
    clips, seen = [], set()
    for text in texts:
        hashed = digest(text)
        if not text.strip() or len(text) > MAX_CHARS or hashed in seen:
            continue
        seen.add(hashed)
        copied = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - len(clips)))
        clips.append({"clip_id": str(uuid.uuid5(IMPORT_NAMESPACE, hashed)), "kind": "text", "content": text, "copied_at": copied})
    return clips


def import_history(_args):
    found = subprocess.run(["copyq", "eval", "--", COPYQ_TEXTS], capture_output=True, text=True, check=True).stdout
    clips = import_clips(json.loads(found), time.time())
    session = Session()
    batch, chars, sent = [], 0, 0
    for clip in clips + [None]:
        if batch and (clip is None or len(batch) == IMPORT_ROWS or chars + len(clip["content"]) > IMPORT_CHARS):
            rest(session, "rpc/ingest_clipboard_history", {"p_origin": ORIGIN, "p_clips": batch})
            sent += len(batch)
            batch, chars = [], 0
        if clip is not None:
            batch.append(clip)
            chars += len(clip["content"])
    print(json.dumps({"imported": sent}))


def status(_args):
    try:
        state = json.loads(STATUS.read_text())
    except (OSError, ValueError):
        state = {"state": "stopped", "received_at": None, "sent_at": None}
    running = subprocess.run(["systemctl", "--user", "is-active", "--quiet", "spawnkit-clipboard"]).returncode == 0
    if not running:
        state["state"] = "stopped"
    state["waiting"] = len(waiting())
    print(json.dumps(state))


def main():
    parser = argparse.ArgumentParser(prog="spawnkit-clipboard", description=__doc__)
    commands = parser.add_subparsers(required=True)
    commands.add_parser("serve", help="hold the Realtime connection and feed CopyQ").set_defaults(run=lambda a: asyncio.run(serve(a)))
    commands.add_parser("push", help="send stdin to the phone").set_defaults(run=push)
    commands.add_parser("status", help="print the daemon's state as JSON").set_defaults(run=status)
    past = commands.add_parser("history", help="list or search every past copy from both devices, newest first, as JSON")
    past.add_argument("query", nargs="?", help="text the copy holds; * stands for anything")
    past.add_argument("--limit", type=int, default=50)
    past.add_argument("--origin", choices=["phone", ORIGIN], help="only copies made on this device")
    past.add_argument("--before", help="only copies older than this time (ISO 8601)")
    past.set_defaults(run=show_history)
    again = commands.add_parser("copy", help="put a past copy back on the clipboard")
    again.add_argument("clip_id", help="the clip_id history printed")
    again.set_defaults(run=copy)
    commands.add_parser("import", help="add what CopyQ already holds to the history; safe to repeat").set_defaults(run=import_history)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
