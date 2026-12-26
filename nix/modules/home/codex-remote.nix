{ config, ... }:
let
  daemon = "${config.home.profileDirectory}/bin/codex app-server daemon";
  remoteControl = profile: directory: {
    Unit = {
      Description = "Start Codex remote control for the ${profile} account";
      After = [ "graphical-session.target" ];
      # SSH sessions can still use the daemon after the desktop logs out.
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
      # A failed phone enrollment must never tear down the daemon shared with the CLI.
      ExecStart = "${daemon} start";
      ExecStartPost = "-${daemon} enable-remote-control";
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
