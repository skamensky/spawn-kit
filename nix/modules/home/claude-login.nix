{ email }:
{ config, lib, pkgs, ... }:
let
  loginScript = pkgs.writeText "spawnkit-claude-login.py" (builtins.readFile ./claude-login.py);
  login = pkgs.writeShellApplication {
    name = "spawnkit-claude-login";
    runtimeInputs = [ pkgs.ydotool ];
    text = ''
      export PATH="${config.home.profileDirectory}/bin:/usr/bin:/bin:$PATH"
      exec /usr/bin/python3 ${loginScript} --email ${lib.escapeShellArg email} "$@"
    '';
  };
in
{
  home.packages = [ login ];
  personal.desktop.chromeAccessibility = true;

  systemd.user.services.spawnkit-claude-login = {
    Unit = {
      Description = "Sign Claude Code into the personal Claude subscription";
      After = [ "ydotoold.service" ];
      Requires = [ "ydotoold.service" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${lib.getExe login} --wait-for-desktop";
      TimeoutStartSec = "24h";
    };
  };

  systemd.user.timers.spawnkit-claude-login = {
    Unit.Description = "Refresh the Claude Code sign-in at 03:00 Jerusalem time";
    Timer = {
      OnCalendar = "*-*-* 03:00:00 Asia/Jerusalem";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };
}
