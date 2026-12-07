"""Generates the Vilma logo files (option A) with the text converted to outlines.

    .venv/bin/python scripts/make_logo.py
"""
from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTCollection

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "brand"
PLUM, PINK, NIGHT = "#69306D", "#F2D7EE", "#0E103D"

font = TTCollection("/System/Library/Fonts/Helvetica.ttc").fonts[1]  # Helvetica Bold
gs, cmap = font.getGlyphSet(), font.getBestCmap()
UPM = font["head"].unitsPerEm


def text_to_path(text: str, cap_height: float, x0: float, baseline: float, kern=-0.02):
    """Draws the text as an SVG path. Returns (d, width, bbox)."""
    cap = font["OS/2"].sCapHeight or 0.717 * UPM
    scale = cap_height / cap
    pen, bpen = SVGPathPen(gs), BoundsPen(gs)
    x = 0
    for ch in text:
        g = cmap[ord(ch)]
        t = (scale, 0, 0, -scale, x0 + x * scale, baseline)
        gs[g].draw(TransformPen(pen, t))
        gs[g].draw(TransformPen(bpen, t))
        x += gs[g].width + kern * UPM
    return pen.getCommands(), (x - kern * UPM) * scale, bpen.bounds


def icon(size=100):
    # V optically centered in the square
    _, _, (x1, y1, x2, y2) = text_to_path("V", 0.50 * size, 0, 0)
    w, h = x2 - x1, y2 - y1
    d, _, _ = text_to_path("V", 0.50 * size, (size - w) / 2 - x1, (size - h) / 2 - y1 + 0.01 * size)
    return (f'<rect width="{size}" height="{size}" rx="{0.24 * size:.1f}" fill="{PLUM}"/>'
            f'<path d="{d}" fill="{PINK}"/>')


def svg(w, h, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.1f} {h:.1f}" '
            f'width="{w:.0f}" height="{h:.0f}" role="img" aria-label="Vilma">{body}</svg>\n')


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "vilma-icon.svg").write_text(svg(100, 100, icon()), encoding="utf-8")
    # horizontal: icon 100 + gap 26 + wordmark with cap height 52
    d, width, _ = text_to_path("Vilma", 52, 126, 76)
    W = 126 + width + 8
    (OUT / "vilma-logo-horizontal.svg").write_text(
        svg(W, 100, icon() + f'<path d="{d}" fill="{NIGHT}"/>'), encoding="utf-8")
    d, width, _ = text_to_path("Vilma", 52, 0, 60)
    (OUT / "vilma-wordmark.svg").write_text(svg(width + 2, 72, f'<path d="{d}" fill="{NIGHT}"/>'),
                                            encoding="utf-8")
    print("SVGs in", OUT)


if __name__ == "__main__":
    main()
