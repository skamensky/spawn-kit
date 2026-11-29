# Kate is the note taker. Its "Notes" session stashes unsaved tabs and restores them, and the
# patch (kate-notes.patch):
# - saves that stash a second after each edit, not only when a tab opens or closes or Kate
#   quits, so typed text survives a crash or power loss;
# - opens an empty note whenever Kate is opened without files, reusing the running instance;
# - reads which plugins load and whether the sidebars show from katerc, not from each session;
# - loads the note-titles plugin (kate-notetitles/) by default. Once typing pauses, the plugin
#   asks a background agent (`spawnkit-notes`, Claude Code by default) for a title and saves the
#   untitled note under it in the notes directory, where Kate's autosave keeps it current.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.personal.notes;
  notesTool = pkgs.writers.writePython3Bin "spawnkit-notes" {
    flakeIgnore = [ "E501" ];
  } (builtins.readFile ./notes.py);
  kate = pkgs.callPackage ./plasma-qt.nix { } (
    pkgs.kdePackages.kate.overrideAttrs (old: {
      patches = (old.patches or [ ]) ++ [ ./kate-notes.patch ];
      postPatch = (old.postPatch or "") + ''
        cp -r ${./kate-notetitles} addons/notetitles
        chmod -R u+w addons/notetitles
        echo 'ecm_optional_add_subdirectory(notetitles)' >> addons/CMakeLists.txt
      '';
    })
  );
in
{
  options.personal.notes = {
    titleCommand = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [
        "${config.home.profileDirectory}/bin/claude"
        "-p"
        "--model"
        "haiku"
        "--no-session-persistence"
        "--tools"
        ""
        "--strict-mcp-config"
        "--disable-slash-commands"
        "--setting-sources"
        ""
      ];
      description = "Agent that reads a prompt with the note on stdin and prints its title.";
    };
    directory = lib.mkOption {
      type = lib.types.str;
      default = "${config.home.homeDirectory}/notes";
      description = "Where named notes are saved.";
    };
    extension = lib.mkOption {
      type = lib.types.str;
      default = ".md";
    };
    idleSeconds = lib.mkOption {
      type = lib.types.ints.positive;
      default = 4;
      description = "Pause in typing before an untitled note is named.";
    };
    minCharacters = lib.mkOption {
      type = lib.types.ints.positive;
      default = 20;
      description = "Text an untitled note needs before it is named.";
    };
    sidebars = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Show Kate's tool view sidebars (documents, search, output, diagnostics). Toggle them in
        Kate with View > Tool Views > Show Sidebars (Ctrl+Alt+Shift+F); the next switch restores this.
      '';
    };
    plugins = lib.mkOption {
      type = lib.types.attrsOf lib.types.bool;
      default = {
        # Programming tools a note taker does not need: Git and projects, language servers (the
        # outline and diagnostics) and the embedded terminal.
        kateprojectplugin = false;
        lspclientplugin = false;
        katekonsoleplugin = false;
      };
      description = "Kate plugins switched on or off, by plugin id; unlisted plugins keep Kate's default.";
    };
  };

  config = lib.mkIf (config.personal.desktop.enable && config.personal.desktop.plasma) {
    home.packages = [
      kate
      notesTool
    ];
    xdg.configFile."spawnkit/notes.json".text = builtins.toJSON {
      tool = "${notesTool}/bin/spawnkit-notes";
      command = cfg.titleCommand;
      timeoutSeconds = 60;
      inherit (cfg)
        directory
        extension
        idleSeconds
        minCharacters
        ;
    };
    # Typing "note" or "text" in the Start menu brings up Kate first.
    personal.desktop.searchPreferences = lib.genAttrs [ "note" "notes" "text" ] (_: "org.kde.kate.desktop");
    programs.plasma = {
      # Meta+N brings up the notes on an empty note, starting Kate if it is not running.
      hotkeys.commands.kate-notes = {
        name = "Notes";
        key = "Meta+N";
        command = "${kate}/bin/kate -s Notes";
      };
      # Kate always reopens the one named "Notes" session (stashing skips anonymous sessions), with
      # every unsaved tab, untitled or not, restored as it was; quitting never asks to save.
      configFile.katerc = {
        General = {
          "Startup Session" = "last";
          "Last Session" = "Notes";
          "Stash new unsaved files" = true;
          "Stash unsaved file changes" = true;
          # The patch reads this and the plugins from katerc for every session.
          "Show Side Bars" = cfg.sidebars;
        };
        "Kate Plugins" = cfg.plugins;
        "KTextEditor Document" = {
          "Auto Save" = true;
          "Auto Save Interval" = 2;
          "Auto Save On Focus Out" = true;
          "On-The-Fly Spellcheck" = true;
        };
        "KTextEditor View" = {
          "Show Word Count" = true;
          "Show Line Count" = true;
          "Scroll Past End" = true;
          # A plain scrollbar, not the code minimap.
          "Scroll Bar MiniMap" = false;
        };
      };
    };
  };
}
