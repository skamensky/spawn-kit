# FONTS with every PostScript-outline (CFF) font converted to TrueType, for ONLYOFFICE. Its PDF
# writer cannot embed CFF fonts: it puts another font in their place but keeps the glyph
# numbers, so the text turns into other letters (Hebrew in David CLM, for one).
{
  lib,
  runCommand,
  python3,
  fonts,
}:
runCommand "truetype-document-fonts"
  { nativeBuildInputs = [ (python3.withPackages (p: [ p.fonttools ])) ]; }
  ''
    python3 ${./truetype-fonts.py} "$out/share/fonts/truetype" ${
      lib.concatMapStringsSep " " (font: "${font}/share/fonts") fonts
    }
  ''
