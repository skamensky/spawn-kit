{
  config,
  lib,
  pkgs,
  ...
}:
let
  # The Personal Cloud keyboard on the phone, driven from here: type, send keys and combos, read the
  # focused field, switch language and search the phone's clipboard history. It reaches the keyboard's
  # socket on the phone through SSH; the pairing token lives in the state directory, never in the store.
  keyboardRemote = pkgs.writers.writePython3Bin "spawnkit-keyboard" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./keyboard-remote.py);
in
{
  config = lib.mkIf config.personal.desktop.enable {
    home.packages = [ keyboardRemote ];
  };
}
