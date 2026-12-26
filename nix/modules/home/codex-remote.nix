{ config, ... }:
let
  # Codex manages one daemon per home. Pairing codes are only needed when adding a device.
  remoteControl = profile: directory: {
    Unit = {
      Description = "Start Codex remote control for the ${profile} account";
      After = [ "graphical-session.target" ];
      PartOf = [ "graphical-session.target" ];
      # Retry a slow network at login, but stop retrying a rejected account.
      StartLimitIntervalSec = 600;
      StartLimitBurst = 3;
    };
    Service = {
      Type = "oneshot";
      RemainAfterExit = true;
      Environment = [
        "CODEX_HOME=%h/${directory}"
        "PATH=${config.home.profileDirectory}/bin:/usr/bin:/bin"
      ];
      ExecStart = "${config.home.profileDirectory}/bin/codex remote-control start";
      Restart = "on-failure";
      RestartSec = 30;
    };
    Install.WantedBy = [ "graphical-session.target" ];
  };
in
{
  systemd.user.services = {
    codex-remote-primary = remoteControl "primary" ".codex";
    codex-remote-secondary = remoteControl "secondary" ".codex-secondary";
  };
}
