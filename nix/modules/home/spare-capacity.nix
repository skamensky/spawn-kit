{ config, lib, ... }:
let
  home = config.home.homeDirectory;
  # The runner, its task list and the instructions are one skill; this only keeps it running.
  runner = "${home}/repos/skamensky/personal-agent-customizations/skills/spare-capacity/scripts/spare.py";
in
{
  options.personal.spareCapacity.enable = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "Work through the spare-capacity backlog with unused Claude subscription while a plan is armed.";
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
        # mise for uv, the profile for claude and gcloud, as for radar.
        Environment = [
          "PATH=${home}/.local/share/mise/shims:${config.home.profileDirectory}/bin:${home}/.local/bin:/usr/local/bin:/usr/bin:/bin"
          "PYTHONDONTWRITEBYTECODE=1"
        ];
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
  };
}
