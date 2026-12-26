{ config, lib, ... }:
let
  home = config.home.homeDirectory;
  checkout = "${home}/repos/skamensky/safe-phone/infra/oracle";
in
{
  options.personal.cloudRestoreTest.enable = lib.mkEnableOption "the monthly test that the personal cloud's backup restores";
  config = lib.mkIf config.personal.cloudRestoreTest.enable {
    # Restores the newest backup into throwaway containers here, compares every table and file with the
    # backup's own list, and removes them. radar's `backup` source reads the proof file and speaks up when
    # it is too old, so a failing or never-running test is noticed.
    systemd.user.services.cloud-restore-test = {
      Unit = {
        Description = "Restore the personal cloud's newest backup and compare it";
        ConditionPathExists = "${checkout}/restore.sh";
      };
      Service = {
        Type = "oneshot";
        # gcloud from the profile, docker from Ubuntu.
        Environment = [ "PATH=${config.home.profileDirectory}/bin:/usr/local/bin:/usr/bin:/bin" ];
        WorkingDirectory = checkout;
        ExecStart = "${checkout}/restore.sh --local";
        # %S is ~/.local/state here.
        StateDirectory = "cloud-restore-test";
        ExecStartPost = "/usr/bin/touch %S/cloud-restore-test/ok";
        TimeoutStartSec = "3h";
        Nice = 10;
      };
    };
    systemd.user.timers.cloud-restore-test = {
      Unit.Description = "Test the personal cloud's backup every month";
      Timer = {
        OnCalendar = "*-*-02 12:00:00 Asia/Jerusalem";
        # A run missed while the laptop slept runs on the next wake.
        Persistent = true;
        RandomizedDelaySec = "1h";
      };
      Install.WantedBy = [ "timers.target" ];
    };
  };
}
