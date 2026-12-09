{
  config,
  lib,
  pkgs,
  ...
}:
let
  # Nature photos from Wikimedia Commons' featured pictures, all freely licensed (CC BY, CC BY-SA);
  # each entry credits its author. These are Commons' 3840 px renderings. Commons re-renders them
  # with different bytes from one request to the next, so the pinned copies are served from this
  # repository's wallpapers-N release; to change the set, publish a new release and point url at it.
  photos = lib.imap0 (
    i: photo:
    photo
    // {
      path = pkgs.fetchurl {
        name = "wallpaper-${toString i}.jpg";
        inherit (photo) url hash;
      };
    }
  ) (lib.importJSON ./wallpapers.json);
  wallpaperTool = pkgs.writers.writePython3Bin "spawnkit-wallpaper" {
    flakeIgnore = [ "E501" ];
    makeWrapperArgs = [ "--set" "SPAWNKIT_WALLPAPERS" (pkgs.writeText "wallpapers.json" (builtins.toJSON photos)) ];
  } (builtins.readFile ./plasma-wallpaper.py);
  widget = pkgs.runCommand "tech.shmuel.wallpaper" { } ''
    dest=$out/share/plasma/plasmoids/tech.shmuel.wallpaper
    mkdir -p $(dirname $dest)
    cp -r --no-preserve=mode ${./plasma-wallpaper} $dest
    substituteInPlace $dest/contents/ui/main.qml --replace-fail @wallpaper@ ${wallpaperTool}/bin/spawnkit-wallpaper
    # The Spawnkit UI kit as a local directory import, as the stats widget carries it.
    cp -r --no-preserve=mode ${../../../scripts/spawnkit-ui/Spawnkit} $dest/contents/ui/Spawnkit
    sed -i 's/^import Spawnkit$/import "."/' $dest/contents/ui/Spawnkit/*.qml
  '';
in
{
  # A new nature wallpaper every day, with small desktop controls for the previous and next one.
  config = lib.mkIf (config.personal.desktop.enable && config.personal.desktop.plasma) {
    home.packages = [
      wallpaperTool
      widget
    ];
    # Top right of the 2048x1280 (scaled) laptop screen, clear of the bottom panel; the pill sits at
    # the right of this area and widens leftwards on hover.
    programs.plasma.desktop.widgets = [
      {
        name = "tech.shmuel.wallpaper";
        position = {
          horizontal = 1708;
          vertical = 16;
        };
        size = {
          width = 320;
          height = 56;
        };
      }
    ];
    systemd.user.services.spawnkit-wallpaper = {
      Unit = {
        Description = "Daily nature wallpaper";
        After = [ "plasma-plasmashell.service" ];
        PartOf = [ "graphical-session.target" ];
      };
      Service = {
        Type = "oneshot";
        ExecStart = "${wallpaperTool}/bin/spawnkit-wallpaper daily";
      };
      Install.WantedBy = [ "plasma-workspace.target" ];
    };
    systemd.user.timers.spawnkit-wallpaper = {
      Unit.Description = "Daily nature wallpaper";
      Timer = {
        OnCalendar = "daily";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };
  };
}
