"""Adaptador de la planilla comercial rasterizada. Todo el OCR se ejecuta localmente."""
from decimal import Decimal
import re
import numpy as np
from .grilla import tablas
from .digitos import numero
from .resumen import leer_resumen


def _tiene_texto(im):
    return (np.asarray(im.convert('L'))[3:-2, 1:-1] < 160).sum() > 5


def leer_tablas(ruta):
    from .texto_ocr import reconocer
    filas, pie = tablas(ruta)
    doc = leer_resumen(pie)
    partidas, avisos = [], ["Lectura de imágenes. Revisar descripciones, códigos y unidades contra el PDF."]
    if not filas or filas[0].celdas[0].height<30:
        raise ValueError("Falta el título de la tabla comercial.")
    # Verificar que la primera fila sea realmente un encabezado de tabla.
    try:
        if numero(filas[0].celdas[3],0) is not None:
            raise ValueError("El cuadro inicial no tiene títulos.")
    except ValueError as exc:
        if "altura" not in str(exc):
            raise
    numeros = []
    for fila in filas[1:]:
        try:
            valores = [numero(im, j) for j, im in enumerate(fila.celdas[3:])]
            if any(v is None for v in valores) and not all(v is None for v in valores):
                raise ValueError("se encontraron columnas de importe incompletas")
            if valores[0] is None and _tiene_texto(fila.celdas[2]):
                raise ValueError("hay unidad de medida sin cantidades")
            numeros.append(valores)
        except ValueError as exc:
            raise ValueError(f"{fila.ref}. {exc}") from exc
    textos = reconocer([celda for fila in filas[1:] for celda in fila.celdas[:3]])
    if len(textos)!=len(numeros)*3:
        raise ValueError("El OCR devolvió un número de celdas distinto del esperado.")
    grupo = ""
    for i,(fila,(cantidad,precio,parcial)) in enumerate(zip(filas[1:],numeros)):
        item, descripcion, um = [v.strip() for v in textos[3*i:3*i+3]]
        item = re.sub(r'\s+', '', item).replace(",", ".")
        if cantidad is None:
            if descripcion:
                grupo = " ".join(descripcion.split())
            elif _tiene_texto(fila.celdas[1]) or _tiene_texto(fila.celdas[0]):
                raise ValueError(f"{fila.ref}. No se pudo leer un agrupador.")
            continue
        if not re.fullmatch(r'\d+(?:\.\d+)*',item):
            avisos.append(f"{fila.ref}. Numeración para revisar ({item!r}).")
        partidas.append(dict(item=item, agrupador=grupo, codigo='', descripcion=descripcion,
                             um=um, cantidad=f"{cantidad:.2f}", precio=f"{precio:.2f}",
                             subtotal=f"{parcial:.2f}", origen=fila.ref))
    if not partidas:
        raise ValueError("No se reconocieron partidas con precios.")
    doc.update(partidas=partidas,avisos=avisos)
    return doc
