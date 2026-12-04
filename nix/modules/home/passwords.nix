# The password picker (passwords.py): Ctrl+Alt+P opens a search over every login and key in the
# personal-secrets bundle and types the chosen password into the field it was opened over. The bundle is pulled every half hour
# into the Secret Service keyring; the picker runs for the whole session and only hides, so it
# shows at once. It runs under Ubuntu's Python, whose PySide6 uses Plasma's own Qt and theme.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  name = "tech.shmuel.passwords";
  share = pkgs.runCommand "spawnkit-passwords-share" { } ''
    mkdir -p $out
    cp ${./passwords.py} $out/passwords.py
    cp ${./passwords.qml} $out/passwords.qml
    cp -r ${../../../scripts/spawnkit-ui/Spawnkit} $out/Spawnkit
  '';
  # show goes straight to the running picker over D-Bus, without starting Python.
  passwords = pkgs.writeShellScriptBin "spawnkit-passwords" ''
    if [ "$#" -eq 1 ] && [ "$1" = show ]; then
      /usr/bin/busctl --user call ${name} /passwords ${name} Show && echo '{"shown": true}'
      exit
    fi
    export SPAWNKIT_PASSWORDS_QML=${share}/passwords.qml SPAWNKIT_UI=${share}
    export PATH=${pkgs.wl-clipboard}/bin:$PATH
    exec /usr/bin/python3 -I ${share}/passwords.py "$@"
  '';
in
{
  options.personal.desktop.passwords = lib.mkOption {
    type = lib.types.bool;
    default = false;
    description = "The Ctrl+Alt+P password picker over the personal-secrets bundle (spawnkit-passwords).";
  };
  config = lib.mkIf (config.personal.desktop.enable && config.personal.desktop.plasma && config.personal.desktop.passwords) {
    home.packages = [ passwords ];
    systemd.user.services.spawnkit-passwords = {
      Unit = {
        Description = "Password picker";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      Service = {
        Type = "dbus";
        BusName = name;
        # spawnkit-paste (desktop.nix) presses Ctrl+V in the window the picker was opened over.
        Environment = "PATH=${config.home.profileDirectory}/bin:/usr/bin:/bin";
        ExecStart = "${passwords}/bin/spawnkit-passwords serve";
        Restart = "on-failure";
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };
    # The first Show after a crash or before login finishes starts the picker.
    xdg.dataFile."dbus-1/services/${name}.service".text = ''
      [D-BUS Service]
      Name=${name}
      Exec=/bin/false
      SystemdService=spawnkit-passwords.service
    '';
    systemd.user.services.spawnkit-passwords-sync = {
      Unit = {
        Description = "Pull logins and keys from personal-secrets into the password picker";
        After = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        # The credential helper runs gcloud from the profile.
        Environment = "PATH=${config.home.profileDirectory}/bin:/usr/bin:/bin";
        ExecStart = "${passwords}/bin/spawnkit-passwords sync";
      };
    };
    systemd.user.timers.spawnkit-passwords-sync = {
      Unit.Description = "Pull passwords from personal-secrets every half hour";
      Timer = {
        OnStartupSec = "1min";
        OnUnitActiveSec = "30min";
      };
      Install.WantedBy = [ "timers.target" ];
    };
    xdg.desktopEntries.spawnkit-passwords = {
      name = "Passwords";
      comment = "Search logins and keys and type a password into the focused field";
      exec = "spawnkit-passwords show";
      icon = "dialog-password";
      categories = [ "Utility" ];
      settings.Keywords = "password;login;secret;key;token;";
    };
    programs.plasma.hotkeys.commands.spawnkit-passwords = {
      name = "Passwords";
      key = "Ctrl+Alt+P";
      command = "${passwords}/bin/spawnkit-passwords show";
    };
    programs.plasma.window-rules = [
      {
        description = "Password picker";
        match.window-class = {
          value = "spawnkit-passwords";
          type = "exact";
          match-whole = false;
        };
        apply = {
          # Opened by a global shortcut, so it carries no activation token: focus it regardless.
          fsplevel = { value = 0; apply = "force"; };
          skiptaskbar = { value = true; apply = "force"; };
          skipswitcher = { value = true; apply = "force"; };
          skippager = { value = true; apply = "force"; };
          placement = { value = 5; apply = "force"; }; # centered
        };
      }
    ];
  };
}
