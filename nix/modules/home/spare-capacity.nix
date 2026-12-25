{ config, lib, ... }:
let
  home = config.home.homeDirectory;
  # The runner, its task list and the instructions are one skill; this only keeps it running.
  runner = "${home}/repos/skamensky/personal-agent-customizations/skills/spare-capacity/scripts/spare.py";
  # mise for uv, the profile for claude and gcloud, as for radar.
  environment = [
    "PATH=${home}/.local/share/mise/shims:${config.home.profileDirectory}/bin:${home}/.local/bin:/usr/local/bin:/usr/bin:/bin"
    "PYTHONDONTWRITEBYTECODE=1"
  ];
in
{
  options.personal.spareCapacity.enable = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Work through the spare-capacity backlog with unused Claude subscription, by itself and while a plan is armed.";
  };
  config = lib.mkIf config.personal.spareCapacity.enable {
    # `spare.py start` writes a plan and restarts this. It exits at once when there is no plan, so at
    # login it only picks up one that a reboot cut short.
    systemd.user.services.spare-capacity = {
      Unit = {
        Description = "Spare Claude capacity: work through the backlog under the armed plan";
        ConditionPathExists = runner;
        StartLimitIntervalSec = 0;
      };
      Service = {
        Environment = environment;
        # Ubuntu's Python: the runner needs only the standard library.
        ExecStart = "/usr/bin/python3 ${runner} run";
        Restart = "on-failure";
        RestartSec = 60;
        # Tasks get 90 seconds to save what they have in hand.
        TimeoutStopSec = 120;
        Nice = 10;
      };
      Install.WantedBy = [ "default.target" ];
    };
    # At night the first call arms the plan and the later ones have a Claude agent check that the five-hour
    # windows really are being used. By day a call arms the day plan when the runner's mode is medium.
    systemd.user.services.spare-capacity-auto = {
      Unit = {
        Description = "Spare Claude capacity: arm what runs by itself, and have an agent check the night";
        ConditionPathExists = runner;
      };
      Service = {
        Type = "oneshot";
        Environment = environment;
        ExecStart = "/usr/bin/python3 ${runner} auto";
        TimeoutStartSec = "20min";
      };
    };
    systemd.user.timers.spare-capacity-auto = {
      Unit.Description = "Use up the five-hour Claude windows";
      Timer = {
        OnCalendar = [
          "*-*-* 23:00:00 Asia/Jerusalem"
          "*-*-* 23:30:00 Asia/Jerusalem"
          "*-*-* 01,03,05:30:00 Asia/Jerusalem"
          "*-*-* 07..22:00,30:00 Asia/Jerusalem"
        ];
        AccuracySec = "1s";
        # A laptop that wakes during the night starts then.
        Persistent = true;
      };
      Install.WantedBy = [ "timers.target" ];
    };
  };
}
