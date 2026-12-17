"""Lee y cuadra el resumen de seis renglones de una propuesta en imágenes.

La plantilla de Word usa Arial a 16 píxeles, con tasas y totales en negrita.
Generamos patrones de la fuente local, sin guardar imágenes ni importes modelo.
"""
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
import re

import numpy as np
from PIL import Image, ImageDraw, ImageFont


# El "SUBTOTAL" de esta plantilla ya incluye gastos y utilidad.
_FILAS = {
    "COSTO DIRECTO": "subtotal",
    "GASTOS GENERALES": "gastos",
    "UTILIDAD": "utilidad",
    "SUBTOTAL": "total",
    "IGV": "igv",
    "COSTO TOTAL": "total_con_igv",
}
_CON_TASA = {"gastos", "utilidad", "igv"}


def _recortar(tinta):
    y, x = np.nonzero(tinta > 0.4)
    if not len(x):
        raise ValueError("Falta texto en el resumen de costos.")
    return tinta[y.min():y.max() + 1, x.min():x.max() + 1]


@lru_cache(maxsize=64)
def _plantilla(texto, negrita):
    try:
        fuente = ImageFont.truetype("arialbd.ttf" if negrita else "arial.ttf", 16)
    except OSError as exc:
        raise ValueError("Se necesita la fuente Arial de Windows para leer el resumen.") from exc
    imagen = Image.new("L", (300, 25))
    ImageDraw.Draw(imagen).text((2, 0), texto, font=fuente, fill=255)
    return _recortar(np.asarray(imagen, dtype=np.float32) / 255)


def _distancia(tinta, texto, negrita):
    modelo = _plantilla(texto, negrita)
    alto, ancho = tinta.shape
    escala = (modelo.shape[1] / modelo.shape[0]) / (ancho / alto)
    patron = Image.fromarray(modelo).resize((ancho, alto), Image.Resampling.BILINEAR)
    # Penalizar cambios de proporción evita confundir trazos estrechos con cifras.
    return np.mean((np.asarray(patron) - tinta) ** 2) + 0.2 * abs(np.log(escala))


def _leer_cifras(tinta, negrita):
    # La imagen original tiene separaciones de un píxel entre caracteres.
    columnas = np.flatnonzero((tinta > 0.6).any(axis=0))
    if not len(columnas):
        return ""
    texto = ""
    for grupo in np.split(columnas, np.flatnonzero(np.diff(columnas) > 1) + 1):
        glifo = _recortar(tinta[:, grupo[0]:grupo[-1] + 1])
        if glifo.shape == (1, 1):
            # Un punto de un solo píxel no tiene contorno que comparar.
            # Se exige además su posición decimal y el cuadre de importes.
            texto += "."
            continue
        opciones = sorted((_distancia(glifo, c, negrita), c) for c in "0123456789.,%S/")
        error, caracter = opciones[0]
        if error > 0.11 or opciones[1][0] - error < 0.015:
            raise ValueError("Carácter ambiguo en el resumen de costos. Revise el original.")
        texto += caracter
    return texto


def _cuadrar(tasas, importes):
    montos = {k: Decimal(v) for k, v in importes.items()}
    for clave in _CON_TASA:
        base = montos["total" if clave == "igv" else "subtotal"]
        importe = base * Decimal(tasas[clave]) / 100
        if importe.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) != montos[clave]:
            raise ValueError(f"El porcentaje de {clave} no cuadra con su importe en el PDF.")
    if montos["subtotal"] + montos["gastos"] + montos["utilidad"] != montos["total"]:
        raise ValueError("El costo directo más gastos y utilidad no cuadra con el subtotal.")
    if montos["total"] + montos["igv"] != montos["total_con_igv"]:
        raise ValueError("El subtotal más IGV no cuadra con el costo total.")


def leer_resumen(resumen):
    """Devuelve las tasas y los importes leídos. Rechaza un pie ilegible o incoherente."""
    if len(resumen) != len(_FILAS):
        raise ValueError("Se esperaban seis filas de resumen en la propuesta.")
    cabecera, totales = {}, {}
    for imagen, (rotulo, clave) in zip(resumen, _FILAS.items()):
        tinta = 1 - np.asarray(imagen.convert("L"), dtype=np.float32) / 255
        nombre, tasa, valor = np.split(tinta, [round(imagen.width * f) for f in (0.60, 0.80)], axis=1)
        negrita = clave not in _CON_TASA
        nombre = _recortar(nombre)
        opciones = sorted((_distancia(nombre, t, negrita), t) for t in _FILAS)
        error, leido = opciones[0]
        if leido != rotulo or error > 0.22 or opciones[1][0] - error < 0.06:
            raise ValueError(f"No se reconoció la fila {rotulo} del resumen.")
        porcentaje = _leer_cifras(tasa, True)
        if clave in _CON_TASA:
            if not re.fullmatch(r"\d+(?:\.\d+)?%", porcentaje):
                raise ValueError(f"Porcentaje inválido en {rotulo}.")
            cabecera[clave] = porcentaje[:-1]
        elif porcentaje:
            raise ValueError(f"Porcentaje inesperado en {rotulo}.")
        importe = _leer_cifras(valor, negrita)
        if not re.fullmatch(r"S/(?:\d+|\d{1,3}(?:,\d{3})+)\.\d{2}", importe):
            raise ValueError(f"Se esperaba un importe en soles con dos decimales en {rotulo}.")
        totales[clave] = importe[2:].replace(",", "")
    _cuadrar(cabecera, totales)
    cabecera["moneda"] = "SOLES"
    return {"cabecera": cabecera, "totales": totales}
