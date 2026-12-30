"""Corrige la lectura de fuentes incrustadas sin tabla ToUnicode en pdfminer.

El ERP escribe así los tramos junto a un guion largo («07:30 – 19:30 H»). pdfminer calcula mal la posición
de cada segmento del cmap de formato 4 y devuelve otras letras («6DE85»), sin avisar del cambio.
"""
import struct

from pdfminer.pdffont import TrueTypeFont


def _cmap_formato_4(self, fp, char2gid):
    fp.read(4)
    segmentos = struct.unpack(">HHHH", fp.read(8))[0] // 2

    def leer(tipo):
        return struct.unpack(f">{segmentos}{tipo}", fp.read(2 * segmentos))

    finales = leer("H")
    fp.read(2)
    inicios, deltas = leer("H"), leer("h")
    base = fp.tell()
    saltos = leer("H")
    for i, (inicio, final, delta, salto) in enumerate(zip(inicios, finales, deltas, saltos, strict=True)):
        if inicio > final or inicio == 0xFFFF:
            continue
        if not salto:
            char2gid.update((c, (c + delta) & 0xFFFF) for c in range(inicio, final + 1))
            continue
        # El salto se mide desde su propia casilla. pdfminer omite «2 * i».
        fp.seek(base + 2 * i + salto)
        for c in range(inicio, final + 1):
            dato = fp.read(2)
            if len(dato) < 2:
                break
            glifo = struct.unpack(">H", dato)[0]
            if glifo:
                char2gid[c] = (glifo + delta) & 0xFFFF


TrueTypeFont.parse_cmap_format_4 = _cmap_formato_4
