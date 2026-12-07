"""Reads and sets Wi-Fi power saving, which NetworkManager keeps per saved network.

Power saving lets the Wi-Fi radio sleep between the access point's beacons. With a weak signal
the radio can then miss beacons, lose the access point and rescan; on a chip that carries Wi-Fi
and Bluetooth on one radio (the laptop's RTL8852CE) a rescan stalls Bluetooth devices meanwhile.

  spawnkit-wifi power-saving            JSON {device, connection, power_saving}
  spawnkit-wifi power-saving on|off     sets every saved Wi-Fi network, then prints the same

power_saving is the radio's own state, null without a Wi-Fi device. NetworkManager applies the
setting only when a network connects, so a change reconnects the current network (about two
seconds offline). A network saved afterwards starts with NetworkManager's default.
"""

import argparse
import json
import subprocess
import sys

# 802-11-wireless.powersave values: NM_SETTING_WIRELESS_POWERSAVE_ENABLE and _DISABLE.
SETTING = {True: "3", False: "2"}


class Failed(Exception):
    pass


def run(*command, timeout=10):
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        raise Failed(f"{command[0]}: {error}") from error
    if done.returncode:
        raise Failed(done.stderr.strip() or f"{command[0]} exited {done.returncode}")
    return done.stdout


def wifi_device():
    """The Wi-Fi device and its active connection's UUID, each None when absent."""
    for line in run("nmcli", "-t", "-f", "DEVICE,TYPE,CON-UUID", "device").splitlines():
        device, kind, uuid = line.split(":", 2)
        if kind == "wifi":
            return device, uuid or None
    return None, None


def power_saving(device):
    """The radio's live state: nl80211 answers without privileges, NetworkManager does not expose it."""
    if not device:
        return None
    return run("iw", "dev", device, "get", "power_save").strip().endswith("on")


def state():
    device, uuid = wifi_device()
    connection = run("nmcli", "-g", "connection.id", "connection", "show", uuid).strip() if uuid else None
    return {"device": device, "connection": connection, "power_saving": power_saving(device)}


def set_power_saving(on):
    for line in run("nmcli", "-t", "-f", "UUID,TYPE", "connection", "show").splitlines():
        uuid, kind = line.split(":", 1)
        if kind == "802-11-wireless":
            run("nmcli", "connection", "modify", uuid, "802-11-wireless.powersave", SETTING[on])
    device, uuid = wifi_device()
    if uuid and power_saving(device) != on:
        run("nmcli", "--wait", "30", "connection", "up", "uuid", uuid, "ifname", device, timeout=40)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    power = commands.add_parser("power-saving", help="print the Wi-Fi power saving state, or set it")
    power.add_argument("value", nargs="?", choices=["on", "off"])
    args = parser.parse_args()
    try:
        if args.value:
            set_power_saving(args.value == "on")
        print(json.dumps(state()))
    except Failed as error:
        print(json.dumps({"error": str(error)}))
        sys.exit(1)


if __name__ == "__main__":
    main()
