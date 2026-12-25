{ config, pkgs, ... }: {
  imports = [
    ../../nix/modules/home/laptop.nix
    (import ../../nix/modules/home/claude-login.nix { email = "shmuelkamensky@gmail.com"; })
  ];
  personal.environment = "linux";
  personal.desktop.enable = true;
  # Matches plasma in system.yml.
  personal.desktop.plasma = true;
  personal.eda.enable = true;
  personal.graphics.enable = true;
  # The built-in touchpad scrolls naturally, as it did under GNOME; the mouse keeps wheel scrolling.
  programs.plasma.input.touchpads = [
    {
      name = "ELAN06FA:00 04F3:327E Touchpad";
      vendorId = "04f3";
      productId = "327e";
      naturalScroll = true;
    }
  ];
  # Z: in the Windows VM (windows_share in system.yml).
  personal.desktop.copyqShare = "${config.home.homeDirectory}/Shared/.copyq";
  # Shared clipboard with Personal Cloud on the phone, through the personal cloud.
  personal.desktop.clipboardSync = true;
  personal.desktop.passwords = true;
  # The Bluetooth mouse stutters now and then; keep evidence of each one.
  personal.desktop.stutterWatch = true;
  # Must match the running Ubuntu driver (/proc/driver/nvidia/version, nvidia_driver_package
  # in system.yml); update both after an Ubuntu driver upgrade.
  personal.desktop.nvidia = {
    version = "580.178.04";
    sha256 = "sha256-WXWobuRb/8tib1GuM9EWmxCBhqLqR61lHnLxP6S21vk=";
  };
  # Citrix Workspace (the citrix role in system.yml) opens downloaded .ica launch files, not the
  # text editors that also accept them.
  xdg.mimeApps.defaultApplications."application/x-ica" = "wfica.desktop";
  # Replaces Ubuntu's wfica.desktop: files opened from Chrome inherit the Nix Chrome wrapper's
  # LD_LIBRARY_PATH, which makes wfica load Nix libraries built against a newer glibc and exit.
  xdg.desktopEntries.wfica = {
    name = "Citrix Workspace Engine";
    exec = "env -u LD_LIBRARY_PATH /opt/Citrix/ICAClient/wfica -icaroot /opt/Citrix/ICAClient %f";
    icon = "/opt/Citrix/ICAClient/icons/receiver.png";
    mimeType = [ "application/x-ica" ];
    noDisplay = true;
    settings.StartupWMClass = "Wfica";
  };
  personal.virtualization.enable = pkgs.stdenv.hostPlatform.isx86_64;
  personal.virtualization.passthroughAudio = [ "0000:01:00.1" ];
  # Ubuntu daemon packages include these clients; do not install parallel copies.
  personal.clients.docker = false;
  personal.clients.tailscale = false;
  personal.clients.taildrop = true;
  # The inbox of cases; its service, daily bank scan and window (nix/modules/home/radar.nix).
  personal.radar.enable = true;
  # The backlog that spare Claude usage goes to, when asked (nix/modules/home/spare-capacity.nix).
  personal.spareCapacity.enable = true;
  # Gmail, contacts and the Drive file list for SQL (cloud.shmuel.tech), synced from here (nix/modules/home/google-cache.nix).
  personal.googleCache.account = "shmuelkamensky@gmail.com";
  personal.arnonaBot.enable = true;

  systemd.user.services.nighttime-mode = {
    Unit.Description = "Nighttime mode";
    Service = {
      Type = "oneshot";
      StateDirectory = "nighttime-mode";
      ExecStart = pkgs.writeShellScript "nighttime-mode" ''
        set -eu
        export LC_ALL=C
        pactl=${pkgs.pulseaudio}/bin/pactl
        state="$STATE_DIRECTORY/audio"
        hour=$(${pkgs.coreutils}/bin/date +%H)
        if (( 10#$hour >= 22 || 10#$hour < 9 )); then
          # Save the original output and mute flag only once, even on a retry.
          if [[ ! -f "$state" ]]; then
            sink=$("$pactl" get-default-sink)
            mute=$("$pactl" get-sink-mute "$sink")
            printf '%s %s\n' "$sink" "''${mute#Mute: }" > "$state.tmp"
            ${pkgs.coreutils}/bin/mv "$state.tmp" "$state"
          fi
          read -r sink mute < "$state"
          "$pactl" set-sink-mute "$sink" yes
        elif [[ -f "$state" ]]; then
          read -r sink mute < "$state"
          "$pactl" set-sink-mute "$sink" "$mute"
          ${pkgs.coreutils}/bin/rm "$state"
        fi
      '';
    };
  };
  systemd.user.timers.nighttime-mode = {
    Unit.Description = "Nighttime mode from 10 p.m. to 9 a.m. local time";
    Timer = {
      OnCalendar = "*-*-* 09,22:00:00";
      Persistent = true;
      AccuracySec = "1s";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # Weekly money report (bank-records-automation spending/refresh.py): log into the banks that
  # need no person, rebuild the ledger, have headless Claude analysts write the report and the
  # month-by-month themes, publish the full report to the safe-phone VM behind a secret link
  # (gcloud IAP) and email Shmuel and Roni the summary with that link. The bank sites reject headless browsers, so it drives Chrome on the desktop
  # session and needs Shmuel logged in; Persistent runs it on the next wake after a missed Sunday.
  systemd.user.services.weekly-finances = {
    Unit.Description = "Collect bank exports, publish the money report and email its summary";
    Service = {
      Type = "oneshot";
      WorkingDirectory = "${config.home.homeDirectory}/repos/skamensky/bank-records-automation";
      Environment = [
        "PATH=${config.home.homeDirectory}/.local/share/mise/shims:${config.home.profileDirectory}/bin:/usr/bin:/bin"
      ];
      # The lock keeps this and radar's daily bank scan from driving the banks at the same time.
      ExecStart = "${config.personal.radar.bankLock} ${config.home.homeDirectory}/.local/share/mise/shims/uv run -q spending/refresh.py --send";
      # Sunday's refresh is also radar's bank scan for the day: radar reads its results, and opens a
      # case for any bank that failed, whether or not the report went out.
      ExecStopPost = "-${config.home.profileDirectory}/bin/radar bank --no-collect";
      TimeoutStartSec = "4h";
    };
  };
  systemd.user.timers.weekly-finances = {
    Unit.Description = "Weekly financial report, Sunday morning";
    Timer = {
      OnCalendar = "Sun *-*-* 08:00:00 Asia/Jerusalem";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # YouTube watch and search history (github.com/skamensky/youtube-history): a Google Takeout export
  # of YouTube history alone lands in Drive every month; this imports each new zip into
  # ~/.local/share/youtube-history/history.db. The Takeout schedule lasts a year and is renewed by hand.
  systemd.user.services.youtube-history = {
    Unit = {
      Description = "Import new YouTube history Takeout exports from Drive";
      ConditionPathExists = "${config.home.homeDirectory}/repos/skamensky/youtube-history/pyproject.toml";
    };
    Service = {
      Type = "oneshot";
      Environment = [
        "PATH=${config.home.homeDirectory}/.local/share/mise/shims:${config.home.profileDirectory}/bin:/usr/bin:/bin"
      ];
      ExecStart = "${config.home.homeDirectory}/.local/share/mise/shims/uv run -q --project ${config.home.homeDirectory}/repos/skamensky/youtube-history youtube-history sync";
    };
  };
  systemd.user.timers.youtube-history = {
    Unit.Description = "Daily check for a new YouTube history Takeout export";
    Timer = {
      OnCalendar = "*-*-* 10:00:00 Asia/Jerusalem";
      Persistent = true;
      RandomizedDelaySec = "30min";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # The jachnun-heaven flythrough renders at night on the GPU: the timer starts it at 23:00, it resumes
  # from the last finished frame, gives way to the VM and other GPU users, and exits at 08:00. systemd
  # restarts it if it is killed; exit 2 means the scene itself failed and restarting would not help.
  # tools/fly-render in that repository is the interface (start, stop, off, status).
  systemd.user.services.jachnun-fly = {
    Unit = {
      Description = "Render the jachnun-heaven flythrough overnight";
      ConditionPathExists = "${config.home.homeDirectory}/repos/skamensky/jachnun-heaven/tools/fly-render";
    };
    Service = {
      Environment = [ "PATH=${config.home.profileDirectory}/bin:/usr/bin:/bin" ];
      ExecStart = "${config.home.homeDirectory}/repos/skamensky/jachnun-heaven/tools/fly-render run";
      Restart = "on-failure";
      RestartSec = "2min";
      RestartPreventExitStatus = "2";
      Nice = 19;
      CPUSchedulingPolicy = "idle";
      IOSchedulingClass = "idle";
      CPUQuota = "50%";
      # The kernel may kill Blender when memory runs out; the job waits for memory and carries on.
      OOMPolicy = "continue";
    };
  };
  systemd.user.timers.jachnun-fly = {
    Unit.Description = "Nightly jachnun-heaven flythrough render";
    Timer = {
      OnCalendar = "*-*-* 23:00:00 Asia/Jerusalem";
      # A missed 23:00 starts it on the next wake; in the daytime the job exits at once.
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  # Watches Oracle for room for personal-cloud's free server and takes it (safe-phone infra/oracle);
  # until then a server paid from the trial credit runs it. It carries on after a reboot, at login.
  # Once it has the server it leaves "done" and never starts again, because another run would apply
  # Terraform to the live server. Remove this service then.
  systemd.user.services.get-oracle-server = {
    Unit = {
      Description = "Watch Oracle for a free server for personal-cloud";
      ConditionPathExists = [
        "${config.home.homeDirectory}/repos/skamensky/safe-phone/infra/oracle/get-server.py"
        "!%S/get-oracle-server/done"
      ];
    };
    Service = {
      # terraform is in ~/.local/bin.
      Environment = [
        "PATH=${config.home.homeDirectory}/.local/share/mise/shims:${config.home.profileDirectory}/bin:${config.home.homeDirectory}/.local/bin:/usr/bin:/bin"
      ];
      StateDirectory = "get-oracle-server";
      ExecStart = "/bin/sh -c '${config.home.homeDirectory}/repos/skamensky/safe-phone/infra/oracle/get-server.py && touch %S/get-oracle-server/done'";
      # Also covers a login before the network is up.
      Restart = "on-failure";
      RestartSec = "1min";
    };
    Install.WantedBy = [ "default.target" ];
  };
}
