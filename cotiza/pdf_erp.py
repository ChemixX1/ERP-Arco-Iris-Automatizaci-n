"""Lectura local de cotizaciones de servicios y propuestas con cuadros en imagen."""
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import re

import pdfplumber

from . import fuentes_pdf  # noqa: F401  Corrige la lectura de fuentes al importarse.


def _buscar(texto, patron):
    """Devuelve el primer grupo, sin confundir saltos de línea con datos."""
    encontrado = re.search(patron, texto, re.I | re.M)
    return " ".join(encontrado[1].split()) if encontrado else ""


def _fecha(texto):
    valor = _buscar(texto, r"\bFecha[ \t]*:[ \t]*(\d{1,2}[./-]\d{1,2}[./-]\d{4})\b")
    if not valor:
        return ""
    fecha = datetime.strptime(re.sub("[.-]", "/", valor), "%d/%m/%Y")
    return fecha.strftime("%d/%m/%Y")


def _cabecera_comercial(portada, cierre):
    # La fecha de revisión del formato no identifica la fecha de la propuesta.
    numero = _buscar(portada, r"^COTIZACI[OÓ]N\s+N[°º.]?\s*(\d+\s*[–—-]\s*\d{4})")
    return {
        "codigo": _buscar(portada, r"^CAIM *: *(CS-\d+-\d+)\b"),
        "cotizacion": re.sub(r"\s*[–—-]\s*", "-", numero),
        "fecha": _fecha(portada),
        "ruc": _buscar(portada, r"^RUC *: *(\d{11})\b"),
        "cliente": _buscar(portada, r"^CLIENTE *: *([\s\S]*?)(?=\nRUC\b)"),
        "solicitante": _buscar(portada, r"^ATENCI[OÓ]N *: *(.*)$"),
        "descripcion": _buscar(portada, r"^ASUNTO *: *([\s\S]*?)(?=\n(?:CAIM|De nuestra)\b)"),
        "observacion": _buscar(portada, r"^OBSERVACIONES *: *(.*)$"),
        "pago": _buscar(cierre, r"Forma de Pago *: *([\s\S]*?)(?=\n\d+\.|\nValidez)"),
        "validez": _buscar(cierre, r"Validez de (?:la )?oferta *: *(\d+)\s+d[ií]as"),
        "entrega": _buscar(cierre, r"(?:Duraci[oó]n de la obra|Tiempo de ejecuci[oó]n) *: *(\d+)\s+d[ií]as"),
        "moneda": _buscar(portada, r"^Tipo Moneda *: *(.*)$"),
        "gastos": "", "utilidad": "", "descuento": "",
    }


def _numero(valor):
    # El informe del ERP imprime 1,234.56. Una coma decimal no se debe eliminar.
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)\.\d+", valor):
        raise ValueError(f"Importe o cantidad de formato inesperado en el PDF: {valor!r}")
    return valor.replace(",", "")


def _partidas(paginas):
    # pdfplumber usa None para prolongaciones de celdas combinadas. Hay que
    # conservar las celdas vacías reales, que distinguen un título de un ítem.
    partida_ids = set()
    grupo, agrupador = "", ""
    for pagina in paginas:
        for tabla in pagina.extract_tables():
            for fila in tabla:
                celdas = [texto.strip() for texto in fila if texto is not None]
                if not celdas or not re.fullmatch(r"\d+(?:\.\d+)*", celdas[0]):
                    continue
                if len(celdas) != 6:
                    raise ValueError(f"Fila {celdas[0]} incompleta en página {pagina.page_number}.")
                item, descripcion, um, cantidad, precio, subtotal = celdas
                if not any(celdas[2:]) and item.isdigit() and descripcion:
                    grupo, agrupador = item, " ".join(descripcion.split())
                    continue
                if not all(celdas) or item in partida_ids:
                    raise ValueError(f"Ítem {item} incompleto o con numeración repetida.")
                if not grupo or not item.startswith(grupo + "."):
                    raise ValueError(f"El ítem {item} no tiene un agrupador coincidente.")
                partida_ids.add(item)
                yield {
                    "item": item, "agrupador": agrupador, "codigo": "",
                    "descripcion": descripcion, "um": um.upper(), "cantidad": _numero(cantidad),
                    "precio": _numero(precio), "subtotal": _numero(subtotal),
                }


def _resumen(texto, cabecera):
    totales = {}
    for clave, etiqueta in (("gastos", "Gastos Generales"), ("utilidad", "Utilidad"),
                            ("descuento", "Dsto")):
        linea = _buscar(texto, rf"^{etiqueta} +(.*)$")
        cabecera[clave] = _numero(_buscar(linea, r"\( *([\d.]+) *%\)"))
        totales[clave] = _numero(_buscar(linea, r"\) +([\d,.]+)$"))
    totales["subtotal"] = _numero(_buscar(texto, r"^Sub Total +([\d,.]+)$"))
    bruto = _numero(_buscar(texto, r"^Total +([\d,.]+)$"))
    totales["total"] = _numero(_buscar(texto, r"Valor de la Oferta +([\d,.]+)$"))
    if Decimal(bruto) - Decimal(totales["descuento"]) != Decimal(totales["total"]):
        raise ValueError("El descuento del PDF no concuerda con el valor de la oferta.")
    return totales


def _verificar(partidas, totales, tolerancia=Decimal(0)):
    if not partidas:
        raise ValueError("No se encontraron partidas en el informe del ERP.")
    for fila in partidas:
        parcial = Decimal(fila["cantidad"]) * Decimal(fila["precio"])
        if parcial.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) != Decimal(fila["subtotal"]):
            raise ValueError(f"Cantidad y precio no cuadran en el ítem {fila['item']}.")
    base = sum(Decimal(fila["subtotal"]) for fila in partidas)
    if abs(base - Decimal(totales["subtotal"])) > tolerancia:
        raise ValueError(f"Las partidas suman {base} y el PDF indica {totales['subtotal']}.")
    oferta = base + Decimal(totales["gastos"]) + Decimal(totales["utilidad"])
    if abs(oferta - Decimal(totales["descuento"]) - Decimal(totales["total"])) > tolerancia:
        raise ValueError("Los importes del PDF no cuadran con la oferta.")


def _leer_reporte(paginas, portada):
    codigo = _buscar(portada, r"N[uú]mero *: *(CS-\d+-\d+)\b")
    textos = [portada] + [pagina.extract_text() for pagina in paginas[1:]]
    for n, texto in enumerate(textos, 1):
        numero = _buscar(texto, r"N[uú]mero *: *(CS-\d+-\d+)\b")
        paginacion = _buscar(texto, r"^P[aá]g\.? +(\d+/\d+)")
        if numero != codigo or (paginacion and paginacion != f"{n}/{len(textos)}"):
            raise ValueError(f"Informe incompleto o página {n} de otra cotización.")
    cierre = "\n".join(textos)
    cabecera = {
        "codigo": codigo, "fecha": _fecha(portada),
        "cliente": _buscar(portada, r"^Señores *: *(.*)$"),
        # El único RUC del membrete corresponde al emisor, no al cliente.
        "ruc": "",
        "descripcion": _buscar(portada, r"^Descripci[oó]n *: *([\s\S]*?)\nTipo Moneda"),
        "solicitante": _buscar(portada, r"^Atenci[oó]n *: *(.*)$"),
        "observacion": _buscar(cierre, r"^OBSERVACIONES *: *([\s\S]*?)\nCOMENTARIOS"),
        "moneda": _buscar(portada, r"^Tipo Moneda *: *(.*)$"),
        "pago": _buscar(cierre, r"^CONDICIONES DE PAGO *: *(.*)$"),
        "validez": _buscar(cierre, r"^VALIDEZ DE OFERTA *: *(\d+)\s+D[IÍ]AS"),
        "entrega": _buscar(cierre, r"^TIEMPO EJECUCI[OÓ]N *: *(\d+)\s+D[IÍ]AS"),
    }
    totales = _resumen(cierre, cabecera)
    partidas = list(_partidas(paginas))
    _verificar(partidas, totales)
    avisos = ["El informe no indica el RUC del cliente ni los códigos de servicio."]
    for fila in partidas:
        unidad = _buscar(fila["agrupador"], r"\b(ML|M2|M²)$").replace("²", "2")
        if unidad and unidad != fila["um"]:
            avisos.append(f"Ítem {fila['item']}: el agrupador menciona {unidad} y la UM es {fila['um']}.")
    return {"cabecera": cabecera, "partidas": partidas, "totales": totales, "avisos": avisos}


def _celdas_visibles(fila):
    return [" ".join(str(texto).split()) for texto in fila if texto and str(texto).strip()]


_DIVISA_PDF = re.compile(r"(?:US\$|S/\.?|USD|PEN|\$)\s*", re.I)
_CIFRA_PDF = r"(?:\d+|\d{1,3}(?:,\d{3})+)\.\d+"
_MONEDA_PDF = r"(?:US\$|S/\.?|\$)?"


def _importe_celda(valor):
    limpio = _DIVISA_PDF.sub("", str(valor).replace("\u00a0", " ")).strip()
    return _numero(limpio) if re.fullmatch(_CIFRA_PDF, limpio) else ""


def _dolares(texto):
    return bool(re.search(r"US\$|(?<![\w\[])\$|\bUSD\b|D[ÓO]LARES(?:\s+AMERICANOS)?", texto, re.I))


def _resumen_comercial(paginas, cabecera):
    texto = "\n".join((pagina.extract_text() or "") for pagina in paginas)
    hallado = {}
    for pagina in paginas:
        for tabla in pagina.extract_tables() or []:
            for fila in tabla:
                celdas = _celdas_visibles(fila)
                if not celdas:
                    continue
                etiqueta = " ".join(celdas)
                importe = next((_importe_celda(celda) for celda in reversed(celdas) if _importe_celda(celda)), "")
                if re.search(r"COSTO DIRECTO", etiqueta, re.I) and importe:
                    hallado.setdefault("subtotal", importe)
                elif re.search(r"GASTOS GENERALES", etiqueta, re.I):
                    tasa = _buscar(etiqueta, r"\(\s*([\d.]+)\s*%\s*\)")
                    if tasa:
                        cabecera["gastos"] = tasa
                    if importe:
                        hallado["gastos"] = importe
                elif re.search(r"\bUTILIDAD\b", etiqueta, re.I):
                    tasa = _buscar(etiqueta, r"\(\s*([\d.]+)\s*%\s*\)")
                    if tasa:
                        cabecera["utilidad"] = tasa
                    if importe:
                        hallado["utilidad"] = importe
                elif re.search(r"\b(?:DSTO|DESCUENTO)\b", etiqueta, re.I) and importe:
                    hallado["descuento"] = importe
                elif re.search(r"VALOR DE LA OFERTA|PRECIO A TODO COSTO", etiqueta, re.I) and importe:
                    hallado["total"] = importe
    if "subtotal" not in hallado:
        valor = _buscar(texto, rf"COSTO DIRECTO\s+{_MONEDA_PDF}\s*({_CIFRA_PDF})")
        if valor:
            hallado["subtotal"] = _numero(valor)
    if "gastos" not in hallado:
        tasa = _buscar(texto, r"GASTOS GENERALES\s*\(\s*([\d.]+)\s*%\s*\)")
        valor = _buscar(texto, rf"GASTOS GENERALES\s*\(\s*[\d.]+\s*%\s*\)\s*{_MONEDA_PDF}\s*({_CIFRA_PDF})")
        if tasa:
            cabecera["gastos"] = tasa
        if valor:
            hallado["gastos"] = _numero(valor)
    if "utilidad" not in hallado:
        tasa = _buscar(texto, r"UTILIDAD\s*\(\s*([\d.]+)\s*%\s*\)")
        valor = _buscar(texto, rf"UTILIDAD\s*\(\s*[\d.]+\s*%\s*\)\s*{_MONEDA_PDF}\s*({_CIFRA_PDF})")
        if tasa:
            cabecera["utilidad"] = tasa
        if valor:
            hallado["utilidad"] = _numero(valor)
    if "total" not in hallado:
        valor = _buscar(texto, rf"Valor de la Oferta\s+{_MONEDA_PDF}\s*({_CIFRA_PDF})")
        if valor:
            hallado["total"] = _numero(valor)
    hallado.setdefault("descuento", "0.00")
    cabecera.setdefault("descuento", "0")
    if _dolares(texto) or any(_dolares(" ".join(_celdas_visibles(fila)))
                              for pagina in paginas for tabla in (pagina.extract_tables() or []) for fila in tabla):
        cabecera["moneda"] = "DOLARES_AMERICANOS"
        cabecera["moneda_origen"] = "USD"
    elif not cabecera.get("moneda"):
        cabecera["moneda"] = "SOLES"
    faltan = [clave for clave in ("subtotal", "gastos", "utilidad", "total") if clave not in hallado]
    if faltan:
        raise ValueError("Falta el cuadro de importes de la cotización.")
    return hallado


def _leer_comercial_tablas(paginas, cabecera):
    partidas = list(_partidas(paginas))
    if not partidas:
        return None
    totales = _resumen_comercial(paginas, cabecera)
    _verificar(partidas, totales, Decimal("0.01"))
    return {"cabecera": cabecera, "partidas": partidas, "totales": totales, "avisos": []}


def _leer_gloria(paginas, portada):
    patron = r"N[°º.]?\s*COTIZACI[OÓ]N\s*:\s*(CS-\d+-\d+)\b"
    codigo = _buscar(portada, patron)
    textos = [portada] + [p.extract_text() or "" for p in paginas[1:]]
    if not codigo or any(c != codigo for t in textos for c in re.findall(patron, t, re.I)):
        raise ValueError("El código del PDF de Gloria no coincide entre páginas.")
    cierre = "\n".join(textos)
    if re.search(r"\bUSD\b|US\$|\bD[ÓO]LARES\b", cierre, re.I):
        raise ValueError("Verifica la moneda del PDF de Gloria.")
    cierre = re.sub(r"S/\.?[ \t]*(?=\d)", "", cierre)
    partidas = list(_partidas(paginas))
    if not partidas:
        raise ValueError("No se encontraron partidas en el PDF de Gloria.")
    cab = dict(codigo=codigo, fecha=_fecha(portada), moneda="SOLES", tipo_documento="FACTURA",
               cliente=_buscar(portada, r"^(LECHE GLORIA[^\n]*)"), descripcion=partidas[0]["agrupador"])
    for clave, patron in (
        ("solicitante", r"^JEFE/SUPERVISOR SOLICITANTE *: *(.*)$"),
        ("pedido", r"^N[°º.]? DE SOLICITUD DE PEDIDO *: *(.*)$"),
        ("oferta", r"^N[°º.]? DE PETICI[OÓ]N DE OFERTA *: *(.*)$"),
        ("pago", r"^FORMA DE PAGO *: *(.*)$"),
        ("validez", r"^VALIDEZ DE LA OFERTA *:.*?Calendarios *: *(\d+)"),
        ("entrega", r"^TIEMPO ENTREGA *:.*?Calendarios *: *(\d+)"),
    ):
        valor = _buscar(cierre, patron)
        if valor not in ("", "-", "0"):
            cab[clave] = valor
    # El RUC del membrete es el del proveedor. La cuenta del cliente se busca por su nombre.
    totales = _resumen(cierre, cab)
    _verificar(partidas, totales, Decimal("0.01"))
    impuesto = re.search(r"^I\.?G\.?V\.? *\( *([\d.]+) *% *\) +([\d,.]+)$", cierre, re.I | re.M)
    final = _buscar(cierre, r"Valor Total de la Oferta +([\d,.]+)$")
    if impuesto or final:
        if not impuesto or not final:
            raise ValueError("El resumen de IGV del PDF está incompleto.")
        cab["igv"] = impuesto[1]
        totales.update(igv=_numero(impuesto[2]), total_con_igv=_numero(final))
        if Decimal(totales["total"]) + Decimal(totales["igv"]) != Decimal(totales["total_con_igv"]):
            raise ValueError("El IGV y el total del PDF no coinciden.")
    return dict(cabecera=cab, partidas=partidas, totales=totales, avisos=[])


def leer_pdf(ruta):
    """Lee cotizaciones del ERP, de Gloria y propuestas comerciales."""
    ruta = Path(ruta)
    with pdfplumber.open(ruta) as pdf:
        if not pdf.pages:
            raise ValueError("PDF sin páginas.")
        portada = pdf.pages[0].extract_text() or ""
        if re.search(r"AIM[- ]COM[- ]FOR[- ]003\b|ESTRUCTURA\s+DE\s+COSTOS\s+DETALLAD[OA]\b", portada, re.I):
            from .pdf_costos import leer_estructura
            return leer_estructura(pdf, portada)
        if re.search(r"^LECHE GLORIA\b", portada, re.I | re.M) and re.search(
                r"N[°º.]?\s*COTIZACI[OÓ]N\s*:\s*CS-", portada, re.I):
            return _leer_gloria(pdf.pages, portada)
        if re.search(r"N[uú]mero *: *CS-\d+-\d+\b", portada, re.I):
            return _leer_reporte(pdf.pages, portada)
        cabecera = _cabecera_comercial(portada, pdf.pages[-1].extract_text())
        if not cabecera["cliente"] or not cabecera["descripcion"]:
            raise ValueError("Formato de PDF no reconocido. Revise la portada de la cotización.")
        comercial = _leer_comercial_tablas(pdf.pages, cabecera)
        if comercial:
            return comercial

    from .imagenes import leer_tablas

    salida = leer_tablas(ruta)
    cabecera.update({k: v for k, v in salida["cabecera"].items() if v not in ("", None)})
    salida["cabecera"] = cabecera
    return salida
