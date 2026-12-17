"""Importa una tabla de partidas sin abrir Excel ni ejecutar fórmulas o macros."""

import re
import unicodedata
from contextlib import closing
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile

from openpyxl import load_workbook
from .agrupadores import Agrupadores, ruta, subordinado


def _clave(texto):
    normal = unicodedata.normalize("NFKD", texto.casefold())
    return re.sub("[^a-z0-9]", "", normal)


def _aliases(campos):
    return {_clave(alias): nombre for nombre, nombres in campos.items()
            for alias in (nombre, *nombres)}


_COLUMNAS = _aliases({
    "item": ["nro", "n", "nº", "num", "número", "n° partida", "n° item", "nro item", "nro partida", "orden"],
    "agrupador": ["grupo", "rubro", "sección", "capítulo", "categoría"],
    "codigo": ["cod", "código servicio", "cod servicio", "código de servicio", "código del servicio"],
    "descripcion": ["descripción de partida", "descripción de la partida", "detalle",
                    "descripción del servicio", "concepto", "descripción servicio", "actividad"],
    "cantidad": ["cant", "cantid", "metrado", "metr", "qty"],
    "um": ["unidad", "unidad medida", "unidad de medida", "unid", "und", "ud"],
    "precio": ["precio unitario", "precio unit", "pre unit", "p unitario", "pu",
               "p unit", "precio und", "costo unitario", "valor unitario"],
    "subtotal": ["parcial", "total", "importe", "precio total", "monto", "costo parcial"],
    "pa": ["precio adicional"],
})
_MINIMAS = {"descripcion", "cantidad", "um", "precio"}
_CABECERA = _aliases({
    "codigo": ["código de cotización", "caim"], "cotizacion": ["nro cotización", "cotización n°"],
    "fecha": ["fecha de cotización", "fecha de emisión"],
    "ruc": ["ruc cliente", "ruc del cliente"], "cliente": ["razón social"],
    "descripcion": ["proyecto", "descripción del servicio", "asunto"],
    "solicitante": ["atención"], "observacion": ["observaciones"],
    "moneda": ["tipo de moneda", "tipo moneda"], "valor_cambio": ["tipo de cambio", "tc", "tipo cambio"],
    "gastos": ["gastos generales", "gasto general", "gg", "costo indirecto"],
    "utilidad": ["utilidades"], "descuento": ["dcto"], "igv": [],
    "area": [], "sede": [], "pago": ["condición de pago", "condición pago", "forma de pago"],
    "tipo_documento": ["tipo de documento"], "validez": ["validez de oferta", "validez de la oferta"],
    "entrega": ["tiempo de entrega", "tiempo entrega", "plazo de entrega", "tiempo de ejecución"],
    "garantia_meses": ["tiempo garantía", "tiempo de garantía", "garantía en meses"],
    "tamano": ["tamaño empresa", "tamaño de empresa"],
    "porcentaje_pago": ["porcentaje condición pago", "porcentaje condición de pago", "recargo por pago"],
})
_RESUMEN = _aliases({
    "subtotal": ["costo directo", "costos directos", "costo total directo"],
    "gastos": ["gastos generales", "gasto general", "gg", "costo indirecto"],
    "utilidad": ["utilidades"], "descuento": ["dcto", "dsto"],
    "total": ["total general", "total sin igv", "oferta", "monto ofertado", "total oferta", "valor de la oferta",
              "total ofertado", "total afecto", "valor venta", "valor de venta"],
    "igv": [], "total_con_igv": ["total incluye igv", "total incluido igv"],
})
_RECARGOS = {"tamano", "porcentaje_pago"}
_TASAS = {"gastos", "utilidad", "descuento", "igv"} | _RECARGOS
_DIVISA = re.compile(r"(?:S/\.?|US\$|\$|PEN|USD)", re.I)
_DOLARES = re.compile(r"USD|US\$|(?<!\[)\$|\bD[ÓO]LAR(?:ES)?\b", re.I)
_PORCENTAJE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
_MONEDAS = {"S/": "SOLES", "S/.": "SOLES", "PEN": "SOLES", "SOLES": "SOLES",
            "USD": "DOLARES_AMERICANOS", "$": "DOLARES_AMERICANOS",
            "US$": "DOLARES_AMERICANOS", "DÓLARES": "DOLARES_AMERICANOS",
            "DOLARES": "DOLARES_AMERICANOS", "DOLARES_AMERICANOS": "DOLARES_AMERICANOS"}


def _texto(celda):
    if celda is None or celda.value is None:
        return ""
    valor = celda.value
    if isinstance(valor, date):
        return valor.strftime("%d/%m/%Y")
    if type(valor) in (int, float):
        # Los formatos 000 y 00.00 se usan para códigos e identificadores de partida.
        mascara = celda.number_format
        if re.fullmatch(r"0{2,}(?:\.0+)?", mascara):
            decimales = len(mascara.partition(".")[2])
            mostrado = f"{valor:0{len(mascara)}.{decimales}f}"
            if Decimal(mostrado) == Decimal(str(valor)):
                return mostrado
        return format(Decimal(str(valor)), "f")
    return str(valor).strip().replace("\r\n", "\n").replace("\r", "\n")


def _exigir_soles(texto):
    if _DOLARES.search(texto):
        raise ValueError("se detectaron importes en dólares. El ERP calcula los costos en soles. "
                         "Expresa los precios, parciales y totales en soles antes de importar")


def _numero(celda, campo):
    """Interpreta separadores explícitos sin adivinar si 1,250 equivale a 1250."""
    valor = celda if isinstance(celda, str) else celda.value
    if campo in {"precio", "subtotal", "importe", "pa"}:
        _exigir_soles(str(valor) + " " + getattr(celda, "number_format", ""))
    if type(valor) in (int, float):
        numero = Decimal(str(valor))
        if "%" in celda.number_format:
            if campo not in _TASAS:
                raise ValueError(f"{campo} tiene formato de porcentaje")
            numero *= 100
    else:
        dato = valor.strip() if isinstance(valor, str) else _texto(celda)
        if campo in _TASAS:
            dato = dato.removesuffix("%").strip()
        if campo in {"precio", "subtotal", "importe"}:
            prefijo = _DIVISA.match(dato)
            if prefijo:
                dato = dato[prefijo.end():].strip()
        if re.fullmatch(r"[+-]?\d{1,3}(?:\s\d{3})+(?:[.,]\d+)?", dato):
            dato = re.sub(r"\s", "", dato)
        if re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+\.\d+", dato):
            dato = dato.replace(",", "")
        elif re.fullmatch(r"[+-]?\d{1,3}(?:\.\d{3})+,\d+", dato):
            dato = dato.replace(".", "")
        elif re.fullmatch(r"[+-]?\d{1,3}([.,])\d{3}(?:\1\d{3})+", dato):
            dato = re.sub(r"[.,]", "", dato)
        elif campo != "valor_cambio" and re.fullmatch(r"[+-]?[1-9]\d{0,2}[.,]\d{3}", dato):
            raise ValueError(f"{campo} ambiguo ({dato}). Usa una celda numérica en Excel")
        if not re.fullmatch(r"[+-]?(?:\d+|[0-9]*[.,]\d+)", dato):
            raise ValueError(f"valor inválido en {campo} ({dato!r})")
        numero = Decimal(dato.replace(",", "."))
    if not numero.is_finite() or abs(numero) >= 10**14:
        raise ValueError(f"valor fuera de rango en {campo}")
    if campo in _RECARGOS | {"pa"} and numero:
        raise ValueError("el precio adicional (PA) por tamaño o condición de pago aún no se admite")
    return format(numero, "f")


def _columnas(fila):
    indices = {}
    repetidas = set()
    for i, celda in fila.items():
        texto = _texto(celda)
        clave = _clave(_DIVISA.sub("", _DOLARES.sub("", texto)))
        nombre = "item" if texto == "#" else _COLUMNAS.get(clave)
        if nombre:
            if nombre in indices:
                repetidas.add(nombre)
            indices[nombre] = i
    for i, celda in fila.items():
        if _clave(_texto(celda)) == "partida":
            indices.setdefault("item" if "descripcion" in indices else "descripcion", i)
    if not _MINIMAS.issubset(indices):
        return None
    if repetidas:
        raise ValueError("columnas repetidas de " + ", ".join(sorted(repetidas)))
    for campo in ("precio", "subtotal"):
        if campo in indices:
            _exigir_soles(_texto(fila[indices[campo]]))
    return indices


def _filas(hoja):
    # Algunos exportadores declaran A1 como única celda incluso con datos posteriores.
    hoja.reset_dimensions()
    for n, celdas in enumerate(hoja.iter_rows(), 1):
        fila = {i: c for i, c in enumerate(celdas) if c.value is not None and _texto(c)}
        if fila:
            yield n, fila


def _elegir(libro, nombre):
    if nombre and nombre not in libro.sheetnames:
        raise ValueError(f"No existe la hoja {nombre!r}. Disponibles: {', '.join(libro.sheetnames)}")
    hojas = [libro[nombre]] if nombre else [h for h in libro.worksheets if h.sheet_state == "visible"]
    candidatas = []
    for hoja in hojas:
        for n, fila in _filas(hoja):
            try:
                columnas = _columnas(fila)
            except ValueError as error:
                raise ValueError(f"{hoja.title}, fila {n}: {error}") from error
            if columnas:
                candidatas.append((hoja, n, columnas))
                break
    if not candidatas:
        raise ValueError("No se encontró una tabla con Descripción, Cantidad, UM y Precio unitario")
    if len(candidatas) > 1:
        raise ValueError("Elige una hoja de partidas entre " + ", ".join(h.title for h, _, _ in candidatas))
    return candidatas[0]


def _asignar(destino, nombre, dato):
    if nombre in destino and destino[nombre] != dato:
        if nombre not in _TASAS or Decimal(destino[nombre]) != Decimal(dato):
            raise ValueError(f"hay dos valores distintos para {nombre}")
    destino[nombre] = dato


def _cabecera(fila, cabecera):
    celdas = iter(fila.values())
    for celda in celdas:
        etiqueta, _, dato = _texto(celda).partition(":")
        campo = _CABECERA.get(_clave(etiqueta))
        if not campo:
            continue
        dato = dato.strip()
        fuente = dato or next(celdas, None)
        if fuente is None:
            continue
        valor = dato or _texto(fuente)
        if not dato and _clave(valor.split(":")[0]) in _CABECERA:
            raise ValueError(f"falta el valor de {campo}")
        if campo == "valor_cambio" and valor.upper() in _MONEDAS:
            campo = "moneda"
        if campo in _TASAS | {"valor_cambio"}:
            valor = _numero(fuente, campo)
        if campo in {"validez", "entrega"}:
            valor = re.sub(r"\s+d[ií]as?$", "", valor, flags=re.I)
        if campo == "garantia_meses":
            valor = re.sub(r"\s+mes(?:es)?$", "", valor, flags=re.I)
        if campo == "moneda":
            if valor.upper() not in _MONEDAS:
                raise ValueError(f"moneda desconocida ({valor})")
            valor = _MONEDAS[valor.upper()]
        _asignar(cabecera, campo, valor)


def _resumen(fila, cabecera, totales):
    """Distingue los porcentajes de los importes en el pie de la tabla."""
    celdas = list(fila.values())
    etiqueta = _texto(celdas[0])
    etiqueta_limpia = _DIVISA.sub("", _DOLARES.sub("", etiqueta))
    campo = _RESUMEN.get(_clave(_PORCENTAJE.sub("", etiqueta_limpia)))
    if not campo:
        return False
    _exigir_soles(etiqueta)
    porcentaje = _PORCENTAJE.search(etiqueta)
    if porcentaje and campo in _TASAS:
        _asignar(cabecera, campo, _numero(porcentaje[1], campo))
    importes = []
    for celda in celdas[1:]:
        texto = _texto(celda)
        if _DIVISA.fullmatch(texto):
            _exigir_soles(texto)
            continue
        if "%" in celda.number_format or texto.endswith("%"):
            if campo in _TASAS:
                _asignar(cabecera, campo, _numero(celda, campo))
        else:
            importes.append(_numero(celda, "importe"))
    if len(importes) == 1:
        if campo == "descuento" and "total" in totales:
            # El informe puede mostrar un total bruto, el descuento y la oferta neta.
            totales["bruto"] = totales.pop("total")
        _asignar(totales, campo, importes[0])
    elif importes or campo not in _TASAS or campo not in cabecera:
        raise ValueError(f"falta un importe único para {campo}")
    return True


def _partida(fila, columnas, grupo, numero):
    celdas = {clave: fila.get(i) for clave, i in columnas.items()}
    partida = {clave: _texto(celdas.get(clave)) for clave in
               ("item", "agrupador", "codigo", "descripcion", "um")}
    faltan = [k for k in sorted(_MINIMAS) if celdas[k] is None]
    if faltan:
        raise ValueError("faltan datos de " + ", ".join(faltan))
    if celdas.get("pa") is not None:
        _numero(celdas["pa"], "pa")
    partida["item"] = partida["item"] or str(numero)
    partida["agrupador"] = partida["agrupador"] or grupo
    partida["um"] = unicodedata.normalize("NFKC", partida["um"]).upper()
    for campo in ("cantidad", "precio"):
        partida[campo] = _numero(celdas[campo], campo)
    cantidad, precio = Decimal(partida["cantidad"]), Decimal(partida["precio"])
    if cantidad <= 0 or precio < 0:
        raise ValueError("revisa la cantidad y el precio unitario")
    calculado = (cantidad * precio).quantize(Decimal("0.01"), ROUND_HALF_UP)
    if celdas.get("subtotal") is not None:
        partida["subtotal"] = _numero(celdas["subtotal"], "subtotal")
        if Decimal(partida["subtotal"]).quantize(Decimal("0.01"), ROUND_HALF_UP) != calculado:
            raise ValueError(f"el subtotal no coincide con cantidad × precio ({calculado})")
    else:
        partida["subtotal"] = str(calculado)
    return partida


def _leer(hoja, formulas, inicio, columnas):
    cabecera, partidas, totales, avisos = {}, [], {}, []
    grupos, pendiente, cache = Agrupadores(), None, False
    anterior_con_precio = None
    formulas.reset_dimensions()
    hoja.reset_dimensions()
    for n, (valores, origen) in enumerate(zip(hoja.iter_rows(), formulas.iter_rows(), strict=True), 1):
        try:
            fila = {}
            for i, (valor, fuente) in enumerate(zip(valores, origen, strict=True)):
                if fuente.data_type == "f":
                    if valor.value is None:
                        raise ValueError(f"{fuente.coordinate} contiene una fórmula sin resultado. "
                                         "Recalcula y guarda el libro en Excel")
                    cache = True
                if valor.data_type == "e":
                    raise ValueError(f"{valor.coordinate} contiene el error {valor.value}")
                if _texto(valor):
                    fila[i] = valor
            if not fila:
                continue
            if n < inicio:
                _cabecera(fila, cabecera)
                continue
            if n == inicio:
                continue
            if _columnas(fila):
                raise ValueError("hay otra tabla de partidas en la misma hoja")
            if _resumen(fila, cabecera, totales):
                continue
            if "total" in totales:
                if any(i in fila for i in (columnas["precio"], columnas["cantidad"])):
                    raise ValueError("hay datos adicionales después del total")
                avisos.append(f"Fila {n} posterior al total sin importar. Comprueba las notas del pie.")
                continue
            presentes = {k for k, i in columnas.items() if i in fila}
            if presentes & {"agrupador", "descripcion"} and presentes <= {"item", "agrupador", "descripcion"}:
                etiqueta = _texto(fila[columnas["item"]]) if "item" in presentes else ""
                if {"agrupador", "descripcion"} <= presentes:
                    raise ValueError("hay un título de grupo ambiguo o una partida incompleta")
                if pendiente and not subordinado(ruta(etiqueta),grupos.niveles[-1][0]):
                    if not etiqueta or not grupos.niveles[-1][0]:
                        raise ValueError("hay un título de grupo ambiguo o una partida incompleta")
                    avisos.append(f"Fila {pendiente} sin partidas. Se conserva el orden de los títulos.")
                campo = "agrupador" if "agrupador" in presentes else "descripcion"
                grupos.titulo(etiqueta,_texto(fila[columnas[campo]]))
                pendiente = n
                anterior_con_precio = None
                continue
            if "subtotal" in totales:
                avisos.append(f"Se omitió un subtotal intermedio antes de la fila {n}.")
                del totales["subtotal"]
            partida = _partida(fila, columnas, "", len(partidas) + 1)
            partida["origen"] = f"{hoja.title}, fila {n}"
            explicito = partida["agrupador"]
            if pendiente and explicito and explicito != grupos.nombre:
                raise ValueError(f"el grupo de la fila {pendiente} no coincide con esta partida")
            if anterior_con_precio and not explicito:
                previo = anterior_con_precio
                previo["agrupador"] = grupos.partida(previo["item"],previo["descripcion"],partida["item"])
            partida["agrupador"] = grupos.partida(partida["item"],partida["descripcion"],explicito=explicito)
            anterior_con_precio = None if explicito else partida
            pendiente = None
            partidas.append(partida)
        except InvalidOperation as error:
            raise ValueError(f"{hoja.title}, fila {n}: cantidad o importe fuera de rango") from error
        except ValueError as error:
            raise ValueError(f"{hoja.title}, fila {n}: {error}") from error
    if pendiente:
        raise ValueError(f"{hoja.title}, fila {pendiente}: título sin partidas o partida incompleta")
    if not partidas:
        raise ValueError(f"{hoja.title}: no se encontraron partidas")
    if cache:
        avisos.append("Se usaron resultados de fórmulas guardados en Excel. Comprueba que estén actualizados.")
    return {"cabecera": cabecera, "partidas": partidas, "totales": totales, "avisos": avisos}


def leer_excel(ruta, hoja=None):
    """Lee .xlsx o .xlsm. Si varias hojas tienen partidas, indica su nombre exacto."""
    archivo = Path(ruta)
    if archivo.suffix.lower() not in {".xlsx", ".xlsm"}:
        raise ValueError("Guarda el archivo como .xlsx o .xlsm desde Excel")
    # Ambas vistas leen la misma versión del archivo, aun si Excel lo guarda de nuevo.
    datos = archivo.read_bytes()
    opciones = {"read_only": True, "keep_links": False}
    try:
        with closing(load_workbook(BytesIO(datos), data_only=True, **opciones)) as libro:
            tabla, inicio, columnas = _elegir(libro, hoja)
            with closing(load_workbook(BytesIO(datos), data_only=False, **opciones)) as formulas:
                return _leer(tabla, formulas[tabla.title], inicio, columnas)
    except (BadZipFile, KeyError, OSError) as error:
        raise ValueError("El libro no es válido. Comprueba el formato y el cifrado de Excel.") from error
