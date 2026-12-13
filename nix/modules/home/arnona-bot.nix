{
  config,
  lib,
  ...
}:
let
  home = config.home.homeDirectory;
  # arnona-bot is its own project (Tel Aviv Digitel arnona, parking and towed cars, Mei Avivim
  # water); this only runs it from its checkout with its own node_modules.
  checkout = "${home}/repos/skamensky/arnona-bot";
  # mise for node and Python (the personal-secrets helper), the profile for google-automation.
  path = "PATH=${home}/.local/share/mise/shims:${config.home.profileDirectory}/bin:/usr/local/bin:/usr/bin:/bin";
in
{
  options.personal.arnonaBot.enable = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Keep the Digitel session alive and snapshot arnona, parking tickets and towed cars.";
  };
  config = lib.mkIf config.personal.arnonaBot.enable {
    # Signs in again only when the saved session lapsed (ID from personal-secrets, the code from
    # Gmail), so nobody has to type credentials; then writes snapshots/latest-city-status.json.
    systemd.user.services.arnona-bot-refresh = {
      Unit = {
        Description = "arnona-bot: keep Digitel signed in and read arnona and parking";
        ConditionPathExists = "${checkout}/node_modules/playwright";
      };
      Service = {
        Type = "oneshot";
        Environment = [ path ];
        WorkingDirectory = checkout;
        ExecStart = "${home}/.local/share/mise/shims/node ${checkout}/bin/arnona-bot.js refresh";
        TimeoutStartSec = "15min";
      };
    };
    systemd.user.timers.arnona-bot-refresh = {
      Unit.Description = "Refresh the Digitel session often enough that it never lapses";
      Timer = {
        OnCalendar = "*-*-* 00/4:20:00 Asia/Jerusalem";
        # A run missed while the laptop slept runs on the next wake.
        Persistent = true;
        RandomizedDelaySec = "10min";
      };
      Install.WantedBy = [ "timers.target" ];
    };
  };
}
