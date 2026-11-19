"""Código de barras Interleaved 2 of 5 (ITF) em SVG, como exige a FEBRABAN.

Barra estreita de 1 unidade, larga de 3 (razão 3:1); início = estreita/estreita
barra-espaço-barra-espaço; fim = larga, estreita, estreita (barra-espaço-barra).
"""

PADROES = {
    "0": "nnwwn", "1": "wnnnw", "2": "nwnnw", "3": "wwnnn", "4": "nnwnw",
    "5": "wnwnn", "6": "nwwnn", "7": "nnnww", "8": "wnnwn", "9": "nwnwn",
}


def _larguras(digitos: str, estreita: int, larga: int):
    """Sequência (largura, é_barra) do símbolo completo."""
    if len(digitos) % 2 or not digitos.isdigit():
        raise ValueError("ITF exige quantidade par de dígitos")
    w = {"n": estreita, "w": larga}
    seq = [(estreita, True), (estreita, False), (estreita, True), (estreita, False)]
    for i in range(0, len(digitos), 2):
        barras, espacos = PADROES[digitos[i]], PADROES[digitos[i + 1]]
        for b, e in zip(barras, espacos):
            seq.append((w[b], True))
            seq.append((w[e], False))
    seq += [(larga, True), (estreita, False), (estreita, True)]
    return seq


def svg(digitos: str, altura_mm: float = 13.0, estreita_mm: float = 0.25) -> str:
    """SVG com unidades em mm (largura total ≈ 103 mm para 44 dígitos)."""
    seq = _larguras(digitos, 1, 3)
    total = sum(l for l, _ in seq)
    x = 0
    rects = []
    for largura, barra in seq:
        if barra:
            rects.append(f'<rect x="{x}" y="0" width="{largura}" height="100"/>')
        x += largura
    largura_mm = total * estreita_mm
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{largura_mm:.2f}mm" '
            f'height="{altura_mm}mm" viewBox="0 0 {total} 100" preserveAspectRatio="none" '
            f'shape-rendering="crispEdges" role="img" aria-label="Código de barras {digitos}">'
            f'<rect width="{total}" height="100" fill="#fff"/><g fill="#000">{"".join(rects)}</g></svg>')


def decodificar(seq_larguras) -> str:
    """Inverso de _larguras (usado nos testes para provar que o símbolo é legível)."""
    corpo = seq_larguras[4:-3]
    inverso = {v: k for k, v in PADROES.items()}
    out = []
    for i in range(0, len(corpo), 10):
        bloco = corpo[i:i + 10]
        barras = "".join("w" if l > 1 else "n" for l, _ in bloco[0::2])
        espacos = "".join("w" if l > 1 else "n" for l, _ in bloco[1::2])
        out.append(inverso[barras] + inverso[espacos])
    return "".join(out)
