"""Shows and drives the machine's VPNs: ExpressVPN through its expressvpnctl, Tailscale read only.

  spawnkit-vpn status              JSON {expressvpn, tailscale}
  spawnkit-vpn wait KEY            blocks until ExpressVPN's `key` is no longer KEY (or ten
                                   minutes have passed), then prints its status
  spawnkit-vpn regions             JSON [{country, regions: [{id, name}]}], empty until signed in
  spawnkit-vpn connect [REGION]    a region's id, or smart; without one, the last region used
  spawnkit-vpn disconnect
  spawnkit-vpn open                starts ExpressVPN's own window, where signing in happens

expressvpn is null when it is not installed, otherwise {state, region, region_name, signed_in,
key}; state is expressvpnctl's connectionstate, or Unavailable while its daemon does not answer.
tailscale is null when it is not installed, otherwise {state, exit_node}. The panel's VPN widget
(tech.shmuel.vpn) is a front end to this.
"""

import argparse
import json
import os
import selectors
import shutil
import signal
import subprocess
import sys
import time

CTL = "/opt/expressvpn/bin/expressvpnctl"
CLIENT = "/opt/expressvpn/bin/expressvpn-client"
# Region ids join words with hyphens, country first: these first words are half a country's name.
HALF_NAMES = {"bosnia", "cayman", "costa", "czech", "dominican", "el", "hong", "isle", "new", "north",
              "puerto", "saudi", "south", "sri", "united"}
UPPER = {"usa", "us", "uk", "uae", "dc"}
WAIT_SECONDS = 600


class Failed(Exception):
    pass


def ctl(*arguments, timeout=5):
    try:
        done = subprocess.run([CTL, *arguments], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        raise Failed(f"expressvpnctl {arguments[0]}: {error}") from error
    if done.returncode:
        raise Failed(done.stderr.strip() or done.stdout.strip() or f"expressvpnctl exited {done.returncode}")
    return done.stdout.strip()


def words(region):
    return " ".join(word.upper() if word in UPPER else word.capitalize() for word in region.split("-"))


def country(region):
    parts = region.split("-")
    return words("-".join(parts[:2 if parts[0] in HALF_NAMES else 1]))


def expressvpn():
    if not os.path.exists(CTL):
        return None
    try:
        state, region = ctl("get", "connectionstate"), ctl("get", "region")
        signed_in = "Not logged in" not in ctl("status")
    except Failed:
        state, region, signed_in = "Unavailable", "", False
    name = "Smart location" if region == "smart" else words(region)
    return {"state": state, "region": region, "region_name": name, "signed_in": signed_in,
            "key": f"{state}/{region}/{signed_in}"}


def tailscale():
    if not shutil.which("tailscale"):
        return None
    try:
        done = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=5)
        status = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"state": "Unavailable", "exit_node": None}
    peers = (status.get("Peer") or {}).values()
    exit_node = next((peer["HostName"] for peer in peers if peer.get("ExitNode")), None)
    return {"state": status["BackendState"], "exit_node": exit_node}


def wait(key):
    """expressvpnctl monitor prints a value at once and again on every change."""
    end = time.monotonic() + WAIT_SECONDS
    monitors = []
    # Plasma ends its commands with SIGTERM, which would leave the monitors behind.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    selector = selectors.DefaultSelector()
    try:
        while True:
            if not selector.get_map():
                # First round, or the daemon went away and took the monitors with it.
                for value in ("connectionstate", "region"):
                    monitor = subprocess.Popen([CTL, "monitor", value], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                    monitors.append(monitor)
                    selector.register(monitor.stdout, selectors.EVENT_READ)
            now = expressvpn()
            if now is None or now["key"] != key or time.monotonic() > end:
                return now
            # Signing in or out has no monitor, so look for it every few seconds.
            for ready, _ in selector.select(min(4, max(0, end - time.monotonic()))):
                if not os.read(ready.fd, 4096):
                    selector.unregister(ready.fileobj)
            if not selector.get_map():
                time.sleep(3)
    finally:
        for monitor in monitors:
            monitor.kill()
            monitor.wait()


def regions():
    grouped = {}
    for region in ctl("get", "regions").splitlines():
        region = region.strip()
        if region and region != "smart":
            grouped.setdefault(country(region), []).append({"id": region, "name": words(region)})
    return [{"country": name, "regions": sorted(grouped[name], key=lambda r: r["name"])} for name in sorted(grouped)]


def open_client():
    # Its own unit, so that restarting Plasma does not close it. Its launcher sets the same X11
    # session type: this Qt build misbehaves on Wayland.
    subprocess.run(["systemd-run", "--user", "--collect", "--quiet", "--setenv=XDG_SESSION_TYPE=X11", CLIENT], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    commands.add_parser("wait").add_argument("key")
    commands.add_parser("regions")
    commands.add_parser("connect").add_argument("region", nargs="?")
    commands.add_parser("disconnect")
    commands.add_parser("open")
    options = parser.parse_args()
    if options.command == "status":
        result = {"expressvpn": expressvpn(), "tailscale": tailscale()}
    elif not os.path.exists(CTL):
        raise Failed("ExpressVPN is not installed")
    elif options.command == "wait":
        result = wait(options.key)
    elif options.command == "regions":
        result = regions()
    elif options.command == "open":
        return open_client()
    else:
        region = [options.region] if options.command == "connect" and options.region else []
        ctl(options.command, *region, timeout=60)
        result = expressvpn()
    print(json.dumps(result))


if __name__ == "__main__":
    try:
        main()
    except (Failed, subprocess.CalledProcessError) as error:
        sys.exit(f"spawnkit-vpn: {error}")
