"""truetype-fonts.py OUT DIR...: collect the fonts under the DIRs in OUT, CFF ones as TrueType.

A font that also exists as TrueType is taken from there. Variable CFF2 fonts are left out:
the static ones cover the same scripts (IBM Plex Sans for Chinese, Japanese and Korean).
"""

import os
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor

from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTCollection, TTFont, newTable

MAXP_ZERO = (
    "maxTwilightPoints maxStorage maxFunctionDefs maxInstructionDefs maxStackElements "
    "maxSizeOfInstructions maxComponentElements maxPoints maxContours maxCompositePoints "
    "maxCompositeContours maxComponentDepth"
).split()


def to_truetype(font):
    glyphs = font.getGlyphSet()
    order = font.getGlyphOrder()
    error = font["head"].unitsPerEm / 1000
    outlines = {}
    for name in order:
        pen = TTGlyphPen(None)
        glyphs[name].draw(Cu2QuPen(pen, error, reverse_direction=True))
        outlines[name] = pen.glyph()
    font["loca"] = newTable("loca")
    font["glyf"] = glyf = newTable("glyf")
    glyf.glyphOrder = order
    glyf.glyphs = outlines
    for tag in ("CFF ", "VORG"):
        if tag in font:
            del font[tag]
    glyf.compile(font)
    metrics = font["hmtx"].metrics
    for name in order:
        metrics[name] = (metrics[name][0], getattr(outlines[name], "xMin", 0))
    maxp = font["maxp"]
    maxp.tableVersion = 0x00010000
    maxp.maxZones = 1
    for field in MAXP_ZERO:
        setattr(maxp, field, 0)
    post = font["post"]
    # Format 2 stores glyph names, which cannot describe more than 32767 glyphs.
    post.formatType = 2.0 if len(order) < 32768 else 3.0
    post.extraNames = []
    post.mapping = {}
    post.glyphOrder = order
    font.sfntVersion = "\0\1\0\0"


def convert(job):
    source, out = job
    stem, ext = os.path.splitext(os.path.basename(source))
    if ext == ".ttc":
        fonts = TTCollection(source).fonts
        if any("CFF2" in font for font in fonts):
            return
        if not any("CFF " in font for font in fonts):
            shutil.copyfile(source, os.path.join(out, stem + ext))
            return
        for number, font in enumerate(fonts):
            to_truetype(font)
            font.save(os.path.join(out, f"{stem}-{number}.ttf"))
        return
    font = TTFont(source)
    if "CFF2" in font:
        return
    if "CFF " in font:
        to_truetype(font)
        font.save(os.path.join(out, stem + ".ttf"))
    elif "glyf" in font or "CBDT" in font:
        shutil.copyfile(source, os.path.join(out, stem + ".ttf"))


def main():
    out, *roots = sys.argv[1:]
    os.makedirs(out)
    chosen = {}
    for root in roots:
        for folder, _, names in os.walk(root, followlinks=True):
            for name in sorted(names):
                stem, ext = os.path.splitext(name)
                # Hidden files are macOS metadata that some font archives carry.
                if ext not in (".ttf", ".otf", ".ttc") or name.startswith("."):
                    continue
                if stem not in chosen or ext == ".ttf":
                    chosen[stem] = os.path.join(folder, name)
    workers = int(os.environ.get("NIX_BUILD_CORES") or 0) or None
    with ProcessPoolExecutor(workers) as pool:
        list(pool.map(convert, [(path, out) for path in chosen.values()]))


if __name__ == "__main__":
    main()
