"""OCR de celdas en Windows, sin red ni procesos por partida.

En capturas de Excel sin pérdidas se puede comprobar la forma de cada
carácter píxel a píxel. Para otras tipografías se usa Windows OCR en lote.
No hay datos de cotizaciones ni imágenes de entrenamiento almacenados.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from functools import lru_cache
import os
from pathlib import Path
import string
import subprocess
import tempfile

import numpy as np
from PIL import Image


@lru_cache(maxsize=1)
def _gdi():
    """GDI sobre un bitmap en memoria, sin acceder a la pantalla del usuario."""
    gdi = ctypes.WinDLL("gdi32")
    gdi.CreateCompatibleDC.restype = wintypes.HDC
    gdi.CreateDIBSection.restype = wintypes.HBITMAP
    gdi.CreateFontW.restype = wintypes.HFONT
    gdi.SelectObject.restype = wintypes.HANDLE
    return gdi


def _render(texto, fuente="Arial", altura=-13, peso=400, ancho=28):
    gdi = _gdi()
    handle = ctypes.c_void_p
    dc = handle(gdi.CreateCompatibleDC(None))
    puntero = handle()
    # BITMAPINFOHEADER de 40 bytes, DIB de 32 bits con origen superior.
    cabecera = (ctypes.c_int32 * 11)(40, ancho, -60, 0x200001)
    bmp = handle(gdi.CreateDIBSection(dc, ctypes.byref(cabecera), 0, ctypes.byref(puntero), None, 0))
    tipo = handle(gdi.CreateFontW(altura, 0, 0, 0, peso, 0, 0, 0, 1, 0, 0, 5, 0, fuente))
    original = handle(gdi.SelectObject(dc, bmp))
    fuente_inicial = handle(gdi.SelectObject(dc, tipo))
    try:
        if not (dc.value and bmp.value and tipo.value and puntero.value):
            raise OSError("No se pudo inicializar el reconocimiento de caracteres.")
        gdi.PatBlt(dc, 0, 0, ancho, 60, 0x00FF0062)  # WHITENESS
        gdi.TextOutW(dc, 3, 12, texto, len(texto))
        tam = wintypes.SIZE()
        gdi.GetTextExtentPoint32W(dc, texto, len(texto), ctypes.byref(tam))
        gdi.GdiFlush()
        pixeles = ctypes.string_at(puntero.value, ancho * 60 * 4)
    finally:
        gdi.SelectObject(dc, fuente_inicial)
        gdi.SelectObject(dc, original)
        gdi.DeleteObject(tipo)
        gdi.DeleteObject(bmp)
        gdi.DeleteDC(dc)
    return tam.cx, np.frombuffer(pixeles, np.uint8).reshape((60, ancho, 4))[:, :, 2::-1]


_UMBRALES = (128, 205, 64)
_ALFABETO = (string.ascii_uppercase + string.digits + string.punctuation +
             string.ascii_lowercase + "ÁÉÍÓÚÑÜº°²³Øø±×áéíóúñü¼½¾–—")


@lru_cache(maxsize=1)
def _plantillas():
    """Firmas del interior de cada letra. Los bordes varían con el vecino."""
    modelos = []
    for peso in (400, 700):
        for letra in _ALFABETO:
            ancho, render = _render(letra, peso=peso)
            if not 1 < ancho <= 25:
                continue
            muestra = render[12:28, 3:3 + ancho].transpose((1, 0, 2))
            margen = int(ancho >= 4)
            for umbral in _UMBRALES:
                bits = np.packbits(muestra[:, :, 1] < umbral, axis=1)
                firma = bits[margen:ancho - margen].tobytes()
                if any(firma):
                    modelos.append((letra, ancho, margen, firma, 255 - muestra.astype("i2"), umbral))
    return modelos


def _leer_linea(linea):
    """Encuentra la secuencia global de menor error de reproducción RGB."""
    if linea.min() > 10:  # títulos impresos con tinta de color
        fondo = linea.min(axis=(0, 1))
        linea = np.uint8(np.clip((linea.astype(float) - fondo) * 255 /
                                  np.maximum(1, 255 - fondo), 0, 255))
    imagen = np.pad(linea, ((0, 0), (3, 3), (0, 0)), constant_values=255).transpose((1, 0, 2))
    tinta = 255 - imagen.astype("i2")
    bandas = {t: np.packbits(imagen[:, :, 1] < t, axis=1).tobytes() for t in _UMBRALES}
    opciones = {}
    for letra, ancho, margen, firma, mascara, umbral in _plantillas():
        banda = bandas[umbral]
        pos = banda.find(firma)
        while pos >= 0:
            x = pos // 2 - margen
            if pos % 2 == 0 and x >= 0 and x + ancho <= len(tinta):
                error = np.abs(tinta[x:x + ancho] - mascara).sum()
                if error < 4500:
                    opciones.setdefault(x, []).append((ancho, error, letra))
            pos = banda.find(firma, pos + 1)

    costos = np.full(len(tinta) + 1, np.inf)
    costos[0] = 0
    camino = [None] * len(costos)
    for x, columna in enumerate(tinta.sum(axis=(1, 2))):
        # Saltar una columna cuesta su tinta. Así no se inventan caracteres.
        if costos[x] + columna < costos[x + 1]:
            costos[x + 1] = costos[x] + columna
            camino[x + 1] = (x, None)
        for ancho, error, letra in opciones.get(x, ()):
            valor = costos[x] + error + 40
            if valor < costos[x + ancho]:
                costos[x + ancho] = valor
                camino[x + ancho] = (x, letra)
    fin, letras = len(tinta), []
    while fin:
        inicio, letra = camino[fin]
        if letra:
            letras.append((inicio, fin, letra))
        fin = inicio
    salida, anterior = [], None
    for inicio, fin, letra in reversed(letras):
        if anterior is not None:
            salida.append(" " * round((inicio - anterior) / 4))
        salida.append(letra)
        anterior = fin
    return "".join(salida), costos[-1] / max(tinta.sum(), 1)


def _regular(rgb):
    # En Arial de 13 px las mayúsculas ocupan 10 filas. Las tres filas
    # adicionales arriba y abajo preservan las tildes y los descendentes.
    # Los bordes de selección de Excel a veces cubren hasta cuatro
    # filas de píxeles. Se descartan antes de detectar los renglones.
    limites = np.flatnonzero((rgb[:5, :, 1] < 150).mean(axis=1) > .85)
    if limites.size:
        rgb = rgb[limites[-1] + 1:]
    if len(rgb) and rgb[0, -1, 1] < 150 and np.count_nonzero(rgb[0, :, 1] < 150) == 1:
        rgb = rgb[1:]
    proyeccion = (rgb.min(axis=2) < 150).sum(axis=1).astype(float)
    extendida = np.pad(rgb, ((4, 4), (0, 0), (0, 0)), constant_values=255)
    partes = []
    while proyeccion.any():
        y = int(np.argmax(np.convolve(np.pad(proyeccion, 10), np.ones(10), "valid"))) - 10
        proyeccion[max(0, y - 3):y + 13] = 0
        linea = extendida[y + 1:y + 17]
        if len(linea) != 16:
            return None
        texto, error = _leer_linea(linea)
        if error > (0.042 if linea.min() > 10 else 0.016) or not texto:
            return None
        partes.append((y, texto))
    return "\n".join(texto for _, texto in sorted(partes))


# Los códigos de UM muy cortos (ej. M o M2) suelen no ser detectados por
# los motores de OCR de párrafos. Se coteja el código completo con formas
# tipográficas habituales y se descartan coincidencias dudosas.
_UNIDADES = (
    "GLB MES EST M2 M3 KG UND ML UNID PTO. UNID. M PTO KIT PULG2 PULG3 "
    "H HORA HH HM CJ T KG. TON UN KM CM CM2 CM3 L NRO PZA UND. SERV HR "
    "HRS DIA PAR MT MTS U. LT JGO GBL MTL UNIDAD UNI GAL TM ML. PULG "
    "PUNTO LTS LOTE SET VIAJE TUBO C/U DÍA UN. PZ SC/D H.H. M² M³"
).split()
_FUENTES = (("Arial Narrow", -14), ("Calibri", -15), ("Arial", -13),
            ("Segoe UI", -14), ("Calibri", -16), ("Arial Narrow", -15),
            ("Segoe UI", -13), ("Arial", -14), ("Tahoma", -13))


def _recortar(rgb):
    y, x = np.where(rgb.min(axis=-1) < 180)
    return rgb[y.min():y.max() + 1, x.min():x.max() + 1]


def _rasgos(recorte):
    gris = Image.fromarray(recorte).convert("L")
    img = 255 - np.asarray(gris.resize((32, 16)), dtype=float)
    # Contorno, densidad proyectada sobre cada eje y sectores verticales.
    vector = np.concatenate([img.ravel(), np.tile(img.mean(0), 15),
                             np.tile(img.mean(1), 30), np.tile(img[:, :10].mean(1), 20),
                             np.tile(img[:, 10:20].mean(1), 20)])
    return gris.width / gris.height, vector


@lru_cache(maxsize=1)
def _modelos_um():
    return {u: [_rasgos(_recortar(_render(u, letra, alto, ancho=100)[1]))
                for letra, alto in _FUENTES] for u in _UNIDADES}


@lru_cache(maxsize=256)
def _unidad(pixeles, ancho):
    recorte = np.frombuffer(pixeles, np.uint8).reshape((-1, ancho, 3))
    proporcion, vector = _rasgos(recorte)
    orden = sorted((min(np.abs(v - vector).mean() + abs(np.log(p / proporcion)) * 25
                        for p, v in formas), unidad)
                   for unidad, formas in _modelos_um().items())
    if orden[0][0] <= 30 and orden[1][0] - orden[0][0] >= 1.1:
        return orden[0][1]
    return None


def _ocr_windows(celdas):
    """Agrupa los recortes en paneles y asocia cada palabra a su celda."""
    paneles, areas = [], []
    for indice, celda in enumerate(celdas):
        recorte = celda.convert("L")
        recorte.thumbnail((2250, 2250))
        if not paneles or alto + recorte.height + 30 > 2350:
            paneles.append([])
            areas.append([])
            alto = 12
        paneles[-1].append((recorte, alto))
        areas[-1].append((alto - 8, alto + recorte.height + 8, indice))
        alto += recorte.height + 16
    with tempfile.TemporaryDirectory(prefix="cotiza_ocr_") as carpeta:
        for n, panel in enumerate(paneles):
            ancho = max(120, max(im.width for im, _ in panel) + 24)
            img = Image.new("L", (ancho, panel[-1][1] + panel[-1][0].height + 12), 255)
            for recorte, y in panel:
                img.paste(recorte, (12, y))
            img.resize((ancho * 3, img.height * 3), Image.Resampling.LANCZOS).convert("RGB").save(
                Path(carpeta, f"{n:05}.png"))
        script = Path(__file__).with_name("ocr.ps1").read_text(encoding="utf-8")
        resultado = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            env=dict(os.environ, COTIZA_PNG=carpeta),
            capture_output=True, encoding="utf-8", errors="replace", timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if resultado.returncode:
            raise ValueError("Error en el OCR local de Windows. " + resultado.stderr[:250])
    palabras = [[] for _ in celdas]
    for linea in resultado.stdout.splitlines():
        panel, x, y, w, h, texto = linea.split("|", 5)
        centro = (int(y) + int(h) / 2) / 3
        for inicio, fin, i in areas[int(Path(panel).stem)]:
            if inicio <= centro < fin:
                palabras[i].append((centro, int(x), texto))
                break
    textos = []
    for lista in palabras:
        renglones = []
        for centro, x, palabra in sorted(lista):
            if not renglones or centro - renglones[-1][0] > 9:
                renglones.append((centro, []))
            renglones[-1][1].append((x, palabra))
        textos.append("\n".join(" ".join(t for x, t in sorted(linea)) for _, linea in renglones))
    return textos


def reconocer(celdas: list[Image.Image]) -> list[str]:
    """Devuelve un texto por celda RGB sin bordes, en el orden de entrada."""
    if os.name != "nt":
        raise ValueError("La lectura de capturas requiere Windows con reconocimiento de texto en español.")
    resultado, pendientes = [], []
    cache = {}
    for n, celda in enumerate(celdas):
        rgb = np.asarray(celda.convert("RGB"))
        if not rgb.size or rgb.min() >= 180:
            resultado.append("")
            continue
        recorte = _recortar(rgb)
        clave = (recorte.shape, recorte.tobytes())
        if clave in cache:
            resultado.append(cache[clave])
            continue
        texto = _regular(rgb)
        if not texto and 45 <= celda.width <= 75:
            if len(recorte) > 10:
                # Un marcador de esquina de Excel no forma parte de la UM.
                densidad = (recorte.min(axis=2) < 150).sum(axis=1)
                y = np.argmax(np.convolve(densidad, np.ones(10), "valid"))
                recorte = _recortar(recorte[y:y + 10])
            if len(recorte) == 10:
                texto = _unidad(recorte.tobytes(), recorte.shape[1])
        if not texto:
            pendientes.append(n)
        else:
            cache[clave] = texto
        resultado.append(texto)
    if pendientes:
        textos = _ocr_windows([celdas[i] for i in pendientes])
        for i, texto in zip(pendientes, textos):
            resultado[i] = texto.strip()
    return resultado

