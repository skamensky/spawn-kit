{
  config,
  lib,
  pkgs,
  inputs,
  ...
}:
let
  # vinceliuice's Plasma 6 themes, which nixpkgs dropped with Plasma 5. Their installers
  # write to $HOME; run them in the build and keep the data they lay down.
  vinceliuiceKde =
    name: rev: hash:
    pkgs.stdenvNoCC.mkDerivation {
      pname = lib.toLower name;
      version = "0-unstable-${builtins.substring 0 7 rev}";
      src = pkgs.fetchFromGitHub {
        owner = "vinceliuice";
        repo = name;
        inherit rev hash;
      };
      installPhase = ''
        # The installers take the theme name from $name, which stdenv sets to the derivation name.
        unset name
        export HOME=$PWD/home
        patchShebangs install.sh
        ./install.sh
        mkdir -p $out/share
        cp -r $HOME/.local/share/. $out/share/
        cp -r $HOME/.config/Kvantum $out/share/
      '';
    };
  # Plasma 6 finds a global or desktop theme only through metadata.json; these packages still
  # ship Plasma 5's metadata.desktop. Their contents otherwise load unchanged.
  withPlasma6Metadata =
    pkg:
    pkgs.runCommand "${pkg.name}-plasma6" { nativeBuildInputs = [ pkgs.jq ]; } ''
      # Copies, not symlinks: KPackage ignores files that resolve outside the package.
      cp -r --no-preserve=mode ${pkg} $out
      for kind in look-and-feel:Plasma/LookAndFeel desktoptheme:Plasma/Theme; do
        for d in $out/share/plasma/''${kind%%:*}/*/; do
          [ -e $d/metadata.json ] || [ ! -e $d/metadata.desktop ] && continue
          jq -n --arg id "$(basename $d)" --arg name "$(sed -n 's/^Name=//p' $d/metadata.desktop | head -1)" \
            --arg structure "''${kind#*:}" \
            '{KPackageStructure: $structure, "X-Plasma-APIVersion": "2", KPlugin: {Id: $id, Name: $name}}' > $d/metadata.json
        done
      done
    '';
  layan = vinceliuiceKde "Layan-kde" "a0b6a4956022276aee33309b2e07d1d0ef3db30c" "sha256-gy3sHVoCo4q7ihFuLvQEil7t4GdrbcfatOulAy2MZ9U=";
  colloid = vinceliuiceKde "Colloid-kde" "b768904d10ba9fcb95abfb59538eab100b1fed1e" "sha256-CWa6HnMP042jh573/x7WxYyRScN/l+jjCasiaBODljA=";
  orchis = vinceliuiceKde "Orchis-kde" "b2a96919eee40264e79db402b915f926436100ad" "sha256-mO1AVrnXNdg3Rftj0cQWef/RrBgSDy5kaMHagwKywEo=";
  graphite = vinceliuiceKde "Graphite-kde-theme" "5eb5020c327e133ff147cf1f47b5ab2807f11ae3" "sha256-M/5XdWcMQRhFl1Hm8c0S9TKb0EoGTaJAuySl7LRNDos=";

  # Twenty of the most downloaded global themes on store.kde.org that support Plasma 6.
  # kvantum names the Kvantum theme a look-and-feel's Kvantum widget style needs.
  # wallpaper names the theme's wallpaper package; full applies set it.
  theme = id: name: tone: author: lookandfeel: kvantum: wallpaper: description: {
    inherit id name tone author lookandfeel kvantum wallpaper description;
  };
  # WhatsApp (desktop.nix) and the Windows VM launcher, pinned to every task manager. Windows'
  # power actions live in its right-click menu.
  panelPins = [
    "applications:chrome-web.whatsapp.com__-Default.desktop"
    "applications:spawnkit-windows.desktop"
  ];
  catalog = [
    (theme "breeze-dark" "Breeze Dark" "dark" "KDE" "org.kde.breezedark.desktop" null null "Plasma's stock dark theme.")
    (theme "breeze-twilight" "Breeze Twilight" "dark" "KDE" "org.kde.breezetwilight.desktop" null null "Dark panels with light application windows.")
    (theme "sweet" "Sweet" "dark" "EliverLara" "com.github.eliverlara.sweet" "Sweet" null "Deep purple with pink and cyan accents; among the most downloaded.")
    (theme "layan" "Layan" "dark" "vinceliuice" "com.github.vinceliuice.Layan" "LayanDark" "Layan" "Flat dark theme with a soft blue-violet gradient accent.")
    (theme "layan-light" "Layan Light" "light" "vinceliuice" "com.github.vinceliuice.Layan-light" "Layan" "Layan-light" "Layan's light variant.")
    (theme "whitesur-dark" "WhiteSur Dark" "dark" "vinceliuice" "com.github.vinceliuice.WhiteSur-dark" "WhiteSurDark" "WhiteSur-dark" "macOS Big Sur style, dark.")
    (theme "whitesur" "WhiteSur" "light" "vinceliuice" "com.github.vinceliuice.WhiteSur" "WhiteSur" "WhiteSur-light" "macOS Big Sur style, light.")
    (theme "orchis-dark" "Orchis Dark" "dark" "vinceliuice" "com.github.vinceliuice.Orchis-dark" "OrchisDark" "Orchis" "Material-inspired with rounded surfaces.")
    (theme "colloid-dark" "Colloid Dark" "dark" "vinceliuice" "com.github.vinceliuice.Colloid-dark" "ColloidDark" "Colloid-dark" "Clean, low-contrast dark theme.")
    (theme "colloid-nord" "Colloid Nord" "dark" "vinceliuice" "com.github.vinceliuice.Colloid-dark-nord" "ColloidNordDark" "Colloid-dark-nord" "Colloid with the Nord palette.")
    (theme "graphite-dark" "Graphite Dark" "dark" "vinceliuice" "com.github.vinceliuice.Graphite-dark" "GraphiteDark" "Graphite-dark" "Monochrome greys, almost no colour.")
    (theme "nordic" "Nordic" "dark" "EliverLara" "Nordic" "Nordic" "Nordic" "Nord palette, dark blue-grey.")
    (theme "nordic-darker" "Nordic Darker" "dark" "EliverLara" "Nordic-darker" "Nordic-Darker" "Nordic" "Nordic with near-black surfaces.")
    (theme "utterly-nord" "Utterly Nord" "dark" "HimDek" "Utterly-Nord" "Utterly-Nord" "Utterly-Nord" "Nord palette with translucent, rounded panels.")
    (theme "dracula" "Dracula" "dark" "Dracula" "Dracula" "Dracula" null "The Dracula palette: purple, pink and green on charcoal.")
    (theme "catppuccin-mocha" "Catppuccin Mocha" "dark" "Catppuccin" "Catppuccin-Mocha-Mauve" null null "Pastel colours on a dark base.")
    (theme "catppuccin-latte" "Catppuccin Latte" "light" "Catppuccin" "Catppuccin-Latte-Mauve" null null "Catppuccin's light flavour.")
    (theme "qogir-dark" "Qogir Dark" "dark" "vinceliuice" "com.github.vinceliuice.Qogir-dark" "Qogir-dark" "Qogir-dark" "Flat theme with a blue accent.")
    (theme "arc-dark" "Arc Dark" "dark" "varlesh" "com.github.varlesh.arc-dark" "ArcDark" "Arc-Dark" "The classic Arc look with transparent elements.")
    (theme "materia-dark" "Materia Dark" "dark" "varlesh" "com.github.varlesh.materia-dark" "MateriaDark" "Materia-Dark" "Google Material Design, dark.")
  ];
  # Layan Dark with see-through Qt windows (Dolphin's file view included) and menus; KWin's
  # blur shows the wallpaper through.
  layanGlass = pkgs.runCommand "kvantum-layan-glass" { } ''
    mkdir -p $out/share/Kvantum/LayanGlass
    cp ${layan}/share/Kvantum/Layan/LayanDark.svg $out/share/Kvantum/LayanGlass/LayanGlass.svg
    sed -e 's/^reduce_window_opacity=.*/reduce_window_opacity=30/' -e 's/^reduce_menu_opacity=.*/reduce_menu_opacity=15/' \
      ${layan}/share/Kvantum/Layan/LayanDark.kvconfig > $out/share/Kvantum/LayanGlass/LayanGlass.kvconfig
  '';
  # Windows 11 style cursors, which the Fluent icon theme's source ships prebuilt but nixpkgs
  # does not install.
  fluentCursors = pkgs.runCommand "fluent-cursors" { } ''
    mkdir -p $out/share/icons
    cp -r ${pkgs.fluent-icon-theme.src}/cursors/dist $out/share/icons/Fluent-cursors
    chmod -R u+w $out
    sed -i 's/^Name=.*/Name=Fluent Cursors/' $out/share/icons/Fluent-cursors/index.theme
  '';
  # Fluent's dark Windows 11 style icons for folders, devices and actions, with each application's
  # own icon: Fluent's restyled app icons (a flat Chrome, for one) are left out.
  fluentRealApps = pkgs.runCommand "fluent-dark-real-apps" { } ''
    src=${pkgs.fluent-icon-theme}/share/icons/Fluent-dark
    dest=$out/share/icons/Fluent-dark-real-apps
    for dir in $(cd $src && find -L . -mindepth 2 -maxdepth 2 -type d ! -name apps); do
      mkdir -p $dest/$(dirname $dir)
      ln -s $(readlink -f $src/$dir) $dest/$dir
    done
    for dir in $(cd $src && find -L . -mindepth 2 -maxdepth 2 -type d -path './symbolic/apps'); do
      ln -s $(readlink -f $src/$dir) $dest/$dir
    done
    # Each folder is a link into Fluent; one whose contents change becomes a folder of links.
    own() {
      [ -L $1 ] || return 0
      local real=$(readlink -f $1)
      rm $1
      mkdir $1
      ln -s $real/* $1/
    }
    # Fluent marks a connected Bluetooth device with dots on either side of the rune; the panel's
    # Bluetooth applet shows its plain rune instead (switched off keeps its own icon).
    for panel in $dest/*/panel; do
      [ -e $panel/network-bluetooth.svg ] || continue
      own $panel
      for name in network-bluetooth-activated network-bluetooth-activated-symbolic; do
        ln -sfn $(readlink -f $panel/network-bluetooth.svg) $panel/$name.svg
      done
    done
    # Applications whose launcher name Fluent also draws as a small one-colour glyph for the tray
    # or for menus. With no apps folder in this theme, KDE answers the launcher and the task
    # manager from that glyph at every size before it reaches the application's own icon in
    # hicolor or Breeze (VLC showed as a grey outline of its cone), so the glyphs are left out:
    # VLC, Konsole, System Settings, Klipper and the software updater.
    for name in vlc utilities-terminal preferences-system klipper system-software-update; do
      for glyph in $dest/*/*/$name.svg; do
        [ -e $glyph ] || continue
        own $(dirname $glyph)
        rm $glyph
      done
    done
    # The software updater also needs its icon named here: with the glyph gone, KDE shortens
    # the name to Fluent's "system" (a computer) before it looks in Breeze.
    mkdir -p $dest/scalable/apps
    ln -s ${pkgs.kdePackages.breeze-icons}/share/icons/breeze-dark/apps/48/system-software-update.svg $dest/scalable/apps/
    test -e $dest/scalable/apps/system-software-update.svg
    sed -e 's/^Name=.*/Name=Fluent dark (application icons)/' -e 's/^Inherits=.*/Inherits=hicolor,breeze-dark/' \
      $src/index.theme > $dest/index.theme
  '';
  # Reads the Google calendars into a local copy for the panel clock (tech.shmuel.clock).
  calendarSync = pkgs.writers.writePython3Bin "spawnkit-calendar" {
    flakeIgnore = [ "E501" ];
    makeWrapperArgs = [ "--set" "SPAWNKIT_CALENDAR_ACCOUNT" "shmuelkamensky@gmail.com" ];
  } (builtins.readFile ./plasma-calendar.py);
  # Panel widgets: KPackage reads them from share/plasma/plasmoids in the profile.
  plasmoid =
    id: src: substitutions:
    pkgs.runCommand id { } ''
      mkdir -p $out/share/plasma/plasmoids
      cp -r --no-preserve=mode ${src} $out/share/plasma/plasmoids/${id}
      ${lib.concatMapStrings (
        name: "substituteInPlace $out/share/plasma/plasmoids/${id}/contents/ui/main.qml --replace-fail @${name}@ ${substitutions.${name}}\n"
      ) (builtins.attrNames substitutions)}
    '';
  # The source of the Start menu and panel forks below. Pinned to Ubuntu's Plasma (6.6.6): move
  # it with Ubuntu's Plasma, whose private QML modules they import.
  plasmaDesktop = pkgs.fetchurl {
    url = "mirror://kde/stable/plasma/6.6.6/plasma-desktop-6.6.6.tar.xz";
    hash = "sha256-268SrI3PihK6PqCXwR5x6Ea+SzZzfvYkIOEc83pPY44=";
  };
  # Plasma's Start menu (Kickoff) without its Places tab, which it has no option to hide. Kickoff
  # is pure QML compiled into a plugin; this repackages that QML as a plain plasmoid.
  kickoffWidget =
    let
      id = "tech.shmuel.kickoff";
    in
    pkgs.runCommand id { nativeBuildInputs = [ pkgs.jq ]; } ''
      tar -xJf ${plasmaDesktop} plasma-desktop-6.6.6/applets/kickoff
      src=plasma-desktop-6.6.6/applets/kickoff
      patch -d $src -p1 < ${./plasma-kickoff.patch}
      dest=$out/share/plasma/plasmoids/${id}
      mkdir -p $dest/contents/ui/code $dest/contents/config
      cp $src/*.qml $dest/contents/ui/
      mv $dest/contents/ui/config.qml $dest/contents/config/
      cp $src/main.xml $dest/contents/config/
      cp $src/code/tools.js $dest/contents/ui/code/
      # The plugin build registers these two as singletons; a plain directory needs a qmldir.
      (
        cd $dest/contents/ui
        for f in *.qml; do
          case $f in
            main.qml) ;;
            KickoffSingleton.qml|ActionMenu.qml) echo "singleton ''${f%.qml} 1.0 $f" ;;
            *) echo "''${f%.qml} 1.0 $f" ;;
          esac
        done
      ) > $dest/contents/ui/qmldir
      jq --arg id ${id} '.KPackageStructure = "Plasma/Applet"
        | .KPlugin |= (with_entries(select(.key | startswith("Name[") | not)) | .Id = $id | .Name = "Start menu")' \
        $src/metadata.json > $dest/metadata.json
    '';
  # Repackages a Plasma applet or containment whose QML upstream compiles into a plugin (with a
  # generated C++ class and nothing else) as a plain KPackage under a tech.shmuel id, with a
  # Spawnkit patch. Each is pinned to the Ubuntu package version it was cut from: move it with
  # that package, whose private QML modules it imports.
  qmlFork =
    {
      id,
      name,
      src,
      dir,
      qml,
      patch,
    }:
    pkgs.runCommand id { nativeBuildInputs = [ pkgs.jq ]; } ''
      tar -xJf ${src} ${dir}
      patch -d ${dir} -p1 < ${patch}
      dest=$out/share/plasma/plasmoids/${id}
      mkdir -p $dest/contents/ui $dest/contents/config
      cp ${lib.concatMapStringsSep " " (f: "${dir}/${f}") qml} $dest/contents/ui/
      cp ${dir}/main.xml $dest/contents/config/
      jq --arg id ${id} --arg name ${lib.escapeShellArg name} '.KPackageStructure = "Plasma/Applet"
        | .KPlugin |= (with_entries(select(.key | startswith("Name[") | not)) | .Id = $id | .Name = $name)' \
        ${dir}/metadata.json > $dest/metadata.json
    '';
  # Plasma's panel containment (org.kde.panel): a press on the panel's bare background closes
  # the open popup. libplasma loads the QML alone as a generic containment.
  panelContainment = qmlFork {
    id = "tech.shmuel.panel";
    name = "Spawnkit panel";
    src = plasmaDesktop;
    dir = "plasma-desktop-6.6.6/containments/panel";
    qml = [ "*.qml" "LayoutManager.js" ];
    patch = ./plasma-panel.patch;
  };
  # Reads and sets Wi-Fi power saving on every saved network; the network applet's footer switch
  # calls it. nmcli is the host's, to match its NetworkManager.
  wifiTool = pkgs.writers.writePython3Bin "spawnkit-wifi" {
    flakeIgnore = [ "E501" ];
    makeWrapperArgs = [ "--prefix" "PATH" ":" (lib.makeBinPath [ pkgs.iw ]) ];
  } (builtins.readFile ./plasma-wifi.py);
  # Plasma's network applet (plasma-nm 6.6.6, from Ubuntu) and Bluetooth applet (bluedevil 6.6.4)
  # with the volume popup's Keep open pin in their toolbars. The network applet also has a
  # Wi-Fi power saving switch in its footer (spawnkit-wifi).
  networkWidget = (qmlFork {
    id = "tech.shmuel.networkmanagement";
    name = "Networks";
    src = pkgs.fetchurl {
      url = "mirror://kde/stable/plasma/6.6.6/plasma-nm-6.6.6.tar.xz";
      hash = "sha256-lBa/DfClIpIMK4LkPP16AJyhLp4tF5XG6NOOOABL7EA=";
    };
    dir = "plasma-nm-6.6.6/applet";
    qml = [ "*.qml" ];
    patch = ./plasma-networkmanagement.patch;
  }).overrideAttrs (old: {
    buildCommand = old.buildCommand + ''
      substituteInPlace $out/share/plasma/plasmoids/tech.shmuel.networkmanagement/contents/ui/PopupDialog.qml \
        --replace-fail @wifi@ ${wifiTool}/bin/spawnkit-wifi
    '';
  });
  # Finds paired devices whose pairing changed on the device's side and re-pairs them; the
  # Bluetooth applet's Re-pair button calls it.
  bluetoothTool = pkgs.writers.writePython3Bin "spawnkit-bluetooth" {
    libraries = [ pkgs.python3Packages.dbus-next ];
    flakeIgnore = [ "E501" "W503" ];
  } (builtins.readFile ./plasma-bluetooth.py);
  bluetoothWidget = (qmlFork {
    id = "tech.shmuel.bluetooth";
    name = "Bluetooth";
    src = pkgs.fetchurl {
      url = "mirror://kde/stable/plasma/6.6.4/bluedevil-6.6.4.tar.xz";
      hash = "sha256-10o2fEUgja7Qwvryr+6qfOCmcgnILwU4XMQ+d+jDf78=";
    };
    dir = "bluedevil-6.6.4/src/applet";
    qml = [ "qml/*.qml" ];
    patch = ./plasma-bluetooth.patch;
  }).overrideAttrs (old: {
    buildCommand = old.buildCommand + ''
      substituteInPlace $out/share/plasma/plasmoids/tech.shmuel.bluetooth/contents/ui/FullRepresentation.qml \
        --replace-fail @bluetooth@ ${bluetoothTool}/bin/spawnkit-bluetooth
    '';
  });
  # Windows' Snap Assist (kwin-snap-assist/contents/ui/main.qml): after a window snaps to half
  # the screen, the other windows are offered for the free half. It is a declarative KWin
  # effect, not a KWin script: on Wayland only the active surface gets keyboard input, so a
  # script's own window never sees Escape or the arrows, while an active effect grabs them.
  snapAssist = pkgs.runCommand "kwin-snap-assist" { } ''
    mkdir -p $out/share/kwin/effects
    cp -r ${./kwin-snap-assist} $out/share/kwin/effects/tech.shmuel.snapassist
  '';
  # Unread counts on task manager icons for web apps that show them only inside the page
  # (WhatsApp, read through its window's DevTools port).
  appBadges = pkgs.writers.writePython3Bin "spawnkit-badges" {
    libraries = [
      pkgs.python3Packages.dbus-next
      pkgs.python3Packages.websockets
    ];
    # dbus-next reads D-Bus signatures from annotations ("s"), which flake8 takes for names.
    flakeIgnore = [ "E501" "F821" "F722" ];
  } (builtins.readFile ./plasma-badges.py);
  # Application search for the Start menu and KRunner, in place of Plasma's own: apps rank by
  # how their name matches and by which app was launched after typing the same thing.
  appSearch = pkgs.writers.writePython3Bin "spawnkit-search" {
    libraries = [ pkgs.python3Packages.dbus-next ];
    flakeIgnore = [ "E501" "F821" "F722" "W503" ];
  } (builtins.readFile ./plasma-search.py);
  # Keeps a GApplication service resident after its last window closes (see the C source).
  gapplicationHold = pkgs.runCommandCC "gapplication-hold" { hardeningDisable = [ "all" ]; } ''
    mkdir -p $out/lib
    $CC -shared -fPIC -O2 -nostdlib -o $out/lib/gapplication-hold.so ${./gapplication-hold.c}
  '';
  # Hides Places entries and sections (Dolphin's panel and KDE's file dialogs).
  placesTool = pkgs.writers.writePython3Bin "spawnkit-places" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./plasma-places.py);
  batteryWidget = plasmoid "tech.shmuel.battery" ./plasma-battery { };
  languageWidget = plasmoid "tech.shmuel.language" ./plasma-language { };
  # ExpressVPN's state, connect, disconnect and locations, and Tailscale's state, as JSON.
  vpnTool = pkgs.writers.writePython3Bin "spawnkit-vpn" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./plasma-vpn.py);
  vpnWidget = plasmoid "tech.shmuel.vpn" ./plasma-vpn { vpn = "${vpnTool}/bin/spawnkit-vpn"; };
  # Processor, graphics, memory, swap, temperature and disk use as JSON, for the stats widget and agents.
  statsTool = pkgs.writers.writePython3Bin "spawnkit-stats" {
    flakeIgnore = [ "E501" ];
    makeWrapperArgs = [ "--prefix" "PATH" ":" (lib.makeBinPath [ pkgs.pciutils ]) ];
  } (builtins.readFile ./plasma-stats.py);
  # Ctrl+Shift+Esc (plasma-task-manager.py): a resident daemon, locked in RAM, that shows the panel's
  # process window, or its own rescue window of the busiest processes when memory has run out. It
  # runs under Ubuntu's Python, whose PySide6 uses Plasma's own Qt; spawnkit-stats' reader sits
  # beside it as a module.
  taskManagerShare = pkgs.runCommand "spawnkit-task-manager-share" { } ''
    mkdir -p $out
    cp ${./plasma-task-manager.py} $out/plasma-task-manager.py
    cp ${./plasma-stats.py} $out/spawnkit_stats.py
  '';
  taskManagerTool = pkgs.writeShellScriptBin "spawnkit-task-manager" ''
    exec /usr/bin/python3 -I ${taskManagerShare}/plasma-task-manager.py "$@"
  '';
  # The stats widget carries the Spawnkit UI components (Theme, Chip, SectionLabel, Spinner) as a
  # local directory import, since plasmashell has no import path for the Spawnkit module.
  statsWidget = (plasmoid "tech.shmuel.stats" ./plasma-stats { stats = "${statsTool}/bin/spawnkit-stats"; }).overrideAttrs (old: {
    buildCommand = old.buildCommand + ''
      ui=$out/share/plasma/plasmoids/tech.shmuel.stats/contents/ui
      cp -r --no-preserve=mode ${../../../scripts/spawnkit-ui/Spawnkit} $ui/Spawnkit
      sed -i 's/^import Spawnkit$/import "."/' $ui/Spawnkit/*.qml
    '';
  });
  # The Start menu's icon: a penguin on a rounded tile in Layan's colours. Fluent's start-here
  # is the Windows logo, which reads as one more window button.
  startIcon = pkgs.runCommand "spawnkit-start-icon" { } ''
    install -Dm644 ${./plasma-start-icon.svg} $out/share/icons/hicolor/scalable/apps/spawnkit-start.svg
  '';
  clockWidget = plasmoid "tech.shmuel.clock" ./plasma-clock { calendar = "${calendarSync}/bin/spawnkit-calendar"; };
  plasmaTheme = pkgs.writers.writePython3Bin "spawnkit-plasma-theme" {
    flakeIgnore = [ "E501" ];
    makeWrapperArgs = [
      "--set" "SPAWNKIT_PLASMA_THEMES" (pkgs.writeText "plasma-themes.json" (builtins.toJSON catalog))
      "--set" "SPAWNKIT_PANEL_PINS" (lib.concatStringsSep "," panelPins)
    ];
  } (builtins.readFile ./plasma-theme.py);
  # plasma-manager writes its startup scripts with a #!/bin/sh shebang but bash's `trap ... ERR`;
  # Ubuntu's /bin/sh is dash, which prints "trap: ERR: bad trap" and never notices a failed
  # layout script. Its startup module is self-contained, so swap in a copy that runs under bash.
  # Fails loudly once upstream changes the shebang.
  plasmaManagerStartup = "${inputs.plasma-manager}/modules/startup.nix";
  plasmaManagerStartupText = builtins.readFile plasmaManagerStartup;
  plasmaManagerStartupBash =
    assert lib.assertMsg (lib.hasInfix "#!/bin/sh" plasmaManagerStartupText)
      "plasma-manager's startup.nix no longer uses #!/bin/sh; drop the bash override in plasma.nix";
    builtins.toFile "plasma-manager-startup.nix"
      (builtins.replaceStrings [ "#!/bin/sh" ] [ "#!/usr/bin/env bash" ] plasmaManagerStartupText);
in
{
  imports = [
    inputs.plasma-manager.homeModules.plasma-manager
    plasmaManagerStartupBash
  ];
  disabledModules = [ plasmaManagerStartup ];
  # Plasma itself comes from Ubuntu (plasma in hosts/<profile>/system.yml); this declares
  # its look, panel and settings, and the theme gallery's candidates.
  options.personal.desktop.plasma = lib.mkEnableOption "KDE Plasma 6 settings and themes";
  # Start menu search: the app that a query, or any start of it, always ranks first.
  options.personal.desktop.searchPreferences = lib.mkOption {
    type = lib.types.attrsOf lib.types.str;
    default = { };
    example = {
      note = "org.kde.kate.desktop";
    };
  };
  config = lib.mkIf (config.personal.desktop.enable && config.personal.desktop.plasma) {
    programs.plasma = {
      enable = true;
      # English and Hebrew keyboard layouts; Super+Space switches (shortcuts below), as on GNOME.
      input.keyboard.layouts = [
        { layout = "us"; }
        { layout = "il"; }
      ];
      # No XKB switching option: with GNOME's grp:win_space_toggle, Super+Space would switch
      # twice, once in XKB and once through the shortcut below.
      input.keyboard.options = [ ];
      # Print selects a region; nothing is taken until Enter, which copies it to the
      # clipboard and closes Spectacle without saving a file.
      spectacle.shortcuts = {
        captureRectangularRegion = "Print";
        launch = [ ];
      };
      # Layan's soft dark palette with see-through windows, and Windows 11's icons and cursors.
      workspace = {
        colorScheme = "Layan";
        theme = "Layan";
        widgetStyle = "kvantum";
        iconTheme = "Fluent-dark-real-apps";
        cursor = {
          theme = "Fluent-cursors";
          size = 24;
        };
        windowDecorations = {
          library = "org.kde.kwin.aurorae";
          theme = "__aurorae__svg__Layan";
        };
      };
      # The session stays unlocked until an explicit lock or log out: no idle lock and no lock on
      # waking from sleep. PowerDevil (brightness keys, power) never suspends on idle either;
      # it still dims and turns off an idle screen.
      kscreenlocker = {
        autoLock = false;
        lockOnResume = false;
        timeout = 0;
      };
      powerdevil = lib.genAttrs [ "AC" "battery" "lowBattery" ] (_: {
        autoSuspend.action = "nothing";
      });
      configFile."Kvantum/kvantum.kvconfig".General.theme = "LayanGlass";
      kwin.effects = {
        blur.enable = true;
        translucency.enable = true;
      };
      # One bottom panel, as on Windows. Its right side holds only Wi-Fi, Bluetooth, sound, the battery
      # (while on battery), the clock with Google Calendar, and notifications; without a system tray,
      # applications' tray icons (CopyQ, Claude) have nowhere to appear, except Tailscale's, which has
      # its own widget.
      panels = [
        {
          location = "bottom";
          height = 44;
          opacity = "translucent";
          widgets = [
            {
              name = "tech.shmuel.kickoff";
              # No power buttons: sleep, restart, shut down and the session actions share
              # one Power menu.
              config.General = {
                icon = "spawnkit-start";
                primaryActions = 1;
                systemFavorites = "";
              };
            }
            # Plasma's icon-only task manager, forked by the plasma_taskmanager host role so
            # that a right click offers only Pin/Unpin and Close.
            {
              name = "tech.shmuel.taskmanager";
              config.General.launchers = [
                "preferred://filemanager"
                "preferred://browser"
              ]
              ++ panelPins;
            }
            "org.kde.plasma.marginsseparator"
            # Plasma's network applet (networkWidget, over plasma-nm from the base host role): pick
            # a Wi-Fi network, see the connection, toggle Wi-Fi and airplane mode, or switch Wi-Fi
            # power saving (spawnkit-wifi) in its footer.
            "tech.shmuel.networkmanagement"
            # Plasma's Bluetooth applet (bluetoothWidget, over bluedevil from the base host role):
            # connect and disconnect paired devices, pair new ones, re-pair a device whose pairing changed
            # on its side (spawnkit-bluetooth), or turn Bluetooth off.
            "tech.shmuel.bluetooth"
            # Plasma's volume applet (plasma-pa, installed by the base host role): output and
            # input volume, mute, per-application streams and the default device.
            {
              name = "org.kde.plasma.volume";
              # Its default popup (252 px) wraps the Applications tab and cuts stream names
              # such as "looking-glass-client · Looking Glass". Plasma keeps a popup's size in
              # the applet's root config group, which `config` (named groups only) cannot reach.
              extraConfig = ''
                (widget) => {
                  widget.currentConfigGroup = [];
                  widget.writeConfig("popupWidth", 460);
                  widget.writeConfig("popupHeight", 360);
                }
              '';
            }
            # The VPNs in use: `tailscale systray` (clients.nix) and ExpressVPN (its host role, over
            # spawnkit-vpn), each with its menu.
            "tech.shmuel.vpn"
            "tech.shmuel.battery"
            # The current layout: a click switches between two, or opens a menu of more.
            "tech.shmuel.language"
            # Processor, graphics, memory, swap and disk use in a card that opens on click.
            "tech.shmuel.stats"
            # The paired phone (shown only while connected): battery, texts, ring, send a file.
            "org.kde.kdeconnect"
            "tech.shmuel.clock"
            # Plasma's notifications, forked by the plasma_notifications host role so that every
            # notification, popup or in the history, has a Copy Text button.
            "tech.shmuel.notifications"
          ];
        }
      ];
      # Windows-style snapping: KWin's drag-to-edge halves and corner quarters, KZones' snap
      # layouts while dragging a window to the top, and Windows' Meta+arrow keys.
      configFile.kwinrc = {
        Plugins = {
          kzonesEnabled = true;
          "tech.shmuel.snapassistEnabled" = true;
          # KWin's bundled script: Meta+D (below) minimizes every window, and again restores them.
          minimizeallEnabled = true;
        };
        Effect-translucency = {
          Inactive = 92;
          MoveResize = 80;
        };
      };
      shortcuts.kwin = {
        # Meta+Up and Meta+Down belong to Snap Assist (kwin-snap-assist), which maximizes and
        # minimizes a free window and walks a snapped one between its half and its quarters.
        "Window Maximize" = [ ];
        "Window Minimize" = [ ];
        "Snap Assist Up" = "Meta+Up";
        "Snap Assist Down" = "Meta+Down";
        # As on Windows: Meta+D minimizes everything rather than peeking at the desktop, which
        # brings every window back as soon as anything is clicked.
        "Show Desktop" = [ ];
        MinimizeAll = "Meta+D";
        "Window Quick Tile Top" = [ ];
        "Window Quick Tile Bottom" = [ ];
        # KZones registers its actions in KWin's component and claims Super+Space by default;
        # the layout switcher gets it instead.
        "KZones: Snap all windows" = [ ];
      };
      shortcuts."KDE Keyboard Layout Switcher"."Switch to Next Keyboard Layout" = "Meta+Space";
      # Ditto's shortcut, as on GNOME (desktop.nix): Ctrl+` shows or hides CopyQ's history.
      # KWin matches the typed symbol, not the key, and Hebrew puts ; on the ` key.
      hotkeys.commands.copyq-toggle = {
        name = "CopyQ";
        keys = [
          "Ctrl+`"
          "Ctrl+;"
        ];
        command = "${pkgs.callPackage ./plasma-qt.nix { } pkgs.copyq}/bin/copyq toggle";
      };
      # Windows' Ctrl+Shift+Esc. The spawnkit-task-manager daemon reads the keys from the keyboards
      # itself, also while Citrix or the VM holds the keyboard and KWin's shortcuts are off; KWin's
      # binding keeps them from the focused window (Chrome opens its own task manager on them) and
      # asks the daemon over D-Bus, without starting Python, should the keyboard path be missing.
      hotkeys.commands.spawnkit-task-manager = {
        name = "Task Manager";
        key = "Ctrl+Shift+Esc";
        command = "/usr/bin/busctl --user --timeout=5 call tech.shmuel.TaskManager /tech/shmuel/TaskManager tech.shmuel.TaskManager Show s hotkey";
      };
      # Windows' title bar buttons: the window menu on the left, minimize, maximize and
      # close on the right (Layan's Aurorae theme defaults to macOS' left-hand set).
      kwin.titlebarButtons = {
        left = [ "more-window-actions" ];
        right = [ "minimize" "maximize" "close" ];
      };
      # plasmashell has one app id for all its windows, so the stats widget's process window
      # would otherwise show as Plasma Desktop Workspace in the task manager.
      window-rules = [
        {
          description = "Stats widget process window";
          match = {
            window-class = { value = "plasmashell"; type = "substring"; };
            title = "Processes";
          };
          apply.desktopfile = { value = "spawnkit-task-manager"; apply = "force"; };
        }
        # The rescue window opens over whatever is in front, even while that window is frozen.
        {
          description = "Task manager rescue window in front";
          match = {
            window-class = { value = "spawnkit-task-manager"; type = "exact"; };
          };
          apply = {
            above = { value = true; apply = "force"; };
            fsplevel = { value = 0; apply = "force"; };
          };
        }
        # The volume applet's settings button (and other panel shortcuts to a settings page)
        # hand the page to an already open System Settings, which arrives without an activation
        # token; KWin's focus stealing prevention then left it behind the active window.
        {
          description = "Settings windows come to the front";
          match.window-class = {
            value = "systemsettings|kcmshell";
            type = "regex";
            match-whole = false;
          };
          apply.fsplevel = { value = 0; apply = "force"; };
        }
        # WhatsApp's Chrome app window runs on native Wayland, where Chrome cannot place its
        # windows and opens at a fixed size, so KWin remembers its geometry instead. KWin writes
        # the remembered values back into kwinrulesrc; plasma-manager resets that file on each
        # Home Manager switch, after which the window opens once at the values declared here.
        {
          description = "WhatsApp window geometry";
          # match-whole compares against "<resource name> <class>" ("chrome chrome-web..."),
          # which an exact class never equals, so match the class alone.
          match.window-class = {
            value = "chrome-web.whatsapp.com__-Default";
            type = "exact";
            match-whole = false;
          };
          apply = {
            position = { value = "100,60"; apply = "remember"; };
            size = { value = "1280,900"; apply = "remember"; };
            maximizehoriz = { value = false; apply = "remember"; };
            maximizevert = { value = false; apply = "remember"; };
          };
        }
      ];
      configFile.spectaclerc = {
        General = {
          clipboardGroup = "PostScreenshotCopyImage";
          autoSaveImage = false;
          useReleaseToCapture = false;
        };
        GuiConfig.quitAfterSaveCopyExport = true;
      };
      # GDM unlocks GNOME's keyring at login and it already owns org.freedesktop.secrets; KWallet
      # has no wallet and nothing unlocks it, so every secret request (Chrome's, through the
      # portal) opened a KDE Wallet prompt. KWallet stays off; the portal below uses the keyring.
      # Enabled=false makes kwalletd6 and ksecretd exit at startup. A kwalletd6 that is already
      # running keeps re-activating ksecretd in a loop until it is stopped.
      configFile.kwalletrc.Wallet = {
        Enabled = false;
        "First Use" = false;
      };
      # Widgets are locked (immutability 2), and locked widgets offer no configure entries, so a
      # task's right-click menu keeps only its own actions (pin, unpin, close). Panels stay
      # declared here; the plasma-manager scripts still apply them.
      configFile."plasma-org.kde.plasma.desktop-appletsrc".General.immutability = 2;
      # A locked shell refuses every widget a layout script adds, and plasma-manager's scripts run
      # under dash, whose `trap ERR` is invalid, so a refused script still counts as applied and
      # never reruns. Each login's scripts therefore run unlocked: lockCorona(false) before the
      # layout scripts (priority 2 and up) and lockCorona(true) after them.
      startup.startupScript = {
        unlock_layout = {
          priority = 1;
          runAlways = true;
          text = "qdbus org.kde.plasmashell /PlasmaShell org.kde.PlasmaShell.evaluateScript 'lockCorona(false)'";
        };
        relock_layout = {
          priority = 8;
          runAlways = true;
          text = "qdbus org.kde.plasmashell /PlasmaShell org.kde.PlasmaShell.evaluateScript 'lockCorona(true)'";
        };
      };
      # Panels use the forked containment (tech.shmuel.panel); plasma-manager's layout script
      # always creates Plasma's own, with no option for another. Fails loudly once upstream
      # changes how it creates them.
      startup.desktopScript.panels.text =
        let
          layout = import "${inputs.plasma-manager}/lib/panel.nix" { inherit lib config; };
        in
        assert lib.assertMsg (lib.hasInfix "new Panel();" layout)
          "plasma-manager's panel script no longer calls `new Panel();`; update the containment override in plasma.nix";
        lib.mkForce (builtins.replaceStrings [ "new Panel();" ] [ ''new Panel("tech.shmuel.panel");'' ] layout);
      # Plasma's application runner gives way to spawnkit-search (krunner/dbusplugins below), and
      # search offers no Software Center installs.
      configFile.krunnerrc = {
        Plugins.krunner_servicesEnabled = false;
        Plugins.krunner_appstreamEnabled = false;
        Plugins."tech.shmuel.appsEnabled" = true;
        "Plugins/Favorites".plugins = "tech.shmuel.apps";
      };
      # Search finds files by name: Baloo ships off here, and then the file runner answers nothing.
      # Generated data, caches, worktree copies and third-party trees made up three quarters of the
      # index and buried real files. Setting the filters replaces Baloo's defaults, so they are
      # listed first (KF 6.24); Baloo adds any defaults a later version introduces on its own.
      configFile.baloofilerc =
        let
          home = config.home.homeDirectory;
          defaultFilters = [
            "*~"
            "*.part"
            "*.o"
            "*.la"
            "*.lo"
            "*.loT"
            "*.moc"
            "moc_*.cpp"
            "qrc_*.cpp"
            "ui_*.h"
            "cmake_install.cmake"
            "CMakeCache.txt"
            "CTestTestfile.cmake"
            "libtool"
            "config.status"
            "confdefs.h"
            "autom4te"
            "conftest"
            "confstat"
            "Makefile.am"
            "*.gcode"
            ".ninja_deps"
            ".ninja_log"
            "build.ninja"
            "*.csproj"
            "*.m4"
            "*.rej"
            "*.gmo"
            "*.pc"
            "*.omf"
            "*.aux"
            "*.tmp"
            "*.po"
            "*.vm*"
            "*.nvram"
            "*.rcore"
            "*.swp"
            "*.swap"
            "lzo"
            "litmain.sh"
            "*.orig"
            ".histfile.*"
            ".xsession-errors*"
            "*.map"
            "*.so"
            "*.a"
            "*.db"
            "*.qrc"
            "*.ini"
            "*.init"
            "*.img"
            "*.vdi"
            "*.vbox*"
            "vbox.log"
            "*.qcow2"
            "*.vmdk"
            "*.vhd"
            "*.vhdx"
            "*.sql"
            "*.sql.gz"
            "*.ytdl"
            "*.tfstate*"
            "*.class"
            "*.pyc"
            "*.pyo"
            "*.elc"
            "*.qmlc"
            "*.jsc"
            "*.fastq"
            "*.fq"
            "*.gb"
            "*.fasta"
            "*.fna"
            "*.gbff"
            "*.faa"
            "*.fna"
            "po"
            "CVS"
            ".svn"
            ".git"
            "_darcs"
            ".bzr"
            ".hg"
            "CMakeFiles"
            "CMakeTmp"
            "CMakeTmpQmake"
            ".moc"
            ".obj"
            ".pch"
            ".uic"
            ".npm"
            ".yarn"
            ".yarn-cache"
            "__pycache__"
            "node_modules"
            "node_packages"
            "nbproject"
            ".terraform"
            ".venv"
            "venv"
            "core-dumps"
            "lost+found"
          ];
        in
        {
          "Basic Settings".Indexing-Enabled = true;
          General = {
            "only basic indexing" = true;
            "exclude folders" = lib.concatMapStringsSep "," (dir: "${home}/${dir}/") [
              "native-pre-migration"
              "go/pkg"
              "repos/microsoft/vcpkg"
              "repos/skamensky/family-desk/records"
              "repos/skamensky/image-training/docs/review"
              "repos/skamensky/region-corteza/tmp"
              "windows-import/ditto"
              "windows-import/firefox-profiles"
            ];
            "exclude filters" = lib.concatStringsSep "," (
              defaultFilters
              ++ [
                "*.worktrees"
                "build"
                "tmp_claude"
                "playwright-report"
              ]
            );
          };
        };
      configFile.kdeglobals."KDE Action Restrictions"."plasma/allow_configure_when_locked" = false;
      # Konsole (installed by the host base role) opens for Ctrl+Alt+T and "Open Terminal Here".
      configFile.kdeglobals.General = {
        TerminalApplication = "konsole";
        TerminalService = "org.kde.konsole.desktop";
      };
      # Dolphin's right-click menu: Open in New Tab, Create New, Cut, Copy, Copy Location, Rename,
      # Move to Trash, Open Terminal Here and Properties. The Dolphin host role patches out the
      # entries these settings cannot remove (Open Folder With, Paste on items, service menus).
      configFile.dolphinrc.ContextMenu = {
        ShowOpenInNewTab = true;
        ShowOpenInNewWindow = false;
        ShowOpenInSplitView = false;
        ShowAddToPlaces = false;
        ShowDuplicateHere = false;
        ShowCopyLocation = true;
        ShowCopyMoveMenu = false;
        ShowOpenTerminal = true;
        ShowCopyToOtherSplitView = false;
        ShowMoveToOtherSplitView = false;
      };
      # The Information panel stays on the clicked item; hovering another does not replace it.
      configFile.dolphinrc.InformationPanel.showHovered = false;
      # Dolphin's previews: KIO's default plugins plus its text and video ones, less three.
      # opendocumentthumbnail claims Word, Excel and PowerPoint files and, as KIO prefers compiled plugins, would shadow
      # spawnkit-office, though it only shows a thumbnail already embedded in the file (rare
      # outside ODF). Ubuntu's papers.thumbnailer cannot write where KIO asks under its AppArmor
      # profile; gsthumbnail (kdegraphics-thumbnailers, host base role) renders PDFs instead.
      # GNOME's gst-video-thumbnailer fails on MP4 and MOV yet shadows ffmpegthumbs (base role).
      configFile.dolphinrc.PreviewSettings.Plugins = lib.concatStringsSep "," [
        # Source code and other text, with syntax highlighting. The spawnkit document
        # thumbnailers render Markdown, CSV, TSV, iCalendar and Jupyter files instead, as KIO
        # prefers a plugin for the exact type over one for its parent.
        "textthumbnail"
        "ffmpegthumbs"
        "directorythumbnail"
        "imagethumbnail"
        "jpegthumbnail"
        "svgthumbnail"
        "exrthumbnail"
        "rawthumbnail"
        "windowsimagethumbnail"
        "windowsexethumbnail"
        "appimagethumbnail"
        "cursorthumbnail"
        "fontthumbnail"
        "audiothumbnail"
        "comicbookthumbnail"
        "ebookthumbnail"
        "mobithumbnail"
        "djvuthumbnail"
        "kraorathumbnail"
        "blenderthumbnail"
        "gsthumbnail"
        "spawnkit-office"
        "spawnkit-markdown"
        "spawnkit-csv"
        "spawnkit-tsv"
        "spawnkit-calendar"
        "spawnkit-notebook"
        "glycin-image-rs"
        "glycin-heif"
        "glycin-jxl"
        "glycin-svg"
        "heif"
        "jxl"
        "webp-pixbuf"
        "librsvg"
        "gst-audio-thumbnailer"
        "gnome-font-viewer"
      ];
      # Spectacle announces nothing: no popup for a copied, saved or recorded capture.
      # The groups are named "Event/<id>"; KConfig escapes a "/" in a group name as "\/".
      configFile."spectacle.notifyrc" = lib.genAttrs [
        "Event\\/newScreenshotSaved"
        "Event\\/recordingSaved"
        "Event\\/ocrTextExtracted"
      ] (_: { Action = ""; });
      # No "N notifications were received while Do Not Disturb was active" summary.
      configFile."libnotificationmanager.notifyrc"."Event\\/inhibitionSummary".Action = "";
      # The phone's app notifications never pop up: the KDE Connect tray applet lists them
      # (the phone's current notifications) for a look when wanted. Calls and pairing still pop up.
      configFile."kdeconnect.notifyrc"."Event\\/notification".Action = "";
    };
    # Ubuntu's kde-portals.conf with the Secret portal on GNOME's keyring instead of KWallet.
    xdg.configFile."xdg-desktop-portal/kde-portals.conf".text = lib.generators.toINI { } {
      preferred = {
        default = "kde";
        "org.freedesktop.impl.portal.Settings" = "kde;gtk;";
        "org.freedesktop.impl.portal.Secret" = "gnome-keyring";
      };
    };
    # GTK and Chromium apps draw their own title bars from this layout; Plasma's GTK sync
    # copies it from KWin's buttons, but it starts from whatever GNOME left.
    dconf.settings."org/gnome/desktop/wm/preferences".button-layout = "appmenu:minimize,maximize,close";
    # Theme trial (migration D7): spawnkit-plasma-theme gallery applies these live; pin the
    # winner here. Their Kvantum themes use Ubuntu's Kvantum, which matches Plasma's Qt.
    # Ubuntu's Kvantum reads themes only from ~/.config/Kvantum, ~/.themes and /usr/share, never
    # the profile; link every profile theme there (kvantum.kvconfig beside them stays a plain file).
    xdg.configFile."Kvantum" = {
      source = pkgs.runCommand "kvantum-themes" { } ''
        mkdir $out
        for d in ${config.home.path}/share/Kvantum/*/; do ln -s "$d" $out/; done
      '';
      recursive = true;
    };
    home.packages = with pkgs; [
      plasmaTheme
      taskManagerTool
      layan
      colloid
      orchis
      graphite
      whitesur-kde
      (catppuccin-kde.override {
        flavour = [
          "mocha"
          "latte"
        ];
        accents = [ "mauve" ];
      })
      (withPlasma6Metadata nordic)
      (withPlasma6Metadata sweet-nova)
      utterly-nord-plasma
      utterly-round-plasma-style
      dracula-theme
      qogir-kde
      (withPlasma6Metadata arc-kde-theme)
      (withPlasma6Metadata materia-kde-theme)
      # Icon themes the look-and-feels above select.
      papirus-icon-theme
      tela-icon-theme
      tela-circle-icon-theme
      candy-icons
      qogir-icon-theme
      whitesur-icon-theme
      bibata-cursors
      # plasma-manager's layout scripts call qdbus, which Ubuntu's Qt 6 names qdbus6.
      (writeShellScriptBin "qdbus" ''exec /usr/bin/qdbus6 "$@"'')
      # The pinned look and panel.
      layanGlass
      fluent-icon-theme
      fluentRealApps
      fluentCursors
      kdePackages.kzones
      kickoffWidget
      panelContainment
      networkWidget
      bluetoothWidget
      snapAssist
      appBadges
      appSearch
      placesTool
      batteryWidget
      languageWidget
      vpnTool
      vpnWidget
      statsTool
      statsWidget
      bluetoothTool
      wifiTool
      startIcon
      clockWidget
      calendarSync
    ];
    # KRunner and the Start menu find applications through spawnkit-search, which they reach on
    # D-Bus; Plasma's own application runner is off, and the new one's results lead the list.
    xdg.dataFile."krunner/dbusplugins/spawnkit-search.desktop".text = lib.generators.toINI { } {
      "Desktop Entry" = {
        Type = "Service";
        Name = "Spawnkit applications";
        Comment = "Applications, ranked by what you launch";
        Icon = "applications-all";
        X-KDE-PluginInfo-Name = "tech.shmuel.apps";
        X-KDE-PluginInfo-EnabledByDefault = true;
        X-Plasma-API = "DBus";
        X-Plasma-DBusRunner-Service = "tech.shmuel.apps";
        X-Plasma-DBusRunner-Path = "/runner";
        X-Plasma-Runner-Unique-Results = true;
      };
    };
    # A logout that an application cancels can leave plasma-shutdown running and owning
    # org.kde.Shutdown; every later logout prompt then sees that name taken and quits at once, so
    # Log Out does nothing. Opening the prompt means no logout is under way, so it first ends any
    # plasma-shutdown older than a minute (a younger one may be a logout still closing apps).
    xdg.dataFile."dbus-1/services/org.kde.LogoutPrompt.service".text = lib.generators.toINI { } {
      "D-BUS Service" = {
        Name = "org.kde.LogoutPrompt";
        Exec = pkgs.writeShellScript "spawnkit-logout-prompt" ''
          for pid in $(${pkgs.procps}/bin/pgrep -u "$(${pkgs.coreutils}/bin/id -u)" -x plasma-shutdown); do
            age=$(${pkgs.procps}/bin/ps -o etimes= -p "$pid" | ${pkgs.coreutils}/bin/tr -d ' ')
            if [ "''${age:-0}" -gt 60 ]; then
              echo "spawnkit: ending stale plasma-shutdown $pid (''${age}s old) so the logout prompt can open" >&2
              kill "$pid"
              for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
            fi
          done
          exec /usr/lib/x86_64-linux-gnu/libexec/ksmserver-logout-greeter "$@"
        '';
      };
    };
    # Places without Desktop, Music or the Recent section (recent files and locations, modified
    # today and yesterday); everything else in Places stays as edited in Dolphin.
    # Running programs (kdeconnectd, plasmashell) cache their notification settings; tell them to
    # reread the notifyrc files plasma-manager just wrote, so a silenced event stops popping up.
    home.activation.spawnkitNotifyReparse = lib.hm.dag.entryAfter [ "configure-plasma" ] ''
      if [ -n "''${DBUS_SESSION_BUS_ADDRESS:-}" ]; then
        for component in kdeconnect libnotificationmanager spectacle; do
          run ${pkgs.dbus}/bin/dbus-send --session --type=signal /Config \
            org.kde.knotification.reparseConfiguration string:$component || true
        done
      fi
    '';
    home.activation.spawnkitPlaces =lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      run ${placesTool}/bin/spawnkit-places hide --section RecentlySaved \
        file://${config.home.homeDirectory}/Desktop file://${config.home.homeDirectory}/Music
    '';
    xdg.configFile."spawnkit/search.json".text = builtins.toJSON {
      prefer = config.personal.desktop.searchPreferences;
    };
    systemd.user.services.spawnkit-search = {
      Unit = {
        Description = "Application search for the Start menu and KRunner";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      Service = {
        Type = "dbus";
        BusName = "tech.shmuel.apps";
        ExecStart = "${appSearch}/bin/spawnkit-search serve";
        Restart = "on-failure";
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };
    # Ptyxis (Ubuntu's terminal) takes about 1.7 s to start and quits with its last window, so
    # every terminal opened after closing the others paid that. This service starts it at login
    # and keeps it resident, so a window opens in 0.1-0.3 s; D-Bus activation (the Start menu,
    # `ptyxis --new-window`) reaches it through the service file below. It is not restarted on a
    # switch, which would close every terminal.
    systemd.user.services.ptyxis = {
      Unit = {
        Description = "Ptyxis terminal, resident between windows";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
        ConditionPathExists = "/usr/bin/ptyxis";
        X-RestartIfChanged = false;
      };
      Service = {
        Type = "dbus";
        BusName = "org.gnome.Ptyxis";
        ExecStart = "/usr/bin/ptyxis --gapplication-service";
        Environment = [ "LD_PRELOAD=${gapplicationHold}/lib/gapplication-hold.so" ];
        # Present while Windows has the RTX; see the rtx-release hooks below.
        EnvironmentFile = "-%t/spawnkit/without-rtx.env";
        Restart = "always";
        RestartSec = 1;
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };
    xdg.dataFile."dbus-1/services/org.gnome.Ptyxis.service".text = lib.generators.toINI { } {
      "D-BUS Service" = {
        Name = "org.gnome.Ptyxis";
        Exec = "/usr/bin/ptyxis --gapplication-service";
        SystemdService = "ptyxis.service";
      };
    };
    # GTK loads every Vulkan driver and EGL vendor, and NVIDIA's open the RTX just by loading,
    # so the resident Ptyxis held it all session. Around Windows it restarts with or without
    # without-rtx.env (virtualization.nix), keeping the terminal resident on Intel meanwhile.
    # A restart would close open terminals, so with one open it stays put: the RTX dialog
    # lists it, and closing it there brings it straight back on Intel (Restart=always).
    personal.events =
      let
        restartIfIdle = ''
          pid=$(systemctl --user show --property=MainPID --value ptyxis.service)
          [ "''${pid:-0}" -gt 0 ] || exit 0
          for agent in $(${pkgs.procps}/bin/pgrep --parent "$pid" --exact ptyxis-agent); do
            if ${pkgs.procps}/bin/pgrep --parent "$agent" >/dev/null; then
              echo "Ptyxis has open terminals; left as it is"
              exit 0
            fi
          done
          systemctl --user restart ptyxis.service
        '';
      in
      lib.mkIf config.personal.virtualization.enable {
        rtx-release."50-ptyxis" = restartIfIdle;
        rtx-reclaim."50-ptyxis" = restartIfIdle;
      };
    systemd.user.services.spawnkit-task-manager = {
      Unit = {
        Description = "Ctrl+Shift+Esc task manager, ready when memory runs out";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      # It must answer while the machine thrashes: reserved memory, first claim on CPU and disk,
      # and a memlock limit for mlockall (the user manager's hard limit comes from the
      # memory_guard host role). earlyoom passes over its process name.
      Service = {
        ExecStart = "${taskManagerTool}/bin/spawnkit-task-manager serve";
        Restart = "always";
        RestartSec = 1;
        Slice = "session.slice";
        MemoryMin = "256M";
        CPUWeight = 1000;
        IOWeight = 1000;
        LimitMEMLOCK = "1G";
        # Widgets draw in software anyway; without the EGL client integration no GPU driver is
        # loaded, which halves what mlockall keeps in RAM (about 145 MB).
        Environment = [ "MALLOC_ARENA_MAX=1" "QT_WAYLAND_CLIENT_BUFFER_INTEGRATION=none" ];
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };
    systemd.user.services.spawnkit-badges = {
      Unit = {
        Description = "Unread-count badges on task manager icons";
        PartOf = [ "graphical-session.target" ];
        After = [ "graphical-session.target" ];
      };
      Service = {
        Type = "dbus";
        BusName = "tech.shmuel.Badges";
        ExecStart = "${appBadges}/bin/spawnkit-badges serve";
        Restart = "on-failure";
      };
      Install.WantedBy = [ "graphical-session.target" ];
    };
    systemd.user.services.spawnkit-calendar = {
      Unit.Description = "Copy Google Calendar events for the panel clock";
      Service = {
        Type = "oneshot";
        # The credential wrapper runs gcloud and google-automation from the profile.
        Environment = "PATH=${config.home.profileDirectory}/bin:/usr/bin:/bin";
        ExecStart = "${calendarSync}/bin/spawnkit-calendar sync";
      };
    };
    systemd.user.timers.spawnkit-calendar = {
      Unit.Description = "Copy Google Calendar events for the panel clock every 15 minutes";
      Timer = {
        OnStartupSec = "1min";
        OnUnitActiveSec = "15min";
      };
      Install.WantedBy = [ "timers.target" ];
    };
    # Claude's own launcher (from its Ubuntu package) lists New Chat and new-session actions,
    # which Plasma's search shows as separate results. This user copy has none; Claude leaves a
    # user entry without its X-Claude-Generated marker alone.
    # Electron's safeStorage picks KWallet on Plasma, and KWallet is off (see kwalletrc above), so
    # Claude kept its sign-in only in memory and lost it on every restart. The flag sends it to
    # GNOME's keyring, which GDM unlocks at login. This entry also handles claude:// links.
    xdg.desktopEntries."com.anthropic.Claude" = {
      name = "Claude";
      genericName = "AI Assistant";
      comment = "Desktop application for Claude.ai";
      exec = "claude-desktop --password-store=gnome-libsecret %U";
      icon = "claude-desktop";
      categories = [
        "Utility"
        "Development"
      ];
      mimeType = [
        "x-scheme-handler/claude"
        "application/vnd.anthropic.mcpb"
        "application/vnd.anthropic.skill"
      ];
      startupNotify = true;
      settings = {
        Keywords = "AI;Chat;Assistant;Claude;Code;LLM;";
        StartupWMClass = "com.anthropic.Claude";
        SingleMainWindow = "true";
        TryExec = "claude-desktop";
      };
    };
    # Claude runs its sessions' commands (nix builds, tests) inside its own app scope. When the
    # kernel OOM-kills one of them, the default OOMPolicy=stop made systemd SIGKILL the whole
    # scope, Claude included. The prefix drop-in covers every app-com.anthropic.Claude-<pid>.scope.
    xdg.configFile."systemd/user/app-com.anthropic.Claude-.scope.d/oom-policy.conf".text = ''
      [Scope]
      OOMPolicy=continue
    '';
    # Plasma's session slice holds KWin, plasmashell and the task manager daemon. The reserve keeps
    # them in RAM when an app eats all memory (the memory_guard host role reserves the same up the
    # chain to user.slice, without which this has no effect), and the weights let them run first.
    xdg.configFile."systemd/user/session.slice.d/50-spawnkit-protect.conf".text = ''
      [Slice]
      MemoryMin=512M
      MemoryLow=3G
      CPUWeight=500
      IOWeight=500
    '';
    # Names the process window and the rescue window (see window-rules above).
    xdg.desktopEntries.spawnkit-task-manager = {
      name = "Task Manager";
      comment = "Processes, from the panel's stats widget";
      exec = "spawnkit-task-manager show";
      icon = "utilities-system-monitor";
      noDisplay = true;
    };
    xdg.desktopEntries.spawnkit-plasma-theme = {
      name = "Theme Gallery";
      comment = "Preview and apply Plasma global themes";
      exec = "spawnkit-plasma-theme gallery";
      icon = "preferences-desktop-theme-global";
      categories = [ "Settings" ];
      settings.OnlyShowIn = "KDE;";
    };
  };
}
