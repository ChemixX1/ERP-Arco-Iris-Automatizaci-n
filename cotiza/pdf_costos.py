"""Estructuras de costos AIM exportadas desde Excel con tablas de texto."""
from datetime import date
from decimal import Decimal
import re
from types import SimpleNamespace

from .agrupadores import Agrupadores
from .excel import _columnas, _MONEDAS, _partida, _resumen
from .control import validar


def _fecha(valor, creacion):
    # El campo de la plantilla es una fecha de revisión. Solo usar la fecha del cliente.
    partes = re.fullmatch(r"(\d{1,2})[ ./-]([a-záéíóú]+|\d{1,2})\.?(?:[ ./-](\d{4}))?", valor, re.I)
    if not partes:
        return ""
    dia, mes, anio = partes.groups()
    meses = "ene feb mar abr may jun jul ago sep oct nov dic".split()
    if not mes.isdigit():
        abreviado = mes[:3].lower().replace("set", "sep")
        if abreviado not in meses:
            return ""
        mes = str(meses.index(abreviado) + 1)
    if not anio:
        marca = re.match(r"(?:D:)?(\d{4})(\d{2})(\d{2})", creacion or "")
        if not marca or (int(marca[2]), int(marca[3])) != (int(mes), int(dia)):
            return ""
        anio = marca[1]
    return date(int(anio), int(mes), int(dia)).strftime("%d/%m/%Y")


def _cabecera(texto, creacion):
    def campo(patron):
        dato = re.search(patron, texto, re.I | re.M)
        return " ".join(dato[1].split()) if dato else ""

    # Cuando la etiqueta y el nombre se superponen, el PDF intercala la inicial antes de los dos puntos.
    texto = re.sub(r"^Atenci[oó]n([^\W\d_]):[ \t]*", r"Atención: \1", texto, flags=re.I | re.M)
    cliente = campo(r"^Cliente *: *(.*?)(?= *Correlativo *:|$)")
    fecha = campo(r"^Fecha *: *(.*?)(?= *Revisi[oó]n *:|$)")
    obra = campo(r"^Obra *: *([\s\S]*?)(?=\b(?:Moneda|Lugar|Atenci[oó]n) *:)")
    obra = re.sub(r"\bPlazo *: *(?:\d+(?:[.,]\d+)?\s*(?:d[ií]as?|semanas?|meses?|horas?)?)?", "", obra, flags=re.I)
    moneda = campo(r"\bMoneda *: *([^\n]+)$").upper()
    if moneda not in _MONEDAS:
        raise ValueError("Comprueba la moneda de la estructura de costos.")
    datos = dict(cliente=cliente, fecha=_fecha(fecha, creacion), descripcion=" ".join(obra.split()),
                 solicitante=campo(r"^Atenci[oó]n *: *(.*)$"), moneda=_MONEDAS[moneda])
    if datos["moneda"] == "DOLARES_AMERICANOS":
        datos["moneda_origen"] = "USD"
    return datos


def _celdas(valores):
    fila = {}
    for i, valor in enumerate(valores):
        if not valor or not valor.strip():
            continue
        texto = valor.strip()
        # El formato contable de Excel puede separar dígitos dentro de una celda de moneda.
        # Conservar separadores de miles y decimales. _partida coteja cantidad × precio.
        if re.fullmatch(r"(?:S/\.?|US\$|\$|PEN|USD)\s*[\d ,.\u00a0]+[.,]\d{2}", texto, re.I):
            texto = re.sub(r"(?<=\d)[ \u00a0]+(?=\d)", "", texto)
        fila[i] = SimpleNamespace(value=texto, number_format="General")
    return fila


def leer_estructura(pdf, portada):
    inicio = re.search(r"^Cliente *:", portada, re.I | re.M)
    if not inicio:
        raise ValueError("Falta la cabecera del cliente en la estructura de costos.")
    cab = _cabecera(portada[inicio.start():], (pdf.metadata or {}).get("CreationDate"))
    grupos = Agrupadores()
    partidas, totales = [], {}
    columnas = None
    for n, pagina in enumerate(pdf.pages, 1):
        for tabla in pagina.find_tables():
            filas = tabla.extract()
            if not filas:
                continue
            indices = _columnas(_celdas(filas[0]), cab.get("moneda_origen") == "USD")
            if indices and {"item", "subtotal"} <= indices.keys():
                columnas = indices
                filas = filas[1:]
            elif len(filas[0]) <= 4:
                # El resumen está en una tabla aparte. Los datos del membrete y la
                # relación de personal quedan fuera de las partidas.
                if not partidas:
                    continue
                for valores in filas:
                    celdas = _celdas(valores)
                    if celdas:
                        _resumen(celdas, cab, totales, True)
                if "total_con_igv" in totales and tabla.bbox[3] < pagina.height:
                    inferior = pagina.crop((0, tabla.bbox[3]+0.1, pagina.width, pagina.height))
                    cab["observacion"] = (inferior.extract_text() or "").strip()
                continue
            elif not columnas or len(filas[0]) != max(columnas.values())+1:
                continue
            for valores in filas:
                fila = _celdas(valores)
                if not fila:
                    continue
                if _columnas(fila, cab.get("moneda_origen") == "USD"):
                    continue
                if "total" in totales:
                    raise ValueError("Se encontraron más partidas después del total.")
                item = fila.get(columnas["item"])
                descripcion = fila.get(columnas["descripcion"])
                if not item or not descripcion:
                    raise ValueError(f"Partida incompleta en la página {n}.")
                if set(fila) == {columnas["item"], columnas["descripcion"]}:
                    grupos.titulo(item.value, descripcion.value)
                    continue
                if columnas["subtotal"] not in fila:
                    raise ValueError(f"Falta el parcial de la partida {item.value}.")
                try:
                    partida = _partida(fila, columnas, grupos.nombre, len(partidas)+1,
                                        cab.get("moneda_origen") == "USD")
                except ValueError as error:
                    raise ValueError(f"Página {n}, partida {item.value}: {error}") from error
                # La numeración se puede reiniciar en otro capítulo. Conservar el orden impreso.
                partida["pagina"] = n
                partidas.append(partida)
    if not partidas or not {"subtotal", "total"} <= totales.keys():
        raise ValueError("Faltan partidas o el cuadro de importes de la estructura de costos.")
    doc = dict(cabecera=cab, partidas=partidas, totales=totales, avisos=[])
    control = validar(doc)
    if any(abs(Decimal(v)) > Decimal("0.01") for v in control["desvios"].values()):
        raise ValueError("Los importes de la estructura de costos no coinciden con las partidas.")
    return doc
