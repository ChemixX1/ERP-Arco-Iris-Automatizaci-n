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
from .libros import FORMATOS, BINARIOS, abrir_binario


def _clave(texto):
    normal = unicodedata.normalize("NFKD", texto.casefold())
    return re.sub("[^a-z0-9]", "", normal)


def _aliases(campos):
    return {_clave(alias): nombre for nombre, nombres in campos.items()
            for alias in (nombre, *nombres)}


_COLUMNAS = _aliases({
    "item": ["nro", "n", "nº", "num", "número", "n° partida", "n° de partida", "n° item", "nro item", "nro partida", "orden"],
    "agrupador": ["grupo", "rubro", "sección", "capítulo", "categoría"],
    "codigo": ["cod", "código servicio", "cod servicio", "código de servicio", "código del servicio", "código ERP"],
    "servicio": ["servicio ERP", "tipo de servicio"],
    "descripcion": ["descripción de partida", "descripción de la partida", "descrición de la partida", "detalle",
                    "descripción del servicio", "concepto", "descripción servicio", "actividad"],
    "cantidad": ["cant", "cantid", "metrado", "metr", "qty", "metrado/cant", "metrado/cantidad", "cant/metrado"],
    "um": ["unidad", "unidad medida", "unidad de medida", "unid", "und", "ud",
           "unid med", "und med", "unid medida", "und medida", "unid de medida",
           "und de medida", "uni med", "unid de med", "unidad med"],
    "precio": ["precio unitario", "precio unit", "pre unit", "p unitario", "pu",
               "p unit", "precio und", "costo unitario", "valor unitario"],
    "subtotal": ["parcial", "total", "importe", "precio total", "monto", "costo parcial", "precio parcial"],
    "pa": ["precio adicional"],
})
_MINIMAS = {"descripcion", "cantidad", "um", "precio"}
_CABECERA = _aliases({
    "codigo": ["código de cotización", "caim"], "cotizacion": ["nro cotización", "cotización n°"],
    "fecha": ["fecha de cotización", "fecha de emisión"],
    "ruc": ["ruc cliente", "ruc del cliente"], "cliente": ["razón social"],
    "descripcion": ["proyecto", "descripción del servicio", "asunto", "obra", "obra / proyecto"],
    "servicio": ["servicio ERP", "tipo de servicio", "rubro", "especialidad", "rubro / especialidad"],
    "codigo_servicio": ["código de servicio", "código del servicio", "cod servicio", "código ERP"],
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
              "total ofertado", "total afecto", "valor venta", "valor de venta", "presupuesto total sin igv",
              "total valor venta"],
    "igv": ["imp. general a venta"], "total_con_igv": ["total incluye igv", "total incluido igv",
                                                       "total del presupuesto incluido igv"],
})
_RECARGOS = {"tamano", "porcentaje_pago"}
_TASAS = {"gastos", "utilidad", "descuento", "igv"} | _RECARGOS
_DIVISA = re.compile(r"(?:S/\.?|US\$|\$|PEN|USD|\bSOLES\b)", re.I)
_DOLARES = re.compile(r"USD|US\$|(?<!\[)\$|\bD[ÓO]LAR(?:ES)?\b", re.I)
_PORCENTAJE = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
_MONEDAS = {"S/": "SOLES", "S/.": "SOLES", "PEN": "SOLES", "SOLES": "SOLES",
            "USD": "DOLARES_AMERICANOS", "$": "DOLARES_AMERICANOS",
            "US$": "DOLARES_AMERICANOS", "DÓLARES": "DOLARES_AMERICANOS",
            "DOLARES": "DOLARES_AMERICANOS", "DOLARES_AMERICANOS": "DOLARES_AMERICANOS",
            "DÓLARES AMERICANOS": "DOLARES_AMERICANOS", "DOLARES AMERICANOS": "DOLARES_AMERICANOS"}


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


def _comprobar_divisa(texto, usd):
    if usd and re.search(r"S/|\bPEN\b|\bSOLES\b", texto, re.I):
        raise ValueError("hay importes en soles en una tabla en dólares. Revisa la moneda del archivo")
    if not usd and _DOLARES.search(texto):
        raise ValueError("se detectaron importes en dólares. Para convertirlos a soles, "
                         "selecciona Dólares en Completar e indica el tipo de cambio")


def _exigir_soles(texto):
    # Las reparaciones de fórmulas solo admiten importes en soles.
    _comprobar_divisa(texto, False)


def _numero(celda, campo, usd=False):
    """Interpreta separadores explícitos sin adivinar si 1,250 equivale a 1250."""
    valor = celda if isinstance(celda, str) else celda.value
    if campo in {"precio", "subtotal", "importe", "pa"}:
        formato = str(valor) + " " + getattr(celda, "number_format", "")
        _comprobar_divisa(formato, usd)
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
    porcentaje_excel = campo in _TASAS and type(valor) in (int, float)
    if (campo in {"precio", "cantidad", "subtotal", "importe"} or porcentaje_excel) and numero.as_tuple().exponent < -10:
        numero = numero.quantize(Decimal("0.0000000001"), ROUND_HALF_UP)
    return format(numero, "f")


def _columnas(fila, usd=False, *, oferta=False):
    indices = {}
    repetidas = set()
    for i, celda in fila.items():
        texto = _texto(celda)
        clave = _clave(_DIVISA.sub("", _DOLARES.sub("", texto)))
        nombre = "item" if texto == "#" else _COLUMNAS.get(clave)
        if oferta and clave == "subtotal" and "subtotal" in indices:
            anterior = _texto(fila[indices["subtotal"]])
            if _clave(_DIVISA.sub("", anterior)) == "parcial":
                nombre = "total_capitulo"
        if nombre:
            if nombre in indices:
                repetidas.add(nombre)
            indices[nombre] = i
    for i, celda in fila.items():
        if _clave(_texto(celda)) == "partida":
            indices.setdefault("item" if "descripcion" in indices else "descripcion", i)
    if "servicio" in indices:
        if "descripcion" not in indices:
            indices["descripcion"] = indices.pop("servicio")
        elif "codigo" not in indices or _clave(_texto(fila[indices["codigo"]])) in {"cod", "codigo"}:
            # Cuando el libro distingue Código (ítem) de Servicio, manda Servicio.
            indices["codigo"] = indices.pop("servicio")
    if not _MINIMAS.issubset(indices):
        return None
    if repetidas:
        raise ValueError("columnas repetidas de " + ", ".join(sorted(repetidas)))
    for campo in ("precio", "subtotal", "total_capitulo"):
        if campo in indices:
            _comprobar_divisa(_texto(fila[indices[campo]]), usd)
    return indices


def _filas(hoja):
    # Algunos exportadores declaran A1 como única celda incluso con datos posteriores.
    hoja.reset_dimensions()
    for n, celdas in enumerate(hoja.iter_rows(), 1):
        fila = {i: c for i, c in enumerate(celdas) if c.value is not None and _texto(c)}
        if fila:
            yield n, fila


class HojaPendiente(ValueError):
    def __init__(self, mensaje, hojas):
        self.hojas = hojas
        super().__init__(mensaje + ", ".join(hojas))


def primera_visible(libro):
    for hoja in libro.worksheets:
        if hoja.sheet_state == "visible":
            return hoja.title
    raise ValueError("El Excel no tiene una hoja visible para importar.")


def _elegir(libro, nombre, usd=False):
    if nombre and nombre not in libro.sheetnames:
        raise HojaPendiente(f"No existe la hoja {nombre!r}. Disponibles: ", libro.sheetnames)
    hojas = [libro[nombre]] if nombre else [h for h in libro.worksheets if h.sheet_state == "visible"]
    if not nombre:
        # Las tablas de insumos y metrados del APU pueden estar una al lado de otra.
        # Buscar primero el presupuesto. Una selección manual siempre tiene prioridad.
        auxiliares = [h for h in hojas if _clave(h.title) in {
            "apu", "apus", "analisisdepreciosunitarios", "gg", "gastosgenerales", "cronograma"
        }]
        hojas = [h for h in hojas if h not in auxiliares] + auxiliares
    candidatas = []
    for hoja in hojas:
        if not nombre and hoja in auxiliares and any(h not in auxiliares for h, _, _ in candidatas):
            break
        oferta = False
        for n, fila in _filas(hoja):
            try:
                if len(fila) == 1 and _clave(_texto(next(iter(fila.values())))) == "planilladepresentaciondeoferta":
                    oferta = True
                columnas = _columnas(fila, usd, oferta=oferta)
            except ValueError as error:
                raise ValueError(f"{hoja.title}, fila {n}: {error}") from error
            if columnas:
                candidatas.append((hoja, n, columnas))
                break
    if not candidatas:
        raise ValueError("No se encontró una tabla con Descripción, Cantidad, UM y Precio unitario")
    if len(candidatas) > 1:
        raise HojaPendiente("Elige una hoja de partidas entre ", [h.title for h, _, _ in candidatas])
    return candidatas[0]


def _asignar(destino, nombre, dato):
    if nombre in destino and destino[nombre] != dato:
        if nombre not in _TASAS or Decimal(destino[nombre]) != Decimal(dato):
            raise ValueError(f"hay dos valores distintos para {nombre}")
    destino[nombre] = dato


class FechaDocumental(ValueError):
    """Solo se comunica el contexto de etiquetas, nunca los valores del libro."""
    def __init__(self, etiquetas):
        self.etiquetas = etiquetas
        super().__init__("Comprueba qué fecha corresponde a la cotización y cuál al formato.")


def _control_documental(hoja, inicio, criterio_fecha=None):
    """Identificar el membrete por columna sin excluir los datos comerciales de la misma fila."""
    campos = ({"codigo", "documento"}, {"version", "revision"}, {"fecha"}, {"pagina"})
    etiquetas = set().union(*campos, {"cliente", "obra"})
    columnas, valores = {}, {}
    for n, fila in _filas(hoja):
        if n >= inicio:
            break
        celdas = list(fila.items())
        for j, (i, celda) in enumerate(celdas):
            nombre, _, dato = _texto(celda).partition(":")
            etiqueta = _clave(nombre)
            if _CABECERA.get(etiqueta) == "fecha":
                valor = dato.strip() or (_texto(celdas[j + 1][1]) if j + 1 < len(celdas) else "")
                if valor and _clave(valor.partition(":")[0]) not in _CABECERA:
                    valores[n, i] = valor
                columnas[n, i] = etiqueta
            elif etiqueta in etiquetas:
                columnas[n, i] = etiqueta
    excluir = {(n + j, i) for n, i in columnas
               if all(columnas.get((n + k, i)) in opciones for k, opciones in enumerate(campos))
               for j in range(len(campos))}
    fechas = valores.keys() - excluir
    if len({valores[pos] for pos in fechas}) < 2:
        return excluir
    if criterio_fecha == "erp":
        # Completar conserva la cabecera de la ficha. No hay que elegir entre fechas del libro.
        return excluir | fechas
    if len(fechas) != 2 or criterio_fecha not in ("consultar", "confirmada"):
        return excluir

    # Membrete incompleto: una sola fecha genérica entre revisión y página,
    # y una fecha comercial en otra columna. Ninguna fecha de emisión es descartable.
    for n, i in fechas:
        bloque = [columnas.get((n + k, i)) for k in (-1, 0, 1)]
        if bloque[0] not in campos[1] or bloque[1:] != ["fecha", "pagina"]:
            continue
        (fila, col), = fechas - {(n, i)}
        comercial = columnas[fila, col] in ("fechadecotizacion", "fechadeemision") or (
            columnas.get((fila - 1, col)) == "cliente" and columnas.get((fila + 1, col)) == "obra")
        if col != i and comercial:
            if criterio_fecha == "confirmada":
                return excluir | {(n, i)}
            raise FechaDocumental(bloque)
    return excluir


def _cabecera(fila, cabecera):
    celdas = iter(fila.values())
    for celda in celdas:
        etiqueta, _, dato = _texto(celda).partition(":")
        campo = _CABECERA.get(_clave(etiqueta))
        if not campo:
            continue
        dato = dato.strip()
        fuente = dato or next(celdas, None)
        if campo == "valor_cambio" and _clave(dato or _texto(fuente)) in {
                "solespordolar", "solespordolaramericano", "penxusd", "sulpordolar"}:
            # Algunas plantillas incluyen la unidad después de los dos puntos
            # y el valor numérico en la siguiente celda.
            fuente = next(celdas, None)
            dato = ""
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


def _resumen(fila, cabecera, totales, estructura=False):
    """Distingue los porcentajes de los importes en el pie de la tabla."""
    celdas = list(fila.values())
    etiqueta = _texto(celdas[0])
    etiqueta_limpia = _DIVISA.sub("", _DOLARES.sub("", etiqueta))
    campo = _RESUMEN.get(_clave(_PORCENTAJE.sub("", etiqueta_limpia)))
    if (_clave(etiqueta_limpia) == "subtotal" and "subtotal" in totales
            and (estructura or {"gastos", "utilidad", "descuento"}.intersection(totales))):
        campo = "total"
    if estructura and _clave(etiqueta_limpia) == "costototal":
        campo = "total_con_igv"
    if not campo:
        return False
    usd = cabecera.get("moneda_origen") == "USD"
    _comprobar_divisa(etiqueta, usd)
    porcentaje = _PORCENTAJE.search(etiqueta)
    if porcentaje and campo in _TASAS:
        _asignar(cabecera, campo, _numero(porcentaje[1], campo))
    importes = []
    for celda in celdas[1:]:
        texto = _texto(celda)
        if _DIVISA.fullmatch(texto):
            _comprobar_divisa(texto, usd)
            continue
        if "%" in celda.number_format or texto.endswith("%"):
            if campo in _TASAS:
                _asignar(cabecera, campo, _numero(celda, campo))
        else:
            importes.append(_numero(celda, "importe", usd))
    if len(importes) == 1:
        if campo == "descuento" and "total" in totales:
            # El informe puede mostrar un total bruto, el descuento y la oferta neta.
            totales["bruto"] = totales.pop("total")
        _asignar(totales, campo, importes[0])
    elif importes or campo not in _TASAS or campo not in cabecera:
        raise ValueError(f"falta un importe único para {campo}")
    return True


def _partida(fila, columnas, grupo, numero, usd=False):
    celdas = {clave: fila.get(i) for clave, i in columnas.items()}
    partida = {clave: _texto(celdas.get(clave)) for clave in
               ("item", "agrupador", "codigo", "descripcion", "um")}
    if not partida["codigo"]:
        partida["codigo"] = _texto(celdas.get("servicio"))
    faltan = [k for k in sorted(_MINIMAS) if celdas[k] is None]
    if faltan:
        raise ValueError("faltan datos de " + ", ".join(faltan))
    if celdas.get("pa") is not None:
        _numero(celdas["pa"], "pa")
    partida["item"] = partida["item"] or str(numero)
    partida["agrupador"] = partida["agrupador"] or grupo
    partida["um"] = unicodedata.normalize("NFKC", partida["um"]).upper()
    for campo in ("cantidad", "precio"):
        partida[campo] = _numero(celdas[campo], campo, usd)
    cantidad, precio = Decimal(partida["cantidad"]), Decimal(partida["precio"])
    if cantidad <= 0 or precio < 0:
        raise ValueError("revisa la cantidad y el precio unitario")
    calculado = (cantidad * precio).quantize(Decimal("0.01"), ROUND_HALF_UP)
    if celdas.get("subtotal") is not None:
        partida["subtotal"] = _numero(celdas["subtotal"], "subtotal", usd)
        if Decimal(partida["subtotal"]).quantize(Decimal("0.01"), ROUND_HALF_UP) != calculado:
            raise ValueError(f"el subtotal no coincide con cantidad × precio ({calculado})")
    else:
        partida["subtotal"] = str(calculado)
    return partida


def _suma_capitulo(fuente, n):
    """Solo un SUM vertical de parciales que comienza debajo del título."""
    if fuente.data_type != "f" or not isinstance(fuente.value, str):
        return None
    col = rf"\$?{fuente.column_letter}\$?"
    match = re.fullmatch(rf"=\+?SUM\(\s*{col}{n+1}(?:\s*:\s*{col}(\d+))?\s*\)", fuente.value, re.I)
    if match:
        return int(match[1] or n + 1)


def _leer(hoja, formulas, inicio, columnas, usd=False, criterio_fecha=None):
    cabecera, partidas, totales, avisos = {}, [], {}, []
    if usd:
        cabecera["moneda_origen"] = "USD"
    control = _control_documental(hoja, inicio, criterio_fecha)
    estructura = False
    membrete = False
    oferta, fecha_oferta = False, None
    totales_oferta = []
    grupos, pendiente, cache = Agrupadores(), None, False
    anterior_con_precio = None
    capitulos, parciales = [], {}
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
                claves = {_clave(_texto(c)) for c in fila.values()}
                if "estructuradecostosdegranalladoypintura" in claves:
                    membrete = True
                if "planilladepresentaciondeoferta" in claves:
                    oferta, membrete = True, False
                    continue
                if not estructura and ("sistemaintegradodegestion" in claves or "aimcomfor003" in claves):
                    membrete = True
                if "estructuradecostosdetallado" in claves or "estructuradecostos" in claves:
                    estructura, membrete = True, False
                    continue
                if membrete:
                    if len(fila) == 1:
                        celda = next(iter(fila.values()))
                        if isinstance(celda.value, date):
                            fecha_oferta = _texto(celda)
                    continue
                _cabecera({i: c for i, c in fila.items() if (n, i) not in control}, cabecera)
                if estructura and "moneda" in claves and cabecera.get("moneda") == "DOLARES_AMERICANOS":
                    cabecera["moneda_origen"] = "USD"
                continue
            if n == inicio:
                if oferta and fecha_oferta:
                    cabecera.setdefault("fecha", fecha_oferta)
                continue
            if _columnas(fila, cabecera.get("moneda_origen") == "USD", oferta=oferta):
                raise ValueError("hay otra tabla de partidas en la misma hoja")
            if oferta and "subtotal" in columnas:
                # En COM-FR-003, a la derecha del presupuesto hay cálculos auxiliares (USD/m²).
                limite = max(columnas.values())
                fila = {i: c for i, c in fila.items() if i <= limite}
                if not fila:
                    continue
            # En AIM-COM-FOR-003 el personal figura a la izquierda del cuadro de importes.
            # El cuadro comienza en la columna de unidad, no en la primera celda con texto.
            if estructura and partidas:
                derecha = {i: c for i, c in fila.items() if i >= columnas["um"]}
                if cabecera.get("moneda_origen") == "USD":
                    # La columna siguiente contiene la conversión auxiliar a soles.
                    derecha = {i: c for i, c in derecha.items() if i <= columnas["subtotal"]}
                if derecha and columnas["um"] in derecha and _resumen(derecha, cabecera, totales, True):
                    continue
                if "total" in totales and set(fila) == {columnas["descripcion"]}:
                    nota = _texto(fila[columnas["descripcion"]])
                    cabecera["observacion"] = (cabecera.get("observacion", "") + "\n" + nota).strip()
                    continue
            if _resumen(fila, cabecera, totales, estructura):
                continue
            if "total" in totales:
                if any(i in fila for i in (columnas["precio"], columnas["cantidad"])):
                    raise ValueError("hay datos adicionales después del total")
                avisos.append(f"Fila {n} posterior al total sin importar. Comprueba las notas del pie.")
                continue
            presentes = {k for k, i in columnas.items() if i in fila}
            if (estructura and not presentes and set(fila) == {columnas["subtotal"] + 1}
                    and _texto(next(iter(fila.values()))) in ("0", "0.0", "0.00")):
                continue
            if (estructura and partidas and pendiente is None and presentes == {"descripcion"}
                    and (("item" in columnas and set(fila) == {columnas["descripcion"]})
                         or _texto(fila.get(columnas["subtotal"] + 1)) in ("0", "0.0", "0.00"))):
                # El formato AIM permite procedimientos sin ítem bajo una partida.
                # Algunas versiones también incluyen un cero en la columna auxiliar.
                partidas[-1]["descripcion"] += "\n" + _texto(fila[columnas["descripcion"]])
                continue
            es_capitulo = False
            campo_total = "total_capitulo" if "total_capitulo" in columnas else "subtotal"
            if oferta and presentes == {"item", "descripcion", campo_total}:
                item = _texto(fila[columnas["item"]])
                if ruta(item) and re.search(r"\.0+$", item):
                    valor = _numero(fila[columnas[campo_total]], "subtotal", cabecera.get("moneda_origen") == "USD")
                    totales_oferta.append((n, len(partidas), ruta(item), Decimal(valor)))
                    presentes.remove(campo_total)
                    es_capitulo = True
            if estructura and presentes == {"item", "descripcion", "subtotal"}:
                pos = columnas["subtotal"]
                fin = _suma_capitulo(origen[pos], n)
                if fin and fin > n:
                    esperado = _numero(fila[pos], "subtotal", cabecera.get("moneda_origen") == "USD")
                    capitulos.append((n, fin, Decimal(esperado)))
                    presentes.remove("subtotal")
                    es_capitulo = True
            if presentes & {"agrupador", "descripcion"} and presentes <= {"item", "agrupador", "descripcion"}:
                etiqueta = _texto(fila[columnas["item"]]) if "item" in presentes else ""
                if {"agrupador", "descripcion"} <= presentes:
                    raise ValueError("hay un título de grupo ambiguo o una partida incompleta")
                if pendiente and not subordinado(ruta(etiqueta),grupos.niveles[-1][0]):
                    if not etiqueta or not grupos.niveles[-1][0]:
                        raise ValueError("hay un título de grupo ambiguo o una partida incompleta")
                    avisos.append(f"Fila {pendiente} sin partidas. Se conserva el orden de los títulos.")
                campo = "agrupador" if "agrupador" in presentes else "descripcion"
                grupos.titulo(etiqueta,_texto(fila[columnas[campo]]), capitulo=es_capitulo)
                pendiente = n
                anterior_con_precio = None
                continue
            if "subtotal" in totales:
                avisos.append(f"Se omitió un subtotal intermedio antes de la fila {n}.")
                del totales["subtotal"]
            partida = _partida(fila, columnas, "", len(partidas) + 1, cabecera.get("moneda_origen") == "USD")
            if "subtotal" in presentes:
                parciales[n] = Decimal(partida["subtotal"])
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
    # Los XLS binarios conservan el importe del capítulo, pero no su fórmula SUM.
    for n, desde, grupo, esperado in totales_oferta:
        suma = Decimal(0)
        tiene_partidas = False
        for i in range(desde, len(partidas)):
            if not subordinado(ruta(partidas[i]["item"]), grupo):
                break
            tiene_partidas = True
            suma += Decimal(partidas[i]["subtotal"])
        if not tiene_partidas or suma.quantize(Decimal("0.01"), ROUND_HALF_UP) != esperado.quantize(Decimal("0.01"), ROUND_HALF_UP):
            raise ValueError(f"{hoja.title}, fila {n}: el subtotal del capítulo no coincide con sus partidas")
    for inicio_grupo, fin, esperado in capitulos:
        importes = [v for fila, v in parciales.items() if inicio_grupo < fila <= fin]
        if (not importes or fin not in parciales or any(inicio_grupo < otra <= fin for otra, _, _ in capitulos)
                or sum(importes).quantize(Decimal("0.01"), ROUND_HALF_UP) != esperado.quantize(Decimal("0.01"), ROUND_HALF_UP)):
            raise ValueError(f"{hoja.title}, fila {inicio_grupo}: el subtotal del capítulo no coincide con sus partidas")
    if cache:
        avisos.append("Se usaron resultados de fórmulas guardados en Excel. Comprueba que estén actualizados.")
    return {"cabecera": cabecera, "partidas": partidas, "totales": totales, "avisos": avisos}


def leer_excel(ruta, hoja=None, *, usd=False, criterio_fecha=None, primera_hoja=False):
    """En Crear se procesa la primera hoja visible, aun si otras también contienen partidas."""
    archivo = Path(ruta)
    extension = archivo.suffix.lower()
    if extension not in FORMATOS:
        raise ValueError("Formato de libro no compatible.")
    # Ambas vistas leen la misma versión del archivo, aun si Excel lo guarda de nuevo.
    datos = archivo.read_bytes()
    if extension in BINARIOS:
        datos = abrir_binario(datos, extension)
    opciones = {"read_only": True, "keep_links": False}
    try:
        with closing(load_workbook(BytesIO(datos), data_only=True, **opciones)) as libro:
            if primera_hoja and not hoja:
                hoja = primera_visible(libro)
            tabla, inicio, columnas = _elegir(libro, hoja, usd)
            with closing(load_workbook(BytesIO(datos), data_only=False, **opciones)) as formulas:
                doc = _leer(tabla, formulas[tabla.title], inicio, columnas, usd, criterio_fecha)
                doc["hoja"] = tabla.title
                return doc
    except (BadZipFile, KeyError, OSError) as error:
        raise ValueError("El libro no es válido. Comprueba el formato y el cifrado de Excel.") from error
