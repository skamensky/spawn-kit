{
  config,
  lib,
  pkgs,
  ...
}:
let
  stutter = pkgs.writers.writePython3Bin "spawnkit-stutter" {
    flakeIgnore = [ "E501" ];
    # iw, bluetoothctl and journalctl come from Ubuntu (absolute paths in the script); top from procps.
    makeWrapperArgs = [ "--prefix" "PATH" ":" "${pkgs.procps}/bin" ];
  } (builtins.readFile ./stutter-watch.py);
in
{
  options.personal.desktop.stutterWatch = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Record Bluetooth mouse stutters and display freezes in the background (spawnkit-stutter).";
  };
  # The mouse stutters in short sessions nobody can report as they happen. The watcher reads the
  # mouse's input reports (logind grants the seat's user access) and kwin's journal, and writes
  # a snapshot under ~/.local/state/spawnkit/stutter only when a freeze happens.
  config = lib.mkIf (config.personal.desktop.enable && config.personal.desktop.stutterWatch) {
    home.packages = [ stutter ];
    systemd.user.services.spawnkit-stutter = {
      Unit = {
        Description = "Record mouse stutters and display freezes";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      Service = {
        ExecStart = "${stutter}/bin/spawnkit-stutter run";
        Restart = "always";
        RestartSec = 30;
        Nice = 10;
        MemoryMax = "64M";
        CPUQuota = "10%";
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };
  };
}
