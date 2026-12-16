{
  config,
  lib,
  pkgs,
  ...
}:
let
  home = config.home.homeDirectory;
  # radar is its own project (github.com/skamensky/radar) with its own uv lockfile; this only runs
  # it from the declared checkout. The command is a thin client of the running service, so it starts
  # from the environment as it is: going through `uv run` would cost more than the command itself.
  checkout = "${home}/repos/skamensky/radar";
  radar = pkgs.writeShellScriptBin "radar" ''
    exec ${checkout}/.venv/bin/radar "$@"
  '';
  # mise for uv and Python, the profile for claude, tmux, gcloud and google-automation, Ubuntu for
  # tailscale, gdbus and Chrome.
  path = "PATH=${home}/.local/share/mise/shims:${config.home.profileDirectory}/bin:${home}/.local/bin:/usr/local/bin:/usr/bin:/bin";
  # One bank login session at a time: the weekly money report drives the same Chrome automation.
  bankLock = "/usr/bin/flock %t/bank-scan.lock";
in
{
  options.personal.radar = {
    enable = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Run radar, Shmuel's inbox of cases: the watching service, the daily bank scan and the window.";
    };
    bankLock = lib.mkOption {
      type = lib.types.str;
      default = bankLock;
      readOnly = true;
      description = "Command prefix that serializes bank logins; other bank jobs on the host use it too.";
    };
  };
  config = lib.mkIf config.personal.radar.enable {
    home.packages = [ radar ];
    # Collects from WhatsApp, texts, calls, Gmail and voice notes, has headless Claude read each
    # changed case, carries out presses from the window and the phone, mirrors cases to the personal
    # Supabase project and shows reminders. It starts agents (Claude Code in tmux, each in its own
    # systemd scope, so a restart here leaves them running) and needs the desktop session for
    # notifications and the clipboard. It also carries out every `radar` command, over the Unix socket
    # radar.sock in its data folder (radar's docs/protocol.md), so signing in and loading happen once.
    systemd.user.services.radar = {
      Unit = {
        Description = "radar: watch the channels and keep the list of what needs Shmuel";
        ConditionPathExists = "${checkout}/pyproject.toml";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      Service = {
        Environment = [ path ];
        # Either would make uv replace the whole environment, under the other services that run from it.
        UnsetEnvironment = "UV_PYTHON VIRTUAL_ENV";
        # The one place that brings radar's environment up to its lockfile; nothing to do on most starts.
        ExecStartPre = "${home}/.local/share/mise/shims/uv sync -q --inexact --project ${checkout}";
        ExecStart = "${radar}/bin/radar serve";
        Restart = "always";
        # No command works while this is down, so it comes back soon.
        RestartSec = 5;
        # A stop reaches only the main process, so the model calls of commands
        # already running are not cut off: radar takes no new command and lets those finish (at most
        # its stop_grace_s, longer than a model call may take), then exits. What is left is killed after.
        KillMode = "mixed";
        TimeoutStopSec = 240;
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };
    # The web app's design agent: one long Claude Code session in the radar checkout that hears each
    # feedback note from radar.shmuel.tech as it is sent, changes web/, deploys a new version to the
    # personal VM (gcloud over IAP) and answers on the note. It needs no desktop session.
    systemd.user.services.radar-web-agent = {
      Unit = {
        Description = "radar: change the web app from Shmuel's feedback notes";
        ConditionPathExists = "${checkout}/web/package.json";
        # radar.service brings the shared environment up to date as it starts.
        After = [ "radar.service" ];
      };
      Service = {
        Environment = [ path ];
        ExecStart = "${radar}/bin/radar web serve";
        Restart = "always";
        RestartSec = 30;
      };
      Install.WantedBy = [ "default.target" ];
    };
    # The daily bank scan: bank-records-automation's refresh logs in to each bank through Chrome on
    # the desktop session, then radar reads the new movements and notices. A bank that does not
    # come back opens a high-priority case; there is no quiet fallback. Sunday's scan is the weekly
    # money report's own refresh (hosts/laptop-ubuntu), which hands its results to radar afterwards.
    systemd.user.services.radar-bank = {
      Unit = {
        Description = "radar: log in to the banks and read what moved";
        ConditionPathExists = "${checkout}/pyproject.toml";
      };
      Service = {
        Type = "oneshot";
        Environment = [ path ];
        ExecStart = "${bankLock} ${radar}/bin/radar bank";
        TimeoutStartSec = "4h";
      };
    };
    systemd.user.timers.radar-bank = {
      Unit.Description = "Daily bank scan for radar, before the morning list";
      Timer = {
        OnCalendar = "Mon..Sat *-*-* 07:15:00 Asia/Jerusalem";
        # A scan missed while the laptop slept runs on the next wake.
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };
    xdg.desktopEntries."tech.shmuel.radar" = lib.mkIf config.personal.desktop.enable {
      name = "radar";
      comment = "What needs you: messages, calls, mail and the bank as one list of cases";
      # A case's link (radar://case/12, which radar.shmuel.tech/case/12 hands to the laptop) brings the window forward on it.
      exec = "radar ui %u";
      mimeType = [ "x-scheme-handler/radar" ];
      # The window's own icon, from the checkout.
      icon = "${checkout}/src/radar/ui/icon.svg";
      categories = [ "Office" ];
      settings = {
        Keywords = "inbox;cases;todo;reminders;whatsapp;mail;";
        StartupWMClass = "tech.shmuel.radar";
      };
    };
    xdg.mimeApps.defaultApplications = lib.mkIf config.personal.desktop.enable {
      "x-scheme-handler/radar" = "tech.shmuel.radar.desktop";
    };
  };
}
