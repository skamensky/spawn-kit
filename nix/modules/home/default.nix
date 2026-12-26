{
  config,
  lib,
  pkgs,
  isNixOS ? false,
  ...
}:
{
  imports = [
    ./clients.nix
    ./virtualization.nix
    ./git.nix
    ./shell.nix
    ./certificate-policy.nix
    ./tools.nix
    ./eda.nix
    ./graphics.nix
    ./runtimes.nix
    ./repositories.nix
    ./assistants.nix
    ./claude-sessions.nix
    ./desktop.nix
    ./clipboard-sync.nix
    ./passwords.nix
    ./radar.nix
    ./google-cache.nix
    ./spare-capacity.nix
    ./arnona-bot.nix
    ./cloud-restore-test.nix
    ./facebook.nix
    ./keyboard-remote.nix
    ./disk-usage.nix
    ./stutter-watch.nix
    ./events.nix
    ./plasma.nix
    ./notes.nix
    ./wallpaper.nix
  ];
  options.personal = {
    profile = lib.mkOption { type = lib.types.str; };
    environment = lib.mkOption {
      type = lib.types.enum [
        "linux"
        "wsl"
      ];
      default = "linux";
    };
  };
  config = {
    programs.home-manager.enable = true;
    targets.genericLinux.enable = !isNixOS;
    targets.genericLinux.gpu.enable = !isNixOS && config.personal.desktop.enable;
    xdg.enable = true;
    systemd.user.startServices = "sd-switch";
    nix.package = lib.mkDefault pkgs.nix;
    nix.settings.experimental-features = [
      "nix-command"
      "flakes"
    ];
    # Every switch adds a home-manager generation that pins its whole closure;
    # unpruned, ~380 of them held ~90 GiB of the store. Each morning drop
    # generations older than a week and collect the garbage they leave.
    nix.gc = {
      automatic = true;
      dates = "*-*-* 07:30:00";
      persistent = true;
      options = "--delete-older-than 7d";
    };
  };
}
