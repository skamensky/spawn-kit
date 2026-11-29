"""Kate notes, named by a background agent.

title    print a short title for the note text read on stdin
name     print a new, unused path in the notes directory for the note read on stdin; the file is
         created empty so two notes named at once never share it
config   print the configuration as JSON

The agent is any command that reads a prompt on stdin and prints the title (Claude Code by
default). The configuration is ~/.config/spawnkit/notes.json, written by Home Manager.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "spawnkit/notes.json"
PROMPT = ("Give a short title, two to six words, for the note inside <note> tags. Write the title "
          "in the same language as the note: an English note gets an English title, a Hebrew note a "
          "Hebrew title. Reply with the title alone: no quotes, no markdown, no trailing punctuation.")
NOTE_LIMIT = 8000
TITLE_LIMIT = 80


def config():
    return json.loads(CONFIG.read_text())


def clean(line):
    """A title usable as a file name, or an empty string."""
    line = re.sub(r"^\s*(title\s*:)?", "", line, flags=re.IGNORECASE)
    line = re.sub(r'[/\\:*?"<>|\x00-\x1f]', " ", line)
    line = " ".join(line.split()).strip(" .#*`'“”‘’")
    return line[:TITLE_LIMIT].rstrip()


def title(text, settings):
    if not text.strip():
        sys.exit("the note is empty")
    directory = Path(settings["directory"])
    directory.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(settings["command"], input=f"{PROMPT}\n\n<note>\n{text[:NOTE_LIMIT]}\n</note>\n",
                                capture_output=True, text=True, cwd=directory,
                                timeout=settings["timeoutSeconds"], check=False)
    except subprocess.TimeoutExpired:
        sys.exit(f"{settings['command'][0]} gave no title within {settings['timeoutSeconds']} s")
    if result.returncode:
        sys.exit(f"{settings['command'][0]} failed: {result.stderr.strip()}")
    for line in result.stdout.splitlines():
        if cleaned := clean(line):
            return cleaned
    sys.exit(f"{settings['command'][0]} printed no title")


def name(text, settings):
    directory = Path(settings["directory"])
    base = title(text, settings)
    for number in range(1, 1000):
        path = directory / f"{base}{'' if number == 1 else f' {number}'}{settings['extension']}"
        try:
            with path.open("x"):
                return path
        except FileExistsError:
            continue
    sys.exit(f"every name for {base} is taken")


def main(argv):
    if argv == ["title"]:
        print(title(sys.stdin.read(), config()))
    elif argv == ["name"]:
        print(name(sys.stdin.read(), config()))
    elif argv == ["config"]:
        print(json.dumps(config(), indent=1))
    else:
        sys.exit(__doc__)


main(sys.argv[1:])
