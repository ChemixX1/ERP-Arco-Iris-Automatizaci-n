"""Separación de tablas rasterizadas de seis columnas, sin OCR de página completa."""
from dataclasses import dataclass

import numpy as np
import pdfplumber
from PIL import Image


@dataclass
class Fila:
    ref: str
    celdas: list


def lineas(tinta, eje, fraccion):
    coords = np.flatnonzero(tinta.mean(axis=eje) >= fraccion)
    if not len(coords):
        return []
    return [(int(xs[0]), int(xs[-1])) for xs in np.split(coords, np.where(np.diff(coords)>1)[0]+1)]


def recortar(im, xs, ys):
    for (_, y1), (y2, _) in zip(ys, ys[1:]):
        if y2 - y1 < 8:
            continue
        yield [im.crop((x1+1, y1+1, x2, y2))
               for (_, x1), (x2, _) in zip(xs, xs[1:])]


def tablas(ruta):
    filas, resumen = [], []
    with pdfplumber.open(ruta) as documento:
        for pagina in documento.pages:
            for n, obj in enumerate(sorted(pagina.images, key=lambda a:a['top']), 1):
                w,h = obj['srcsize']
                if w < 550 or h < 55:
                    continue
                ref = f"pág. {pagina.page_number}, cuadro {n}"
                datos = obj['stream'].get_data()
                if len(datos) != w*h*3:
                    raise ValueError(f"{ref}. No se reconoce el formato de la imagen. Usar Excel.")
                im = Image.frombytes('RGB', (w,h), datos)
                k = np.array(im.convert('L')) < 40
                xs, ys = lineas(k, 0, .63), lineas(k, 1, .75)
                if len(xs) == 2 and len(ys) >= 5:
                    # El pie puede tener texto sin líneas verticales interiores.
                    if h - ys[-1][1] > 13:
                        ys.append((h,h))
                    resumen.extend(c[0] for c in recortar(im,xs,ys))
                    continue
                if len(xs)!=7 or len(ys)<2:
                    raise ValueError(f"{ref}. Se esperaban seis columnas delimitadas.")
                # Un salto de captura puede recortar la línea superior o inferior.
                for superior, franja in [(True,(0,ys[0][0])),(False,(ys[-1][1]+1,h))]:
                    y0,y1=franja
                    if y1-y0 < 9:
                        continue
                    if (k[y0:y1,xs[1][1]+2:xs[2][0]-1].sum()>8 or
                        k[y0:y1,xs[3][1]+2:xs[4][0]-1].sum()>6):
                        if superior:
                            ys.insert(0,(-1,-1))
                        else:
                            ys.append((h,h))
                for i,c in enumerate(recortar(im,xs,ys),1):
                    filas.append(Fila(f"{ref}, fila {i}", c))
    if not filas:
        raise ValueError("No se detectaron partidas en imágenes.")
    return filas, resumen
