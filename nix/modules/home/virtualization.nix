{
  config,
  lib,
  pkgs,
  ...
}:
{
  options.personal.virtualization = {
    enable = lib.mkEnableOption "Windows VM user interface";
    passthroughAudio = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "0000:01:00.1" ];
      description = "PCI addresses of passthrough GPU audio functions WirePlumber must never open.";
    };
  };
  config = lib.mkIf config.personal.virtualization.enable {
    home.packages = [
      pkgs.virt-manager
      # Looking Glass master (unreleased since B7) plus our fixes, from the fork's
      # spawnkit branch; see docs/windows-vm.md. The Windows IDD pin must be the
      # bleeding-edge build of the same upstream commit.
      (pkgs.looking-glass-client.overrideAttrs (old: {
        version = "B7-829-cdba29f2-spawnkit";
        src = pkgs.fetchFromGitHub {
          owner = "skamensky";
          repo = "LookingGlass";
          rev = "c174aa9b15bfe4cf4c5c48206583062c47f0212d";
          hash = "sha256-91Y1aJGdbzoDzc0RcrpKKZdJMRiGMGSF01bBTxsbMFg=";
          fetchSubmodules = true;
        };
        # nixpkgs unvendors nanosvg for B7; that patch no longer applies to master.
        patches = [ ];
        postUnpack = ''
          echo B7-829-cdba29f2-spawnkit > source/VERSION
          export sourceRoot="source/client"
        '';
        buildInputs = old.buildInputs ++ [
          pkgs.fuse3
          pkgs.usbredir
          pkgs.libunwind
          pkgs.elfutils
        ];
      }))
    ];
    # A desktop audio session holding the passthrough GPU's HDMI function makes the
    # GPU guard refuse to start the VM, so WirePlumber (0.5, SPA-JSON rules) ignores those cards.
    xdg.configFile."wireplumber/wireplumber.conf.d/51-spawnkit-passthrough-audio.conf" =
      lib.mkIf (config.personal.virtualization.passthroughAudio != [ ])
        {
          text = ''
            monitor.alsa.rules = [
            ${lib.concatMapStrings (address: ''
              {
                matches = [ { device.name = "alsa_card.pci-${
                  lib.replaceStrings [ ":" ] [ "_" ] address
                }" } ]
                actions = { update-props = { device.disabled = true } }
              }
            '') config.personal.virtualization.passthroughAudio}]
          '';
        };
    # Looking Glass tags its streams media.role=Music, and WirePlumber restores volume and
    # mute per role, so any muted Music stream (an older viewer synced Windows' mute into
    # it) silenced Windows. The USB audio device leaves volume to Windows, so restore nothing.
    xdg.configFile."wireplumber/wireplumber.conf.d/52-spawnkit-looking-glass.conf".text = ''
      stream.rules = [
        {
          matches = [ { application.name = "Looking Glass" } ]
          actions = { update-props = { state.restore-props = false } }
        }
      ]
    '';
    # Looking Glass records the microphone with a 48-sample latency, which runs the capture
    # graph at PipeWire's 32-sample minimum (0.67 ms). Beside a busy VM that drops periods,
    # and Windows callers hear a metallic voice. A 512-sample floor (10.7 ms) matches the
    # latency Looking Glass asks for playback. Loaded when PipeWire restarts.
    xdg.configFile."pipewire/pipewire.conf.d/52-spawnkit-looking-glass.conf".text = ''
      context.properties = {
        default.clock.min-quantum = 512
      }
    '';
    # Windows is about to take the RTX (rtx-release, emitted by host-config before the
    # detach) or Linux has it back (rtx-reclaim, emitted by the root GPU guard once the
    # RTX is on the desktop seat again). While Windows has it, user services restarted
    # with EnvironmentFile=-%t/spawnkit/without-rtx.env load only Intel's Vulkan driver
    # and Mesa's EGL; NVIDIA's open the RTX just by loading. Programs subscribe their own
    # restart hooks after this one (10- sorts first).
    personal.events = {
      rtx-release."10-without-rtx-env" = ''
        mkdir -p "$XDG_RUNTIME_DIR/spawnkit"
        printf '%s\n' \
          VK_DRIVER_FILES=/usr/share/vulkan/icd.d/intel_icd.json \
          __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json \
          > "$XDG_RUNTIME_DIR/spawnkit/without-rtx.env"
      '';
      rtx-reclaim."10-without-rtx-env" = ''
        rm -f "$XDG_RUNTIME_DIR/spawnkit/without-rtx.env"
      '';
    };
    # Launchers live in ~/.local/share/applications rather than the profile: GNOME
    # Shell never notices launchers added to a profile directory that a switch
    # replaces, so a new one stays out of the dock until the next login.
    xdg.dataFile =
      lib.mapAttrs'
        (
          id: entry:
          lib.nameValuePair "applications/${id}.desktop" {
            source = "${
              pkgs.makeDesktopItem (
                {
                  name = id;
                  terminal = false;
                  categories = [ "System" ];
                }
                // entry
              )
            }/share/applications/${id}.desktop";
          }
        )
        {
          spawnkit-windows = {
            desktopName = "Windows";
            exec = "host-config vm-view --notify --gui";
            icon = "${./spawnkit-windows.svg}";
            # Groups the viewer's window under this launcher in the dock.
            startupWMClass = "looking-glass-client";
            # The task manager shows only the actions the Windows tag lists for the
            # current state (plasma-badges.py), matched by name.
            actions = {
              windowed = {
                name = "Open in a window";
                exec = "host-config vm-view --notify --gui --windowed";
              };
              without-rtx = {
                name = "Start without the RTX";
                exec = "host-config vm-view --notify --without-rtx";
              };
              pause = {
                name = "Pause";
                exec = "host-config vm-pause --notify";
              };
              resume = {
                name = "Resume";
                exec = "host-config vm-resume --notify";
              };
              restart = {
                name = "Restart";
                exec = "host-config vm-restart --notify";
              };
              shutdown = {
                name = "Shut down";
                exec = "host-config vm-stop --notify";
              };
              force-off = {
                name = "Force power off";
                exec = "host-config vm-force-stop --notify";
              };
            };
          };
          spawnkit-windows-without-rtx = {
            desktopName = "Windows (no RTX)";
            exec = "host-config vm-view --notify --without-rtx";
            icon = "${./spawnkit-windows.svg}";
          };
          spawnkit-windows-console = {
            desktopName = "Windows installation console";
            exec = "host-config vm-console --notify";
            icon = "utilities-terminal";
          };
        };
    # Plasma reads launchers (and their right-click actions) from its sycoca cache,
    # which does not notice a launcher symlink retargeted by a switch. The rebuild runs
    # in the user manager, whose environment is the desktop session's: a switch from an
    # agent shell or tmux carries another locale and data dirs, and a cache built there
    # (broadcast to plasmashell as it finishes) left Plasma calling every launcher,
    # the Windows pin included, invalid until plasmashell restarted.
    home.activation.refreshKdeServiceCache = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      if [ -x /usr/bin/kbuildsycoca6 ] && [ -n "''${DBUS_SESSION_BUS_ADDRESS:-}" ]; then
        run /usr/bin/systemd-run --user --wait --collect --quiet \
          /usr/bin/kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
      fi
    '';
    # Pin the Windows launcher to the dock without replacing the user's own pins.
    home.activation.pinWindowsLauncher = lib.hm.dag.entryAfter [ "dconfSettings" ] ''
      # gsettings, unlike dconf, also reports GNOME's default pins; without the dconf
      # module it would read and write a private keyfile instead.
      export GIO_EXTRA_MODULES=${pkgs.dconf.lib}/lib/gio/modules
      gsettings=${pkgs.glib.bin}/bin/gsettings
      if [ -n "''${DBUS_SESSION_BUS_ADDRESS:-}" ] &&
          favorites=$($gsettings get org.gnome.shell favorite-apps 2>/dev/null); then
        updated=$favorites
        for launcher in spawnkit-windows.desktop; do
          case "$updated" in
            *"'$launcher'"*) ;;
            "@as []") updated="['$launcher']" ;;
            *) updated="''${updated%]}, '$launcher']" ;;
          esac
        done
        if [ "$updated" != "$favorites" ]; then
          run $gsettings set org.gnome.shell favorite-apps "$updated"
        fi
      fi
    '';
  };
}
