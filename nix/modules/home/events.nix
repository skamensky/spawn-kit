{
  config,
  lib,
  pkgs,
  ...
}:
let
  events = pkgs.writers.writePython3Bin "spawnkit-events" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./spawnkit-events.py);
in
{
  # Spawnkit's event bus: a module subscribes a hook to an event by name, and whatever
  # causes the event emits it (`spawnkit-events emit <event>`, or the
  # spawnkit-event@<event> user unit from a root service), without knowing who listens.
  options.personal.events = lib.mkOption {
    type = lib.types.attrsOf (lib.types.attrsOf lib.types.lines);
    default = { };
    example = {
      rtx-release."50-ptyxis" = "systemctl --user restart ptyxis.service";
    };
    description = ''
      Hooks subscribed to Spawnkit events: event name, then hook name, then a shell
      script. An event runs its hooks in hook-name order, so a numeric prefix orders them.
    '';
  };
  config = {
    home.packages = [ events ];
    xdg.configFile = lib.listToAttrs (
      lib.concatLists (
        lib.mapAttrsToList (
          event: hooks:
          lib.mapAttrsToList (
            hook: script:
            lib.nameValuePair "spawnkit/events/${event}/${hook}" {
              source = pkgs.writeShellScript "spawnkit-${event}-${hook}" script;
            }
          ) hooks
        ) config.personal.events
      )
    );
    systemd.user.services."spawnkit-event@" = {
      Unit.Description = "Spawnkit event %i: run the hooks subscribed to it";
      Service = {
        Type = "oneshot";
        ExecStart = "${events}/bin/spawnkit-events emit %i";
      };
    };
  };
}
