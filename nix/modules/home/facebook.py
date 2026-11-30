"""Facebook as Shmuel, through a dedicated Chrome profile driven by Playwright.

Facebook's Graph API has no search of people, posts or groups for a user (Meta
removed it in 2018), so this reads the website itself. The profile lives in
~/.local/share/spawnkit/facebook-chrome and is logged in once by hand with
`login`, which opens a visible window and waits for the session cookie. Every
other command attaches over DevTools on 127.0.0.1:9334: to that window when it
is open (working in a tab of its own and closing it after), otherwise to a
headless Chrome it starts on the same profile and stops when done.

All commands are read-only and print JSON on stdout. Exit status 2 means the
profile is not logged in.
"""
import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

PROFILE = Path.home() / ".local/share/spawnkit/facebook-chrome"
STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "spawnkit-facebook"
PORT = 9334
ENDPOINT = f"http://127.0.0.1:{PORT}"
HOME = "https://www.facebook.com/"
SEARCH_TYPES = ["top", "people", "posts", "groups", "pages", "events", "videos", "photos", "marketplace"]
# Facebook decorates every link with tracking parameters; drop them so results compare and dedupe.
TRACKING = re.compile(r"^(__cft__|__tn__|__xts__|eid|ref|refid|fref|hc_ref|paipv|_rdr|mibextid)")

# Runs in the page: one record per result in the search/feed column. Facebook's class names are
# generated, so this relies on ARIA roles (feed, article, main) and links only.
EXTRACT = r"""
() => {
  const main = document.querySelector('[role="main"]') || document.body;
  // Posts carry aria-posinset (profiles have no feed role, and their role=article are comments);
  // search results are the feed's children.
  const posts = [...main.querySelectorAll('[aria-posinset]')];
  const feed = main.querySelector('[role="feed"]');
  let items = posts.length ? posts : feed ? [...feed.children] : [...main.querySelectorAll('[role="article"]')];
  items = items.filter(el => !el.parentElement.closest('[role="article"]'));
  return items.map(el => {
    const links = [...el.querySelectorAll('a[href]')]
      .map(a => ({text: (a.innerText || a.getAttribute('aria-label') || '').trim(), href: a.href}))
      .filter(l => l.href.startsWith('http') && !l.href.includes('/hashtag/'));
    const text = (el.innerText || '').replace(/\u034f/g, '').split('\n')
      .map(l => l.trim()).filter(l => l && !/^[\s·\u2060]*$/.test(l)).join('\n');
    const image = el.querySelector('image, img');
    return {text, links, image: image ? (image.getAttribute('xlink:href') || image.src || null) : null};
  }).filter(r => r.text);
}
"""

# Facebook pads posts against scrapers: decoy "Facebook" spans parked far off-screen, and
# timestamps spelled as one-letter spans in a flex row, where absolutely positioned letters are
# decoys and CSS order arranges the real ones. Hide the decoys and put the real letters in
# DOM order so innerText reads as the page looks. It only edits this command's own tab.
EXPAND = r"""
() => {
  const main = document.querySelector('[role="main"]') || document.body;
  for (const el of main.querySelectorAll('span, div')) {
    const r = el.getBoundingClientRect();
    if (r.width && r.right < -1000) el.style.display = 'none';
  }
  for (const row of main.querySelectorAll('span, a')) {
    const kids = [...row.children];
    if (kids.length < 3 || !kids.every(k => k.tagName === 'SPAN' && k.textContent.replace(/\u034f/g, '').length <= 1)) continue;
    if (getComputedStyle(row).display !== 'flex') continue;
    const real = kids.filter(k => getComputedStyle(k).position !== 'absolute');
    kids.filter(k => !real.includes(k)).forEach(k => k.remove());
    real.sort((a, b) => (+getComputedStyle(a).order) - (+getComputedStyle(b).order));
    row.textContent = real.map(k => k.textContent).join('');
    row.style.display = 'inline';
  }
  let n = 0;
  for (const b of document.querySelectorAll('[role="main"] div[role="button"]')) {
    const t = (b.innerText || '').trim();
    if (t === 'See more' || t === 'ראה עוד' || t === 'עוד') { b.click(); n++; }
  }
  return n;
}
"""


# The About card's sub-tabs (Intro, Personal details, Education, ...) are the tablist after the
# profile's own (All, About, Reels, ...). Returns each sub-tab's name and link.
ABOUT_TABS = r"""
() => {
  const lists = [...document.querySelectorAll('[role="main"] [role="tablist"]')];
  // Only when the profile's About tab is the selected one: sparse profiles have no About card.
  const nav = lists.findIndex(l => [...l.querySelectorAll('[role="tab"]')].some(t => t.innerText.trim() === 'About' && t.getAttribute('aria-selected') === 'true'));
  const list = lists[nav + 1];
  // The next list must be the About card's own; on a profile with an empty card it is the Friends card's.
  if (nav < 0 || !list || !/^About\n/.test(list.parentElement.innerText.trim())) return [];
  return [...list.querySelectorAll('[role="tab"]')].map(t => ({name: t.innerText.trim(), href: t.href || t.getAttribute('href')}));
}
"""

# The text of the About card for the selected sub-tab: the nearest ancestor of the sub-tab list
# that holds more than the tab names, without those names.
ABOUT_CARD = r"""
(names) => {
  const lists = [...document.querySelectorAll('[role="main"] [role="tablist"]')];
  const list = lists.find(l => [...l.querySelectorAll('[role="tab"]')].some(t => t.innerText.trim() === names[0]));
  if (!list) return '';
  const skip = new Set([...names, 'About']);
  const read = el => el.innerText.replace(/\u034f/g, '').split('\n').map(l => l.trim()).filter(l => l && !skip.has(l));
  let card = list, lines = [];
  for (let i = 0; i < 6 && card.parentElement && !lines.length; i++) {
    card = card.parentElement;
    lines = read(card);
  }
  // Facebook repeats each field's label after its value ("Hometown / Rochester / Hometown").
  return lines.filter((l, i) => !(i >= 2 && l === lines[i - 2])).join('\n');
}
"""


class NotLoggedIn(Exception):
    pass


def chrome():
    path = shutil.which("google-chrome") or shutil.which("google-chrome-stable")
    if not path:
        sys.exit("spawnkit-facebook: google-chrome is not on PATH")
    return path


def devtools_up():
    try:
        with urllib.request.urlopen(f"{ENDPOINT}/json/version", timeout=1) as response:
            return json.load(response)
    except (urllib.error.URLError, OSError, ValueError):
        return None


def user_agent():
    # Headless Chrome says HeadlessChrome in its user agent, which Facebook treats as a bot.
    version = subprocess.run([chrome(), "--version"], capture_output=True, text=True).stdout
    major = re.search(r"(\d+)\.", version).group(1)
    return f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"


def launch(headed, url=None):
    """Start Chrome on the profile with DevTools on the port; returns the process."""
    PROFILE.mkdir(parents=True, exist_ok=True)
    args = [
        chrome(),
        f"--user-data-dir={PROFILE}",
        f"--remote-debugging-port={PORT}",
        "--remote-debugging-address=127.0.0.1",
        "--no-first-run",
        "--no-default-browser-check",
        # The same cookie key headed and headless, and from a shell without a keyring session:
        # with the desktop keyring a headless run could not decrypt the login cookies.
        "--password-store=basic",
    ]
    if not headed:
        args += ["--headless=new", f"--user-agent={user_agent()}", "--window-size=1280,2400", "--mute-audio"]
    args.append(url or "about:blank")
    process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(100):
        if devtools_up():
            return process
        if process.poll() is not None:
            break
        time.sleep(0.2)
    process.terminate()
    sys.exit("spawnkit-facebook: Chrome did not open DevTools on 127.0.0.1:9334 "
             "(is another Chrome already using the facebook-chrome profile without it?)")


class Browser:
    """Attach to the open window, or a headless Chrome started (and stopped) for this command."""

    def __init__(self, headed=False):
        self.headed = headed
        self.process = None

    def __enter__(self):
        STATE.mkdir(parents=True, exist_ok=True)
        self.lock = open(STATE / "lock", "w")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        if not devtools_up():
            self.process = launch(self.headed)
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.connect_over_cdp(ENDPOINT)
        self.context = self.browser.contexts[0]
        return self

    def __exit__(self, *exc):
        if self.process:
            try:
                self.browser.close()
            except Exception:
                pass
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.playwright.stop()
        self.lock.close()

    def user_id(self):
        for cookie in self.context.cookies("https://www.facebook.com"):
            if cookie["name"] == "c_user":
                return cookie["value"]
        return None

    def page(self, url):
        if not self.user_id():
            raise NotLoggedIn
        page = self.context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        if "/login" in page.url or "/checkpoint" in page.url:
            page.close()
            raise NotLoggedIn
        try:
            page.wait_for_selector('[role="main"]', timeout=20000)
        except Exception:
            pass
        page.wait_for_timeout(1500)
        return page


def clean_url(href):
    parts = urllib.parse.urlsplit(href)
    if parts.netloc.endswith("facebook.com") and parts.path == "/l.php":
        target = urllib.parse.parse_qs(parts.query).get("u")
        if target:
            return target[0]
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if not TRACKING.match(k)]
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, urllib.parse.urlencode(query), ""))


def shape(raw):
    links = []
    seen = set()
    for link in raw["links"]:
        href = clean_url(link["href"])
        if href in seen:
            continue
        seen.add(href)
        links.append({"text": link["text"], "url": href})
    # A link back to the search page is a result's text, not the result.
    parts = [(link, urllib.parse.urlsplit(link["url"])) for link in links]
    on_facebook = [link for link, url in parts if url.netloc.endswith("facebook.com") and not url.path.startswith("/search/")]
    posts = [link for link in on_facebook if POST_URL.search(link["url"]) and "/stories/" not in link["url"]]
    titled = [link for link in on_facebook if link["text"]]
    # A post's URL is its permalink; otherwise the first named link (the avatar link has no text)
    # is the result itself. The first line of the text is the name.
    best = (posts or titled or on_facebook or links or [{"url": None}])[0]
    return {
        "title": raw["text"].split("\n", 1)[0],
        "url": best["url"],
        "text": raw["text"],
        "links": links,
        "image": raw["image"],
    }


RESOLVE = """async () => {
  // A post's timestamp link is href="#" or a bare "?__cft__…" query until the pointer is over
  // it; the hover handler then writes the post's own URL. Synthetic events fire that handler
  // without moving the mouse or scrolling, and hidden duplicates resolve too.
  const links = [...document.querySelectorAll('[role="main"] a[href="#"], [role="main"] a[href^="?"]')];
  for (const a of links) {
    for (const type of ["pointerover", "mouseover", "mouseenter"]) a.dispatchEvent(new MouseEvent(type, {bubbles: true}));
    a.dispatchEvent(new FocusEvent("focusin", {bubbles: true}));
  }
  if (links.length) await new Promise(r => setTimeout(r, 400));
  return links.length;
}"""

POST_URL = re.compile(r"/posts/|/permalink|story_fbid=|/photo|/videos/|/reel/|/watch/|/events/\d")


def permalinks(page):
    page.evaluate(RESOLVE)


def folded(text):
    """Text for loose matching: lower case, no Hebrew vowel points, quotes, geresh or hyphens."""
    text = re.sub(r"[\u0591-\u05c7]", "", text.lower())
    return " ".join(re.sub(r"[\"'\u05f3\u05f4\u2019\u201c\u201d\-\u2010-\u2014.,:;()]", " ", text).split())


def requiring(terms):
    """A filter keeping results whose text holds every term; Facebook's own search matches any word."""
    wanted = [folded(t) for t in terms or [] if folded(t)]
    return lambda result: all(t in folded(result["text"]) for t in wanted)


def collect(page, limit, max_scrolls, keep=lambda result: True):
    """Scroll the feed until it holds `limit` kept results or stops growing."""
    results = []
    stalled = seen = 0
    for _ in range(max_scrolls + 1):
        page.evaluate(EXPAND)
        permalinks(page)
        page.wait_for_timeout(500)
        shown = [shape(r) for r in page.evaluate(EXTRACT)]
        current = [r for r in shown if keep(r)]
        if len(current) >= limit:
            return current[:limit]
        stalled = stalled + 1 if len(shown) <= seen else 0
        seen = len(shown)
        results = current
        if stalled >= 3:
            break
        page.mouse.wheel(0, 4000)
        page.wait_for_timeout(1500)
    return results[:limit]


def emit(value):
    json.dump(value, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def cmd_status(args):
    running = devtools_up() is not None
    with Browser() as b:
        user = b.user_id()
    emit({"logged_in": user is not None, "user_id": user, "window_open": running, "profile": str(PROFILE)})


def cmd_login(args):
    if devtools_up():
        with Browser() as b:
            user = b.user_id()
        if user:
            emit({"logged_in": True, "user_id": user})
            return
        print("Log in to Facebook in the open facebook-chrome window.", file=sys.stderr)
    else:
        launch(headed=True, url=HOME)
        print("Log in to Facebook in the window that opened; this waits until you have.", file=sys.stderr)
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        with Browser() as b:
            user = b.user_id()
        if user:
            emit({"logged_in": True, "user_id": user})
            return
        time.sleep(3)
    emit({"logged_in": False})
    sys.exit(2)


def cmd_open(args):
    if not devtools_up():
        launch(headed=True, url=args.url or HOME)
    emit({"window_open": True})


def cmd_close(args):
    info = devtools_up()
    if info:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(ENDPOINT)
            browser.new_browser_cdp_session().send("Browser.close")
    emit({"window_open": False})


def cmd_search(args):
    url = f"https://www.facebook.com/search/{args.type}/?q={urllib.parse.quote(args.query)}"
    with Browser() as b:
        page = b.page(url)
        results = collect(page, args.limit, args.max_scrolls, requiring(args.require))
        final = page.url
        page.close()
    emit({"query": args.query, "type": args.type, "require": args.require or [], "url": final,
          "count": len(results), "results": results})


def cmd_page(args):
    url = args.url if args.url.startswith("http") else urllib.parse.urljoin(HOME, args.url)
    with Browser() as b:
        page = b.page(url)
        items = collect(page, args.limit, args.max_scrolls)
        main = page.locator('[role="main"]').first
        text = main.inner_text() if main.count() else page.inner_text("body")
        title = page.title()
        final = page.url
        page.close()
    emit({"url": final, "title": title, "text": text[: args.max_chars], "items": items})


def about_url(url):
    url = url if url.startswith("http") else urllib.parse.urljoin(HOME, url)
    parts = urllib.parse.urlsplit(url)
    if parts.path.rstrip("/") == "/profile.php":
        query = dict(urllib.parse.parse_qsl(parts.query))
        return f"{HOME}profile.php?{urllib.parse.urlencode({'id': query['id'], 'sk': 'about'})}"
    return f"{HOME}{parts.path.strip('/').split('/')[0]}/about"


def cmd_about(args):
    with Browser() as b:
        page = b.page(about_url(args.profile))
        page.evaluate(EXPAND)
        text = page.locator('[role="main"]').first.inner_text().replace("\u034f", "")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        tabs = page.evaluate(ABOUT_TABS)
        names = [tab["name"] for tab in tabs]
        sections = {}
        for tab in tabs:
            try:
                page.get_by_role("tab", name=tab["name"], exact=True).first.click(timeout=5000)
            except Exception:
                page.goto(tab["href"], wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            page.evaluate(EXPAND)
            sections[tab["name"]] = page.evaluate(ABOUT_CARD, names)
        final = page.url
        page.close()
    result = {"url": final, "name": lines[0] if lines else "", "sections": sections}
    if not tabs:
        # No About card (a sparse or locked profile): what the page shows instead.
        result["text"] = "\n".join(lines)[:5000]
    emit(result)


def main():
    parser = argparse.ArgumentParser(prog="spawnkit-facebook", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="whether the profile is logged in, as JSON").set_defaults(func=cmd_status)

    login = sub.add_parser("login", help="open a window to log in by hand and wait for the session")
    login.add_argument("--timeout", type=int, default=600, help="seconds to wait (default 600)")
    login.set_defaults(func=cmd_login)

    open_ = sub.add_parser("open", help="open the profile in a visible window (commands then use it)")
    open_.add_argument("url", nargs="?")
    open_.set_defaults(func=cmd_open)

    sub.add_parser("close", help="close the profile's window").set_defaults(func=cmd_close)

    search = sub.add_parser("search", help="search Facebook and return the results")
    search.add_argument("query")
    search.add_argument("--type", choices=SEARCH_TYPES, default="top")
    search.add_argument("--limit", type=int, default=20)
    search.add_argument("--max-scrolls", type=int, default=15)
    search.add_argument("--require", action="append", metavar="TEXT",
                        help="keep only results whose text contains TEXT (repeatable; all must match; "
                             "ignores case, Hebrew vowel points, quotes and hyphens)")
    search.set_defaults(func=cmd_search)

    page = sub.add_parser("page", help="read a Facebook page: profile, group, post, event or any URL")
    page.add_argument("url", help="full URL or a path such as groups/123")
    page.add_argument("--limit", type=int, default=20, help="feed items to collect (default 20)")
    page.add_argument("--max-scrolls", type=int, default=10)
    page.add_argument("--max-chars", type=int, default=20000, help="cap on the page text (default 20000)")
    page.set_defaults(func=cmd_page)

    about = sub.add_parser("about", help="a profile's About details, section by section")
    about.add_argument("profile", help="profile URL or path (YDKYDK, profile.php?id=...)")
    about.set_defaults(func=cmd_about)

    args = parser.parse_args()
    try:
        args.func(args)
    except NotLoggedIn:
        print("spawnkit-facebook: not logged in; run `spawnkit-facebook login` and log in in the window", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
