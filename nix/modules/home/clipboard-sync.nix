{
  config,
  lib,
  pkgs,
  ...
}:
let
  # The clipboard shared with Personal Cloud on the phone, through the personal cloud
  # (cloud.shmuel.tech, no Tailscale). Reads owner credentials through the personal-secrets helper at start.
  clipboardSync = pkgs.writers.writePython3Bin "spawnkit-clipboard" {
    libraries = [ pkgs.python3Packages.websockets ];
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./clipboard-sync.py);
in
{
  options.personal.desktop.clipboardSync = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Share CopyQ's clipboard with Personal Cloud on the phone (spawnkit-clipboard).";
  };
  config = lib.mkIf (config.personal.desktop.enable && config.personal.desktop.clipboardSync) {
    home.packages = [ clipboardSync ];
    systemd.user.services.spawnkit-clipboard = {
      Unit = {
        Description = "Share the clipboard with the phone";
        PartOf = [ "graphical-session.target" ];
        After = [
          "graphical-session.target"
          "copyq.service"
        ];
      };
      Service = {
        # The credential helper runs gcloud from the profile; copyq is there too.
        Environment = "PATH=${config.home.profileDirectory}/bin:/usr/bin:/bin";
        ExecStart = "${clipboardSync}/bin/spawnkit-clipboard serve";
        Restart = "always";
        RestartSec = 30;
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };
  };
}
