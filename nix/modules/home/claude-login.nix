{ email }:
{ config, lib, pkgs, ... }:
let
  # Use Claude Code's browser opener to receive its loopback flow URL.
  # The terminal prints a separate URL for manual authorization-code entry.
  browserHook = pkgs.writeShellScript "spawnkit-claude-browser-hook" ''
    set -eu
    umask 077
    printf '%s\n' "$1" > "$SPAWNKIT_CLAUDE_BROWSER_REQUEST.tmp"
    mv "$SPAWNKIT_CLAUDE_BROWSER_REQUEST.tmp" "$SPAWNKIT_CLAUDE_BROWSER_REQUEST"
  '';
  loginScript = pkgs.writeText "spawnkit-claude-login.py" (builtins.readFile ./claude-login.py);
  login = pkgs.writeShellApplication {
    name = "spawnkit-claude-login";
    runtimeInputs = [ pkgs.xvfb-run ];
    text = ''
      export PATH="${config.home.profileDirectory}/bin:/usr/bin:/bin:$PATH"
      export SPAWNKIT_CLAUDE_BROWSER_HOOK=${browserHook}
      if [[ "''${1:-}" == --setup ]]; then
        exec /usr/bin/python3 ${loginScript} --email ${lib.escapeShellArg email} "$@"
      fi
      unset WAYLAND_DISPLAY
      exec xvfb-run --auto-servernum /usr/bin/python3 ${loginScript} --email ${lib.escapeShellArg email} "$@"
    '';
  };
in
{
  home.packages = [ login ];

  systemd.user.services.spawnkit-claude-login = {
    Unit.Description = "Sign Claude Code into the personal Claude subscription";
    Service = {
      Type = "oneshot";
      ExecStart = lib.getExe login;
      TimeoutStartSec = "2min";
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
