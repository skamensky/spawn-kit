{
  config,
  lib,
  pkgs,
  ...
}:
let
  # Facebook as Shmuel (search, profiles, groups, posts) for agents: Playwright attaches over
  # DevTools to a dedicated Chrome profile, logged in once by hand. Facebook has no user search API.
  facebook = pkgs.writers.writePython3Bin "spawnkit-facebook" {
    libraries = [ pkgs.python3Packages.playwright ];
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./facebook.py);
in
{
  # It drives the desktop's google-chrome, which is only installed on x86_64 desktops.
  config = lib.mkIf (config.personal.desktop.enable && pkgs.stdenv.hostPlatform.isx86_64) {
    home.packages = [ facebook ];
  };
}
