"""spawnkit-passwords: a password picker for the desktop, fed from the personal-secrets bundle.

sync                    pull the bundle, keep its logins and keys in the Secret Service keyring and
                        tell the picker; prints {"entries": N, "changed": bool} as JSON
search [QUERY] [--context TEXT] [--limit N]
                        print the ranked matches for QUERY as JSON (never the secrets themselves)
icons [--retry]         fetch each site's own icon into the cache (with --retry, also the sites
                        that had none); prints what it fetched, the sites without one and the
                        entries no site is known for, as JSON. sync runs it after every pull.
show                    open the picker (the wrapper sends this straight over D-Bus)
serve                   run the picker: a resident window that opens in a frame on Ctrl+Alt+P
                        (a shortcut its KWin script registers)

Nothing waits on the network: the picker reads the index from the keyring once, holds it in
memory and redraws on each keystroke; sync runs on a timer and swaps the index in when it lands.
Secrets never touch the disk outside the keyring (gnome-keyring, encrypted with the login
password), never reach stdout, and go to the clipboard marked as a password, so CopyQ keeps
them out of its history.

A second card beside the list shows every field of the highlighted entry and follows the
highlight (secrets masked until Ctrl+R); Tab moves into it, where Enter types the chosen field
and Ctrl+C copies it.

Enter types the pick into the field you were in: the picker hides, focus returns to that window,
spawnkit-paste presses Ctrl+V there (Ctrl+Shift+V in a terminal), and PASTE_SECONDS later the
clipboard holds what it held before. Pasting rather than typing keystrokes is right under any
keyboard layout (Hebrew included) and for any character. Ctrl+C only copies; that copy is cleared
after CLEAR_SECONDS. The picker has no focus by then, so wl-copy (Wayland's data-control
protocol) restores and clears the clipboard rather than Qt.

Each entry shows its site's icon: the one the site declares in its page (apple-touch-icon, then
the largest icon link or manifest icon, then /favicon.ico), fetched straight from the site with
a browser's TLS fingerprint (curl-impersonate), and kept as a 64 px PNG under ICONS. Only for a
site that is gone or still refuses does the Wayback Machine get asked, and only for its
registrable domain. Entries without a URL (API keys, bank
records) find their site by name in SITES. The picker draws the monogram until an icon exists.

An entry is every object in the bundle with a password (Chrome's /logins, /banks, ...) and every
token, key or password that stands alone (/github/GITHUB_TOKEN). The search reads intent:
- each word typed must match the site, the account or the path, ranked exact > prefix > inside a
  word > one typo > letters in order, and "gh" finds github through its initials;
- the site counts most: amazon.com's records answer "amazon", not "com" or "www";
- what you picked after typing this query (or any query it extends) comes first, and frequent,
  recent picks rank higher;
- the window you came from steers the order: a browser tab titled "Sign in - Amazon" puts the
  Amazon logins on top before you type anything.
"""
import argparse
import gzip
import html.parser
import hashlib
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

NAME = "tech.shmuel.passwords"
PATH = "/passwords"
APP_ID = "spawnkit-passwords"
HELPER = Path.home() / "repos/skamensky/personal-gcp/scripts/personal-secrets.py"
KEYRING_ATTRS = {"application": APP_ID, "kind": "index"}
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "spawnkit/passwords.json"
QML = Path(os.environ.get("SPAWNKIT_PASSWORDS_QML", Path(__file__).with_name("passwords.qml")))
ICONS = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / APP_ID / "icons"
ICON_SIZE = 64
ICON_RETRY_DAYS = 7  # a site without a usable icon is asked again after this long
ICON_TIMEOUT = 12
CLEAR_SECONDS = 30
PASTE_SECONDS = 1.5
# The previous window has keyboard focus again this long after the picker hides.
REFOCUS_MS = 220
LIMIT = 40
HALF_LIFE_DAYS = 21

# Leaves that are a credential on their own, outside a record with a password.
LONE_SECRET = re.compile(r"(token|api_?key|secret|password|passphrase)$", re.I)
# Fields the details view masks until Ctrl+R.
SECRET_FIELD = re.compile(r"pass|pin|cvv|cvc|secret|token|key|answer|otp|ssn|account.?num|routing|card", re.I)
# Top-level groups that only sort records; a record's name is what follows them.
CATEGORIES = {"logins", "banks", "identity", "hosting"}
# Rotating OAuth state, not something a person pastes.
SKIP_PATHS = ("/google/accounts/",)
SKIP_LEAVES = {"access_token", "refresh_token", "token_type", "id_token"}
# Host labels that say nothing about which site it is.
NOISE = {"www", "www2", "m", "login", "logins", "signin", "sign", "auth", "sso", "account", "accounts",
         "secure", "my", "app", "apps", "portal", "online", "web", "id", "idp", "home",
         "com", "net", "org", "io", "co", "il", "uk", "us", "de", "fr", "me", "ai", "app", "dev", "gov",
         "edu", "info", "biz", "tv", "cloud", "site", "xyz", "ac", "ca", "au", "in", "eu"}
# Browser and app chrome in window titles.
TITLE_NOISE = NOISE | {"google", "chrome", "chromium", "mozilla", "firefox", "brave", "edge", "microsoft",
                       "sign", "in", "to", "log", "the", "your", "and", "of", "for", "new", "tab", "page",
                       "welcome", "password", "username", "email", "dashboard", "settings"}
# What people call a site when its records say something else.
ALIASES = {
    "google": ["gmail", "youtube", "gcp", "drive"],
    "amazon": ["aws", "prime"],
    "microsoft": ["outlook", "office", "azure", "live", "hotmail", "msft"],
    "live": ["outlook", "hotmail", "microsoft"],
    "facebook": ["fb", "meta", "instagram"],
    "github": ["gh", "git"],
    "linkedin": ["li"],
    "paypal": ["pp"],
    "wellsfargo": ["wells"],
    "wells": ["wellsfargo"],
    "schwab": ["charles"],
    "americanexpress": ["amex"],
    "amex": ["americanexpress"],
    "israel_tax_authority": ["mas", "misim", "tax"],
    "gov": ["misim"],
}


# The site of an entry that has no URL, by the name of a path segment or a word in one, deepest
# segment first: /hosting/FLY_API_TOKEN -> fly.io, /polymarket/grafana/... -> grafana.com.
# TODO: sweep again as the bundle grows: `spawnkit-passwords icons` lists the entries with no
# known site under "unmapped" and the sites that gave no icon under "failed".
SITES = {
    "airtable": "airtable.com",
    "android": "android.com",
    "amex": "americanexpress.com",
    "americanexpress": "americanexpress.com",
    "chase": "chase.com",
    "discount": "discountbank.co.il",
    "fileright": "fileright.com",
    "idme": "id.me",
    "israel_tax_authority": "gov.il",
    "schwab": "schwab.com",
    "wells": "wellsfargo.com",
    "wellsfargo": "wellsfargo.com",
    "wise": "wise.com",
    "github": "github.com",
    "google": "google.com",
    "fly": "fly.io",
    "namecheap": "namecheap.com",
    "vercel": "vercel.com",
    "jam": "jam.dev",
    "linear": "linear.app",
    "notion": "notion.so",
    "openai": "openai.com",
    "opensky": "opensky-network.org",
    "polymarket": "polymarket.com",
    "grafana": "grafana.com",
    "supabase": "supabase.com",
    "tailscale": "tailscale.com",
}
# Android logins (android://...@com.netflix.mediaclient) name an app; its reversed package is
# its site (netflix.com) except for these.
APPS = {
    "com.ichi2.anki": "ankiweb.net",
    "com.eco.global.app": "ecovacs.com",
    "com.usm.catanuniverse": "catanuniverse.com",
    "com.pcentra.ravkavonlinemobile": "ravkavonline.co.il",
    "il.co.inmanage.aroma": "aroma.co.il",
    "com.android.chrome": "google.com",
    "com.tplink.iot": "tp-link.com",
    "arbox.app.com": "arboxapp.com",
}


def fold(text):
    """Lower case without accents; Hebrew letters stay."""
    return "".join(c for c in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(c)).lower()


def words(text):
    return [w for w in re.split(r"[^0-9a-z֐-׿]+", fold(text)) if w]


def unescape(segment):
    return segment.replace("~1", "/").replace("~0", "~")


def host_of(url):
    try:
        return (urllib.parse.urlsplit(url if "://" in url else "https://" + url).hostname or "").lower()
    except ValueError:
        return ""


def site_label(host):
    """The label that names the site: accounts.google.com -> google, my.wellsfargo.com -> wellsfargo."""
    labels = [label for label in host.split(".") if label]
    meaningful = [label for label in labels if label not in NOISE and not label.isdigit()]
    return meaningful[-1] if meaningful else (labels[0] if labels else "")


def app_site(package):
    return APPS.get(package) or base_domain(".".join(reversed(package.split("."))))


def site_of(segments):
    for segment in reversed(segments):
        for name in [fold(segment)] + words(segment):
            if name in SITES:
                return SITES[name]
    return ""


# ---------------------------------------------------------------------------------------------
# The index: built at sync time from the bundle, the only shape the picker ever reads.

def entries_from(document):
    out = []

    def walk(value, path):
        if any(path.startswith(skip) for skip in SKIP_PATHS):
            return
        if isinstance(value, dict):
            if isinstance(value.get("password"), str) and value["password"]:
                out.append(record_entry(path, value))
                return
            for key, child in value.items():
                child_path = path + "/" + key.replace("~", "~0").replace("/", "~1")
                if isinstance(child, str) and child and key not in SKIP_LEAVES and LONE_SECRET.search(key):
                    out.append(lone_entry(child_path, key, child))
                elif isinstance(child, dict):
                    walk(child, child_path)

    walk(document, "")
    return out


def flat_fields(record, prefix=""):
    """Every scalar in a record as [label, value], nested objects as "outer / inner"."""
    out = []
    for key, value in record.items():
        label = f"{prefix}{key}"
        if isinstance(value, dict):
            out += flat_fields(value, label + " / ")
        elif isinstance(value, list):
            text = ", ".join(str(v) for v in value if not isinstance(v, (dict, list)))
            if text:
                out.append([label, text])
        elif value not in (None, ""):
            out.append([label, str(value)])
    return out


def record_entry(path, record):
    segments = [unescape(s) for s in path.strip("/").split("/")]
    url = str(record.get("url") or "")
    host = host_of(url) if url else ""
    username = str(record.get("username") or record.get("email") or "")
    service = segments[1] if segments[0] == "logins" and len(segments) > 1 else segments[-1]
    site = site_label(host) if host else fold(service)
    title = host.removeprefix("www.") if host else " ".join(segments[1:] if segments[0] in CATEGORIES else segments)
    title = title.replace("_", " ").replace("-", " ") if not host else title
    return {"id": path, "kind": "login", "title": title, "site": site, "host": host, "url": url,
            "username": username, "name": str(record.get("name") or ""), "group": segments[0],
            "path": segments, "password": record["password"], "note": str(record.get("note") or ""),
            "fields": flat_fields(record),
            "icon": app_site(host) if url.startswith("android://") else host or site_of(segments)}


def lone_entry(path, key, value):
    segments = [unescape(s) for s in path.strip("/").split("/")]
    owner = " ".join(segments[:-1]).replace("_", " ").replace("-", " ")
    return {"id": path, "kind": "key", "title": f"{owner} {key}".strip(), "site": segments[0], "host": "",
            "url": "", "username": "", "name": key, "group": segments[0], "path": segments,
            "password": value, "note": "", "fields": [[key, value]], "icon": site_of(segments)}


def keyring():
    """The Secret Service (gnome-keyring, unlocked at login) and a plain session on it; the
    session bus is local, so the secret needs no transport encryption."""
    import dbus
    bus = dbus.SessionBus()
    service = dbus.Interface(bus.get_object("org.freedesktop.secrets", "/org/freedesktop/secrets"),
                             "org.freedesktop.Secret.Service")
    _, session = service.OpenSession("plain", dbus.String("", variant_level=1))
    return dbus, bus, service, session


def keyring_read():
    dbus, bus, service, session = keyring()
    unlocked, _ = service.SearchItems(KEYRING_ATTRS)
    if not unlocked:
        return []
    item = dbus.Interface(bus.get_object("org.freedesktop.secrets", unlocked[0]), "org.freedesktop.Secret.Item")
    try:
        return json.loads(gzip.decompress(bytes(item.GetSecret(session)[2])))
    except (OSError, EOFError, ValueError):
        return []  # not written by this version: the next sync replaces it


def keyring_write(entries):
    dbus, bus, service, session = keyring()
    collection = dbus.Interface(bus.get_object("org.freedesktop.secrets", "/org/freedesktop/secrets/aliases/default"),
                                "org.freedesktop.Secret.Collection")
    properties = {"org.freedesktop.Secret.Item.Label": "spawnkit passwords",
                  "org.freedesktop.Secret.Item.Attributes": dbus.Dictionary(KEYRING_ATTRS, signature="ss")}
    data = gzip.compress(json.dumps(entries, separators=(",", ":")).encode(), mtime=0)
    secret = dbus.Struct((session, dbus.ByteArray(b""), dbus.ByteArray(data), "application/gzip"))
    collection.CreateItem(properties, secret, True)


def load_helper():
    spec = importlib.util.spec_from_file_location("personal_secrets", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sync():
    helper = load_helper()
    _, document = helper.Store().read()
    entries = sorted(entries_from(document), key=lambda e: e["id"])
    digest = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    changed = digest != hashlib.sha256(json.dumps(keyring_read(), sort_keys=True).encode()).hexdigest()
    if changed:
        keyring_write(entries)
    reload_picker()
    try:
        found = icons(entries)
    except Exception as exc:  # icons are decoration: a failed sweep never fails the sync
        found = {"error": str(exc)}
    if found.get("fetched"):
        reload_picker()
    return {"entries": len(entries), "changed": changed,
            "icons": {k: len(v) if isinstance(v, list) else v for k, v in found.items()}}


def reload_picker():
    # The picker, if it runs, swaps the new index and icons in; a sync never starts it.
    subprocess.run(["busctl", "--user", "--auto-start=no", "call", NAME, PATH, NAME, "Reload"],
                   capture_output=True)


# ---------------------------------------------------------------------------------------------
# Site icons: fetched from each site into ICONS, with index.json recording every site asked.

def fetchable(host):
    labels = host.split(".")
    return (len(labels) >= 2 and not labels[-1].isdigit() and ":" not in host
            and labels[-1] not in {"local", "internal", "lan", "home", "localhost", "test"}
            and not host.endswith(".ts.net"))


def base_domain(host):
    """my.wellsfargo.com -> wellsfargo.com, www.bank.co.il -> bank.co.il."""
    labels = host.split(".")
    keep = 3 if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in {"co", "com", "org", "gov", "ac", "net", "edu"} else 2
    return ".".join(labels[-keep:])


def icon_index():
    try:
        return json.loads((ICONS / "index.json").read_text())
    except (OSError, ValueError):
        return {}


def icon_urls():
    """site -> file URL of its icon, for the picker."""
    return {site: (ICONS / record["file"]).as_uri() for site, record in icon_index().items()
            if record.get("file") and (ICONS / record["file"]).exists()}


class IconLinks(html.parser.HTMLParser):
    """The icons a page declares, its web app manifest, and where it sends a browser on."""
    def __init__(self):
        super().__init__()
        self.links, self.logos, self.manifest, self.onward, self.base = [], [], None, None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "base" and a.get("href"):
            self.base = self.base or a["href"]
        # A page with no icon at all still shows its logo; it is the last thing tried.
        if tag == "img" and a.get("src") and "logo" in f"{a['src']} {a.get('alt', '')} {a.get('class', '')}".lower():
            self.logos.append(a["src"])
        if tag == "meta" and (a.get("http-equiv") or "").lower() == "refresh":
            found = re.search(r"url\s*=\s*['\"]?([^'\";]+)", a.get("content") or "", re.I)
            self.onward = self.onward or (found and found.group(1).strip())
        if tag != "link":
            return
        rel, href = (a.get("rel") or "").lower().split(), a.get("href")
        if not href or href.startswith("data:") or "mask-icon" in rel:
            return
        if "manifest" in rel:
            self.manifest = href
        elif {"icon", "apple-touch-icon", "apple-touch-icon-precomposed"} & set(rel):
            self.links.append((icon_size(a.get("sizes"), href, a.get("type"),
                                         any(r.startswith("apple-touch-icon") for r in rel)), href))


def icon_size(sizes, href, kind=None, touch=False):
    found = [int(n) for n in re.findall(r"(\d+)x\d+", sizes or "")]
    if href.split("?")[0].endswith(".svg") or "svg" in (kind or "") or "any" in (sizes or ""):
        return 256
    return max(found) if found else 180 if touch else 32


def curls():
    """The newest Chrome, then the newest Safari, that curl-impersonate imitates. Bot walls in
    front of many sites refuse Python's or curl's TLS handshake and let a browser's through, and
    a few that still refuse Chrome's let Safari's through."""
    tools = list(Path(os.environ.get("SPAWNKIT_CURL_IMPERSONATE", "/nonexistent")).iterdir())

    def newest(browser):
        found = [b for b in tools if re.fullmatch(rf"curl_{browser}\d+", b.name)]
        if not found:
            raise SystemExit("spawnkit-passwords: SPAWNKIT_CURL_IMPERSONATE names no curl-impersonate")
        return str(max(found, key=lambda b: int(b.name.removeprefix(f"curl_{browser}"))))
    return [newest("chrome"), newest("safari")]


CURL = threading.local()  # .path: the client fetch_icon is using


ARCHIVE_PACE = threading.Lock()


def http_get(url, limit, timeout=ICON_TIMEOUT):
    """(final URL, body). -k: an icon carries no credentials, and small sites often serve a
    certificate chain only a browser repairs."""
    if url.startswith(ARCHIVE):
        return archive_get(url, limit, timeout)
    return curl_get(url, limit, timeout)


def archive_get(url, limit, timeout):
    """The Wayback Machine refuses connections for minutes from a client that asks too fast, so
    its requests go one at a time, a few seconds apart, waiting out a refusal once."""
    with ARCHIVE_PACE:
        for wait in (60, None):
            time.sleep(4)
            try:
                return curl_get(url, limit, timeout)
            except ConnectionRefusedError:
                if wait is None:
                    raise
                time.sleep(wait)


def curl_get(url, limit, timeout):
    result = subprocess.run([CURL.path, "-sSLkf", "--max-redirs", "6", "-m", str(timeout), "--max-filesize", str(limit),
                             "-w", "%{stderr}%{url_effective}", url], capture_output=True)
    if result.returncode == 7:
        raise ConnectionRefusedError(url)
    if result.returncode:
        raise OSError(result.stderr.decode("utf-8", "replace").strip()[:200])
    return result.stderr.decode("utf-8", "replace").strip().splitlines()[-1], result.stdout[:limit]


def declared_icons(url, timeout=ICON_TIMEOUT, wrap=lambda u: u):
    """The icon URLs a page declares, best first, then its /favicon.ico. It follows a meta
    refresh or a script's literal location once, as a browser would; wrap maps each URL the page
    names to where it is fetched (an archive keeps them under its own prefix)."""
    final, page = http_get(url, 8_000_000, timeout)
    text = page.decode("utf-8", "replace")
    links = IconLinks()
    links.feed(text)
    onward = links.onward
    if not onward and not links.links:
        found = re.search(r"location(?:\.href)?\s*=\s*[\"']([^\"']+)[\"']", text)
        onward = found and found.group(1)
    if onward and not links.links and urllib.parse.urljoin(final, onward) != final:
        final, page = http_get(wrap(urllib.parse.urljoin(final, onward)), 8_000_000, timeout)
        links = IconLinks()
        links.feed(page.decode("utf-8", "replace"))
    final = urllib.parse.urljoin(final, links.base or "")
    found = [(size, wrap(urllib.parse.urljoin(final, href))) for size, href in links.links]
    if links.manifest:
        try:
            where = wrap(urllib.parse.urljoin(final, links.manifest))
            manifest = json.loads(http_get(where, 200_000, timeout)[1])
            found += [(icon_size(i.get("sizes"), i["src"], i.get("type")), wrap(urllib.parse.urljoin(where, i["src"])))
                      for i in manifest.get("icons", []) if i.get("src") and "monochrome" not in (i.get("purpose") or "")]
        except Exception:
            pass
    return ([u for _, u in sorted(found, key=lambda f: -f[0])] + [wrap(urllib.parse.urljoin(final, "/favicon.ico"))]
            + [wrap(urllib.parse.urljoin(final, src)) for src in links.logos[:2]])


def decode_icon(data):
    """The largest image in data (an .ico holds several), as a square ICON_SIZE QImage, or None."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
    from PySide6.QtGui import QImage, QImageReader, QPainter
    best = None
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.ReadOnly)
    # An SVG behind an XML prologue or a long comment escapes Qt's sniffing.
    reader = QImageReader(buffer, b"svg" if b"<svg" in data[:4096] and b"<html" not in data[:4096] else b"")
    if reader.format() == b"svg":
        reader.setScaledSize(QSize(ICON_SIZE, ICON_SIZE))
    for _ in range(max(1, reader.imageCount())):
        image = reader.read()
        if not image.isNull() and (best is None or image.width() > best.width()):
            best = image
        if not reader.jumpToNextImage():
            break
    if best is None or min(best.width(), best.height()) < 16:
        return None
    scaled = best.scaled(ICON_SIZE, ICON_SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    square = QImage(ICON_SIZE, ICON_SIZE, QImage.Format_ARGB32_Premultiplied)
    square.fill(Qt.transparent)
    painter = QPainter(square)
    painter.drawImage((ICON_SIZE - scaled.width()) // 2, (ICON_SIZE - scaled.height()) // 2, scaled)
    painter.end()
    return square


def save_icon(site, candidates, timeout=ICON_TIMEOUT):
    for url in dict.fromkeys(candidates):
        try:
            image = decode_icon(http_get(url, 2_000_000, timeout)[1])
        except Exception:
            continue
        if image is not None:
            name = re.sub(r"[^a-z0-9.-]", "_", site) + ".png"
            if image.save(str(ICONS / name), "PNG"):
                return name
    return None


def fetch_icon(site, client):
    """The best icon the site declares, from the site, its parent domain or that domain's www,
    then a successor: (file name, "site"), or (None, None)."""
    CURL.path = client
    base = base_domain(site)
    # A national government's services share its portal's icon (gov.il, gov.gr).
    portal = re.search(r"\.(gov\.[a-z]{2})$", base)
    successors = SUCCESSORS.get(base, []) + ([f"www.{portal.group(1)}"] if portal else [])
    for domain in dict.fromkeys([site, base, "www." + base, *successors]):
        if domain.startswith("https://"):
            name = save_icon(site, [domain])
            if name:
                return name, "site"
            continue
        try:
            candidates = declared_icons(f"https://{domain}/")
        except Exception:
            candidates = [f"https://{domain}/favicon.ico"]
        name = save_icon(site, candidates)
        if name:
            return name, "site"
    return None, None


# Domains whose own page has no icon left or walls off every client but a real browser: an app
# hosted on a platform shows the platform's, a retired site its successor's or parent's, and a
# walled one an image its owner (or Wikipedia) publishes, named by full URL.
SUCCESSORS = {
    "herokuapp.com": ["heroku.com"],
    "azurewebsites.net": ["azure.microsoft.com"],
    "play-with-docker.com": ["docker.com"],
    "studentloans.gov": ["studentaid.gov"],
    "gigya.com": ["sap.com"],
    "pivotaltracker.com": ["pivotal.io"],
    "tplink.com": ["tp-link.com"],
    "budibase.app": ["budibase.com"],
    "metabaseapp.com": ["metabase.com"],
    "mygreatlakes.org": ["nelnet.com"],
    "fireship.app": ["fireship.io"],
    "illacloud.com": ["illa.ai"],
    "car2go.co.il": ["gotoglobal.com"],
    "cartusvirtualresources.com": ["cartus.com"],
    "campaignercrm.com": ["campaigner.com"],
    "binance.com": ["https://bin.bnbstatic.com/static/images/common/favicon.ico"],
    "sunpass.com": ["https://upload.wikimedia.org/wikipedia/en/c/c8/SunPassLogo.png"],
}

ARCHIVE = "https://web.archive.org/web/2025id_/"


def archived_icon(site, client):
    """For a site that is gone or still walls off a browser-like client: the icon the Wayback
    Machine kept for its registrable domain. Only that domain goes to the archive, never a
    subdomain an account may have named."""
    CURL.path = client
    base = base_domain(site)

    def wrap(url):
        return url if url.startswith("https://web.archive.org/") else ARCHIVE + url

    try:
        candidates = declared_icons(ARCHIVE + f"https://{base}/", 25, wrap)
    except Exception:
        candidates = [ARCHIVE + f"https://{base}/favicon.ico"]
    name = save_icon(site, candidates[:4], 25)
    return (name, "archive") if name else (None, None)


def icons(entries=None, retry=False):
    clients = curls()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_LOGGING_RULES", "qt.gui.imageio=false")  # libpng's chatter on odd icons
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])  # noqa: F841 (image plugins)
    entries = keyring_read() if entries is None else entries
    sites = sorted({e["icon"] for e in entries if e.get("icon") and fetchable(e["icon"])})
    index = icon_index()
    now = time.time()

    def due(site):
        record = index.get(site)
        if record is None:
            return True
        if record.get("file"):
            return not (ICONS / record["file"]).exists()
        return retry or now - record.get("checked", 0) > ICON_RETRY_DAYS * 86400

    todo = [site for site in sites if due(site)]
    ICONS.mkdir(parents=True, exist_ok=True)
    # Each pass takes what the one before missed.
    for fetch, client, threads in [(fetch_icon, clients[0], 24), (fetch_icon, clients[1], 24),
                                   (archived_icon, clients[0], 1)]:
        missed = [site for site in todo if not index.get(site, {}).get("file") or index[site]["checked"] != now]
        with ThreadPoolExecutor(threads) as pool:
            for site, (name, source) in zip(missed, pool.map(lambda site: fetch(site, client), missed)):
                index[site] = {"file": name, "source": source, "checked": now}
    tmp = ICONS / "index.json.tmp"
    tmp.write_text(json.dumps(index, indent=1, sort_keys=True))
    tmp.replace(ICONS / "index.json")
    return {"sites": len(sites), "fetched": [s for s in todo if index[s]["file"]],
            "failed": sorted(s for s in sites if not index.get(s, {}).get("file")),
            "unmapped": sorted({e["title"] for e in entries if not e.get("icon")})}


# ---------------------------------------------------------------------------------------------
# Search.

class Index:
    def __init__(self, entries, state):
        self.entries = entries
        self.by_id = {e["id"]: e for e in entries}
        self.state = state
        self.fields = [self._fields(e) for e in entries]
        self.icons = icon_urls()

    @staticmethod
    def _fields(e):
        """(word, weight, is_site) for every word the entry answers to, best weight kept."""
        found = {}

        def add(ws, weight, site=False):
            for w in ws:
                if found.get(w, (0,))[0] < weight:
                    found[w] = (weight, site)

        site = fold(e["site"])
        add([site], 1.0, True)
        add(ALIASES.get(site, []), 0.85, True)
        labels = [x for x in e["host"].split(".") if x]
        add([x for x in labels if x not in NOISE], 0.9, True)
        add(words(e["title"]), 0.85)
        add(words(e["name"]), 0.8)
        for segment in e["path"]:
            add(words(segment), 0.6)
            add(ALIASES.get(fold(segment), []), 0.7)
        user = fold(e["username"])
        add([user], 0.75)
        add(words(user.split("@")[0]), 0.7)
        add(words(user.split("@")[1]) if "@" in user else [], 0.4)
        add(words(e["note"]), 0.3)
        add(labels, 0.25)
        joined = "".join(labels[:-1]) if len(labels) > 1 else ""
        add([joined] if joined else [], 0.5)
        return [(w, weight, is_site) for w, (weight, is_site) in found.items()]

    @staticmethod
    def match(token, word):
        if word == token:
            return 1.0
        if word.startswith(token):
            return 0.92 - 0.1 * (1 - len(token) / len(word))
        if len(token) >= 3 and token in word:
            return 0.62
        if len(token) >= 4 and typo(token, word[:len(token) + 1]):
            return 0.55
        if len(token) >= 2 and subsequence(token, word):
            return 0.3 * len(token) / len(word) + 0.2
        return 0.0

    def initials(self, token, fields):
        """gh -> github? No: initials of a multi-word title, ita -> israel tax authority."""
        letters = "".join(w[0] for w, _, _ in fields if w)
        return len(token) >= 2 and token in letters

    def search(self, query, context=(), limit=LIMIT):
        tokens = words(query)
        uses = self.state.get("uses", {})
        learned = learned_picks(self.state, fold(query).strip())
        now = time.time()
        scored = []
        for entry, fields in zip(self.entries, self.fields):
            score = 0.0
            for token in tokens:
                best = max((self.match(token, w) * weight for w, weight, _ in fields), default=0.0)
                if best == 0.0 and self.initials(token, fields):
                    best = 0.4
                if best == 0.0:
                    break
                score += best
            else:
                if tokens:
                    score /= len(tokens)
                score += 0.6 * learned.get(entry["id"], 0)
                score += 0.25 * frecency(uses.get(entry["id"], []), now)
                score += (0.5 if not tokens else 0.15) * context_match(context, fields)
                # A login over a lone token of the same site, a record of its own over a browser copy.
                score += 0.04 * (entry["kind"] == "login") + 0.02 * (entry["group"] != "logins")
                if not tokens and score == 0:
                    score = -1
                scored.append((score, entry))
        scored.sort(key=lambda pair: (-pair[0], pair[1]["title"], pair[1]["username"]))
        return [public(e, self.icons) for _, e in scored[:limit]]


def public(e, icons):
    where = "/" + "/".join(e["path"][:-1]) if e["kind"] == "key" else e["group"] if e["group"] in CATEGORIES - {"logins"} else ""
    subtitle = " · ".join(x for x in (e["username"], where) if x)
    return {"id": e["id"], "title": e["title"], "subtitle": subtitle, "kind": e["kind"],
            "username": e["username"], "url": e["url"], "monogram": (e["site"] or e["title"] or "?")[:1].upper(),
            "icon": icons.get(e.get("icon", ""), "")}


def typo(a, b):
    """Within one edit (substitution, insertion, deletion or swap) of b or b's prefix."""
    if abs(len(a) - len(b)) > 1:
        b = b[:len(a)]
    if a == b:
        return True
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long = (a, b) if len(a) < len(b) else (b, a)
    for i in range(len(long)):
        if long[:i] + long[i + 1:] == short:
            return True
    return False


def subsequence(token, word):
    if not word or token[0] != word[0]:
        return False
    it = iter(word)
    return all(ch in it for ch in token)


def frecency(stamps, now):
    return min(1.0, sum(math.pow(0.5, (now - t) / 86400 / HALF_LIFE_DAYS) for t in stamps) / 4)


def learned_picks(state, query):
    """Picks after this query or any it extends, so "amaz" remembers what "am" led to."""
    weights = {}
    if not query:
        return weights
    for q, picks in state.get("queries", {}).items():
        if query.startswith(q) or (len(query) >= 2 and q.startswith(query)):
            closeness = min(len(q), len(query)) / max(len(q), len(query))
            total = sum(picks.values())
            for entry_id, count in picks.items():
                weights[entry_id] = max(weights.get(entry_id, 0), closeness * count / total)
    return weights


def context_match(context, fields):
    if not context:
        return 0.0
    sites = {w for w, _, is_site in fields if is_site and len(w) >= 3}
    return 1.0 if sites & set(context) else 0.0


def context_words(caption, resource_class=""):
    found = [w for w in words(caption) + words(resource_class) if w not in TITLE_NOISE and len(w) >= 3]
    # "amazon.com" in a title is one word to words(); its site label is the useful part.
    for raw in re.findall(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", fold(caption)):
        found.append(site_label(raw))
    return found


def load_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def record_pick(state, entry_id, query):
    now = time.time()
    state.setdefault("uses", {}).setdefault(entry_id, []).append(now)
    state["uses"][entry_id] = state["uses"][entry_id][-20:]
    query = fold(query).strip()
    if query:
        picks = state.setdefault("queries", {}).setdefault(query, {})
        picks[entry_id] = picks.get(entry_id, 0) + 1
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(STATE)


# ---------------------------------------------------------------------------------------------
# The resident picker.

# KWin runs this for the whole session: it tells the picker which window is active, and it owns the
# global shortcut, so the shortcut works the moment the picker first starts (a shortcut on a
# launcher's .desktop action only takes effect after the next login).
SHORTCUT = "Ctrl+Alt+P"
CONTEXT_SCRIPT = """
function report(w) {
    if (!w || w.resourceClass === "spawnkit-passwords" || w.desktopFileName === "spawnkit-passwords")
        return;
    callDBus("tech.shmuel.passwords", "/passwords", "tech.shmuel.passwords", "Context",
             w.caption || "", w.resourceClass || "");
}
workspace.windowActivated.connect(report);
report(workspace.activeWindow);
registerShortcut("spawnkit-passwords", "Passwords: open the picker", "%s", function () {
    callDBus("tech.shmuel.passwords", "/passwords", "tech.shmuel.passwords", "Show");
});
""" % SHORTCUT


def serve():
    import dbus
    import dbus.service
    from dbus.mainloop.glib import DBusGMainLoop
    from PySide6.QtCore import QByteArray, QMimeData, QObject, QTimer, QUrl, Property, Signal, Slot
    from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon
    from PySide6.QtQml import QQmlApplicationEngine

    # Qt's event loop on Linux is GLib's, so dbus-python's GLib integration runs inside it.
    DBusGMainLoop(set_as_default=True)
    app = QGuiApplication(sys.argv[:1])
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName("Passwords")
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(QIcon.fromTheme("dialog-password"))
    app.setQuitOnLastWindowClosed(False)

    class Picker(QObject):
        """The window's backend. Keyring reads, indexing and ranking run on one worker thread,
        newest request first, so typing never waits; results come back as a queued signal."""
        shown = Signal()
        resultsChanged = Signal()
        statusChanged = Signal()
        delivered = Signal("QVariantList")
        reported = Signal(str)

        def __init__(self):
            super().__init__()
            self.state = load_state()
            self.index = Index([], self.state)
            self._results = []
            self._status = "Loading…"
            self.query = ""
            self.context = []
            self.copied = None
            self.clear_timer = QTimer(self, singleShot=True, interval=CLEAR_SECONDS * 1000)
            self.clear_timer.timeout.connect(lambda: self._clipboard(None))
            self.delivered.connect(self._deliver)
            self.reported.connect(self._report)
            self.jobs = {}
            self.wake = threading.Condition()
            threading.Thread(target=self._work, daemon=True).start()

        def _queue(self, kind, *args):
            with self.wake:
                self.jobs[kind] = args
                self.wake.notify()

        def _work(self):
            while True:
                with self.wake:
                    while not self.jobs:
                        self.wake.wait()
                    # A reload goes before the search that should see its entries.
                    kind = next(k for k in ("load", "remember", "search") if k in self.jobs)
                    args = self.jobs.pop(kind)
                try:
                    if kind == "load":
                        entries = keyring_read()
                        self.index = Index(entries, self.state)
                        self._queue("search", self.query, self.context)
                        self.reported.emit("" if entries else "Nothing synced yet: run spawnkit-passwords sync")
                    elif kind == "remember":
                        record_pick(self.state, *args)
                    else:
                        query, context = args
                        results = self.index.search(query, context)
                        if query == self.query:
                            self.delivered.emit(results)
                except Exception as exc:  # the picker outlives one failed read
                    self.reported.emit(f"Could not read the keyring: {exc}")

        def _deliver(self, results):
            self._results = results
            self.resultsChanged.emit()

        def _report(self, status):
            if status != self._status:
                self._status = status
                self.statusChanged.emit()

        def load(self):
            self._queue("load")

        @Property("QVariantList", notify=resultsChanged)
        def results(self):
            return self._results

        @Property(str, notify=statusChanged)
        def status(self):
            return self._status

        @Slot(str)
        def search(self, query):
            self.query = query
            self._queue("search", query, self.context)

        @Slot(str, result="QVariantList")
        def details(self, entry_id):
            """Every field of the entry for the details view, secrets included (they stay in
            this process); the view masks those marked secret."""
            entry = self.index.by_id.get(entry_id)
            if entry is None:
                return []
            return [{"label": label, "value": value, "secret": bool(SECRET_FIELD.search(label))}
                    for label, value in entry["fields"]]

        @Slot(str, str, bool)
        def pick(self, entry_id, field, inject):
            """Copy the password, the username or any field the details view lists by its label;
            with inject, paste it into the window the picker was opened over, then put back what
            the clipboard held."""
            entry = self.index.by_id.get(entry_id)
            if entry is None:
                return
            if field == "password":
                text, secret = entry["password"], True
            elif field == "username":
                text, secret = entry["username"], False
            else:
                text = next((v for label, v in entry["fields"] if label == field), None)
                if text is None:
                    return
                secret = bool(SECRET_FIELD.search(field))
            # Read while the picker still has focus: Wayland gives the clipboard only to it.
            before = QGuiApplication.clipboard().text() if inject else None
            self.put(text, secret)
            if inject:
                self.clear_timer.stop()
                self.copied = text
                QTimer.singleShot(REFOCUS_MS, lambda: self._paste(before))
            self._queue("remember", entry_id, self.query)

        @Slot(str)
        def openSite(self, entry_id):
            entry = self.index.by_id.get(entry_id)
            if entry and entry["url"]:
                QDesktopServices.openUrl(QUrl(entry["url"] if "://" in entry["url"] else "https://" + entry["url"]))
                self._queue("remember", entry_id, self.query)

        def _paste(self, before):
            def run():
                subprocess.run(["spawnkit-paste"], stdout=subprocess.DEVNULL, check=False)
                time.sleep(PASTE_SECONDS)
                self._restore(before)
            threading.Thread(target=run, daemon=True).start()

        def _clipboard(self, before):
            threading.Thread(target=self._restore, args=(before,), daemon=True).start()

        def _restore(self, before):
            """Put back the earlier clipboard text (None empties it), unless something else was
            copied since the secret went in."""
            secret, self.copied = self.copied, None
            if secret is None:
                return
            now = subprocess.run(["wl-paste", "--no-newline"], capture_output=True, text=True, check=False).stdout
            if now != secret:
                return
            if before:
                subprocess.run(["wl-copy"], input=before, text=True, check=False)
            else:
                subprocess.run(["wl-copy", "--clear"], check=False)

        def put(self, text, secret):
            data = QMimeData()
            data.setText(text)
            if secret:
                # KDE's mark for a password: CopyQ and Klipper leave it out of their history.
                data.setData("x-kde-passwordManagerHint", QByteArray(b"secret"))
                self.copied = text
                self.clear_timer.start()
            QGuiApplication.clipboard().setMimeData(data)

        def show(self):
            self.shown.emit()
            self.search("")

    picker = Picker()
    engine = QQmlApplicationEngine()
    engine.addImportPath(os.environ.get("SPAWNKIT_UI", str(Path(__file__).parents[3] / "scripts/spawnkit-ui")))
    engine.rootContext().setContextProperty("picker", picker)
    engine.load(str(QML))
    if not engine.rootObjects():
        raise SystemExit("spawnkit-passwords: the window failed to load")

    bus = dbus.SessionBus()

    class Service(dbus.service.Object):
        @dbus.service.method(NAME)
        def Show(self):
            QTimer.singleShot(0, picker.show)
            watch_kwin()

        @dbus.service.method(NAME)
        def Reload(self):
            QTimer.singleShot(0, picker.load)

        @dbus.service.method(NAME, in_signature="ss")
        def Context(self, caption, resource_class):
            picker.context = context_words(caption, resource_class)

    script = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "spawnkit-passwords-context.js"
    script.write_text(CONTEXT_SCRIPT)

    def watch_kwin(fresh=False):
        """Keep the KWin script loaded; it is gone after a KWin restart. With fresh, replace the
        copy a previous picker loaded, so a new version takes over."""
        try:
            scripting = dbus.Interface(bus.get_object("org.kde.KWin", "/Scripting"), "org.kde.kwin.Scripting")
            if fresh and scripting.isScriptLoaded(APP_ID):
                scripting.unloadScript(APP_ID)
            if not scripting.isScriptLoaded(APP_ID):
                scripting.loadScript(str(script), APP_ID, signature="ss")
                scripting.start()
        except dbus.DBusException:
            pass

    name = dbus.service.BusName(NAME, bus, do_not_queue=True)  # noqa: F841 (held for the process' life)
    Service(bus, PATH)
    watch_kwin(fresh=True)
    QTimer.singleShot(0, picker.load)
    sys.exit(app.exec())


def main():
    parser = argparse.ArgumentParser(prog="spawnkit-passwords", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("sync")
    search = sub.add_parser("search")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--context", default="")
    search.add_argument("--limit", type=int, default=LIMIT)
    icons_parser = sub.add_parser("icons")
    icons_parser.add_argument("--retry", action="store_true")
    sub.add_parser("show")
    sub.add_parser("serve")
    args = parser.parse_args()
    if args.command == "serve":
        serve()
    elif args.command == "sync":
        print(json.dumps(sync()))
    elif args.command == "icons":
        found = icons(retry=args.retry)
        reload_picker()
        print(json.dumps(found, ensure_ascii=False))
    elif args.command == "search":
        index = Index(keyring_read(), load_state())
        print(json.dumps(index.search(args.query, context_words(args.context), args.limit), ensure_ascii=False))
    elif args.command == "show":
        # D-Bus activation starts the picker if it is not running.
        result = subprocess.run(["busctl", "--user", "call", NAME, PATH, NAME, "Show"], capture_output=True, text=True)
        if result.returncode:
            raise SystemExit(result.stderr.strip())
        print(json.dumps({"shown": True}))


if __name__ == "__main__":
    main()
