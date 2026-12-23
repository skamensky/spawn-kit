# Previews of Word, PowerPoint, Excel and OpenDocument files in Dolphin: a freedesktop
# thumbnailer, which KIO runs like its own plugins, that renders the first page through
# ONLYOFFICE's converter, x2t. KDE has no thumbnailer that renders these formats.
#
# x2t reads the font list ONLYOFFICE writes on its first run (data/fonts/AllFonts.js), whose
# paths point into its sandbox's /usr/share/fonts, so x2t runs under bwrap with the same fonts
# there. Until ONLYOFFICE has run once, there is no list and files keep their icons.
#
# spawnkit-office-pdf converts a whole document to PDF the same way, for scripts and agents
# (Family Desk renders Office files with it); no LibreOffice is needed.
{
  lib,
  writeShellApplication,
  writeTextDir,
  symlinkJoin,
  bubblewrap,
  onlyoffice,
}:
let
  mimeTypes = [
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    "application/vnd.openxmlformats-officedocument.wordprocessingml.template"
    "application/vnd.ms-word.document.macroEnabled.12"
    "application/msword"
    "application/rtf"
    "text/rtf"
    "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    "application/vnd.openxmlformats-officedocument.presentationml.slideshow"
    "application/vnd.ms-powerpoint.presentation.macroEnabled.12"
    "application/vnd.ms-powerpoint"
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    "application/vnd.ms-excel.sheet.macroEnabled.12"
    "application/vnd.ms-excel"
    # OpenDocument too: Dolphin turns off opendocumentthumbnail, which also claims the formats
    # above (plasma.nix).
    "application/vnd.oasis.opendocument.text"
    "application/vnd.oasis.opendocument.spreadsheet"
    "application/vnd.oasis.opendocument.presentation"
    "application/vnd.oasis.opendocument.graphics"
  ];
  # convert COMMAND INPUT OUTPUT-NAME FORMAT EXTRA-XML writes $work/OUTPUT-NAME.
  convert = ''
    fonts=''${XDG_DATA_HOME:-$HOME/.local/share}/onlyoffice/desktopeditors/data/fonts/AllFonts.js
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    xml() { sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' <<<"$1"; }
    convert() {
      if [ ! -f "$fonts" ]; then
        echo "$1: no $fonts; open ONLYOFFICE once to create it" >&2
        exit 1
      fi
      mkdir "$work/tmp"
      cat >"$work/params.xml" <<EOF
    <?xml version="1.0" encoding="utf-8"?>
    <TaskQueueDataConvert>
    <m_sFileFrom>$(xml "$2")</m_sFileFrom>
    <m_sFileTo>$work/$3</m_sFileTo>
    <m_nFormatTo>$4</m_nFormatTo>
    <m_sAllFontsPath>$(xml "$fonts")</m_sAllFontsPath>
    <m_sTempDir>$work/tmp</m_sTempDir>
    <m_bIsNoBase64>true</m_bIsNoBase64>
    $5
    </TaskQueueDataConvert>
    EOF
      bwrap --dev-bind / / --ro-bind ${onlyoffice.fhsenv}/usr/share/fonts /usr/share/fonts -- \
        ${onlyoffice.derivation}/share/desktopeditors/converter/x2t "$work/params.xml" >&2
    }
  '';
  thumbnail = writeShellApplication {
    name = "spawnkit-office-thumbnail";
    runtimeInputs = [ bubblewrap ];
    text = ''
      # spawnkit-office-thumbnail SIZE INPUT OUTPUT: write INPUT's first page as a PNG that fits
      # in SIZE x SIZE pixels to OUTPUT.
      if [ $# -ne 3 ]; then
        echo "usage: spawnkit-office-thumbnail SIZE INPUT OUTPUT" >&2
        exit 2
      fi
      size=$1 input=$(realpath -- "$2") output=$3
      ${convert}
      # Format 1029 is an image; thumbnail format 4 is PNG, keeping the page's aspect.
      convert spawnkit-office-thumbnail "$input" page.png 1029 \
        "<m_oThumbnail><format>4</format><aspect>1</aspect><first>true</first><width>$size</width><height>$size</height></m_oThumbnail>"
      mv "$work/page.png" "$output"
    '';
  };
  pdf = writeShellApplication {
    name = "spawnkit-office-pdf";
    runtimeInputs = [ bubblewrap ];
    text = ''
      # spawnkit-office-pdf INPUT OUTPUT: write every page of INPUT as a PDF to OUTPUT.
      if [ $# -ne 2 ]; then
        echo "usage: spawnkit-office-pdf INPUT OUTPUT" >&2
        exit 2
      fi
      input=$(realpath -- "$1") output=$2
      ${convert}
      convert spawnkit-office-pdf "$input" document.pdf 513 ""
      mv "$work/document.pdf" "$output"
    '';
  };
in
symlinkJoin {
  name = "spawnkit-office-thumbnailer";
  paths = [
    thumbnail
    pdf
    (writeTextDir "share/thumbnailers/spawnkit-office.thumbnailer" ''
      [Thumbnailer Entry]
      TryExec=${lib.getExe thumbnail}
      Exec=${lib.getExe thumbnail} %s %i %o
      MimeType=${lib.concatStringsSep ";" mimeTypes};
    '')
  ];
}
