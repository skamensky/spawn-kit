{ config, lib, ... }:
let
  home = config.home.homeDirectory;
  cfg = config.personal.googleCache;
in
{
  options.personal.googleCache.account = lib.mkOption {
    type = lib.types.nullOr lib.types.str;
    default = null;
    description = "Google account whose mail, contacts and Drive file list are copied to the personal cloud's Postgres every five minutes. One machine only.";
  };
  config = lib.mkIf (cfg.account != null) {
    systemd.user.services.google-cache = {
      Unit = {
        Description = "Copy what is new in Gmail, contacts and Drive to the personal cloud";
        ConditionPathExists = "${home}/repos/skamensky/personal-gcp/scripts/personal-secrets.py";
      };
      Service = {
        Type = "oneshot";
        # The credential helper runs gcloud and google-automation from the profile.
        Environment = [ "PATH=${config.home.profileDirectory}/bin:/usr/bin:/bin" ];
        # Ubuntu's Python: only the standard library is needed.
        ExecStart = "/usr/bin/python3 ${./google-cache.py} ${cfg.account}";
        # The first run downloads the whole mailbox and file list. A run that is cut short loses at most one batch.
        TimeoutStartSec = "6h";
        Nice = 10;
      };
    };
    systemd.user.timers.google-cache = {
      Unit.Description = "Copy what is new in Gmail, contacts and Drive every five minutes";
      Timer = {
        # The clock, not time since the last run: it also fires at once when the laptop wakes. A run
        # that takes longer simply swallows the ones it overlaps.
        OnCalendar = "*:0/5";
        AccuracySec = "10s";
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };
  };
}
