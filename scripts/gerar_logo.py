"""Gera os arquivos do logo Vilma (opção A) com o texto convertido em contorno.

    .venv/bin/python scripts/gerar_logo.py
"""
from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTCollection

RAIZ = Path(__file__).resolve().parents[1]
SAIDA = RAIZ / "docs" / "marca"
AMEIXA, ROSA, NOITE = "#69306D", "#F2D7EE", "#0E103D"

fonte = TTCollection("/System/Library/Fonts/Helvetica.ttc").fonts[1]  # Helvetica Bold
gs, cmap = fonte.getGlyphSet(), fonte.getBestCmap()
UPM = fonte["head"].unitsPerEm


def texto_em_path(texto: str, altura_maiuscula: float, x0: float, base: float, kern=-0.02):
    """Desenha o texto como path SVG. Retorna (d, largura, bbox)."""
    cap = fonte["OS/2"].sCapHeight or 0.717 * UPM
    esc = altura_maiuscula / cap
    pen, bpen = SVGPathPen(gs), BoundsPen(gs)
    x = 0
    for ch in texto:
        g = cmap[ord(ch)]
        t = (esc, 0, 0, -esc, x0 + x * esc, base)
        gs[g].draw(TransformPen(pen, t))
        gs[g].draw(TransformPen(bpen, t))
        x += gs[g].width + kern * UPM
    return pen.getCommands(), (x - kern * UPM) * esc, bpen.bounds


def icone(tam=100):
    # V centrado opticamente no quadrado
    _, _, (x1, y1, x2, y2) = texto_em_path("V", 0.50 * tam, 0, 0)
    w, h = x2 - x1, y2 - y1
    d, _, _ = texto_em_path("V", 0.50 * tam, (tam - w) / 2 - x1, (tam - h) / 2 - y1 + 0.01 * tam)
    return (f'<rect width="{tam}" height="{tam}" rx="{0.24 * tam:.1f}" fill="{AMEIXA}"/>'
            f'<path d="{d}" fill="{ROSA}"/>')


def svg(w, h, corpo):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.1f} {h:.1f}" '
            f'width="{w:.0f}" height="{h:.0f}" role="img" aria-label="Vilma">{corpo}</svg>\n')


def main():
    SAIDA.mkdir(parents=True, exist_ok=True)
    (SAIDA / "vilma-icone.svg").write_text(svg(100, 100, icone()), encoding="utf-8")
    # horizontal: ícone 100 + espaço 26 + palavra com altura de maiúscula 52
    d, larg, _ = texto_em_path("Vilma", 52, 126, 76)
    W = 126 + larg + 8
    (SAIDA / "vilma-logo-horizontal.svg").write_text(
        svg(W, 100, icone() + f'<path d="{d}" fill="{NOITE}"/>'), encoding="utf-8")
    d, larg, _ = texto_em_path("Vilma", 52, 0, 60)
    (SAIDA / "vilma-palavra.svg").write_text(svg(larg + 2, 72, f'<path d="{d}" fill="{NOITE}"/>'),
                                             encoding="utf-8")
    print("SVGs em", SAIDA)


if __name__ == "__main__":
    main()
