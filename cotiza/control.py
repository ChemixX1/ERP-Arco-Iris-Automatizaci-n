"""Cotejo independiente de importes. Nunca ajusta las filas para cuadrar."""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation, ROUND_CEILING
from datetime import datetime
from pathlib import Path
from .descripciones import preparar_descripciones
import re

CENT = Decimal("0.01")


def redondear(valor):
    return valor.quantize(CENT, rounding=ROUND_HALF_UP)


def decimal(cadena):
    if not re.fullmatch(r"\d{1,14}(?:\.\d{1,10})?", str(cadena)):
        raise ValueError(f"Importe no válido {cadena!r}. Se requiere punto decimal sin miles.")
    return Decimal(str(cadena))


def cambio(tasa, superior=False):
    """Recibe soles por dólar. El redondeo al décimo superior es opcional."""
    valor = decimal(str(tasa).strip().replace(",","."))
    if not Decimal("0.1") <= valor <= 10:
        raise ValueError("Revisar soles por dólar. Por ejemplo, escribir 3.60 en vez de 360.")
    return valor.quantize(Decimal("0.1"),rounding=ROUND_CEILING) if superior else valor


def criterio_fecha(opciones):
    if opciones.get("mode") == "completar":
        return "erp"
    return "confirmada" if opciones.get("documentDate") is True else "consultar"


def leer(path, hoja=None, *, moneda_origen=None, tasa=None, criterio_fecha=None):
    """Con una moneda explícita, confirmar la divisa antes de cotejar los importes originales."""
    if moneda_origen not in (None, "USD", "PEN"):
        raise ValueError("Selecciona Soles o Dólares como moneda del archivo.")
    if moneda_origen == "USD":
        if not tasa:
            raise ValueError("Indica el tipo de cambio en soles por dólar.")
        tasa = str(cambio(tasa))
    elif moneda_origen == "PEN" and tasa:
        raise ValueError("El tipo de cambio solo se aplica a precios en dólares.")
    path=Path(path)
    if path.suffix.lower()==".pdf":
        from .pdf_erp import leer_pdf
        doc = leer_pdf(path)
    else:
        from .excel import leer_excel
        doc = leer_excel(path, hoja, usd=moneda_origen == "USD", criterio_fecha=criterio_fecha)
    if moneda_origen:
        from .excel import _MONEDAS
        cab = doc["cabecera"]
        declarada = str(cab.get("moneda") or "").strip().upper()
        if declarada and declarada not in _MONEDAS:
            raise ValueError("No se reconoce la moneda del archivo.")
        declarada = _MONEDAS.get(declarada)
        if moneda_origen == "USD":
            if declarada == "SOLES":
                raise ValueError("El archivo indica soles. Selecciona Soles o revisa el documento.")
            cab.update(moneda="DOLARES_AMERICANOS", moneda_origen="USD", valor_cambio=tasa)
        else:
            if declarada == "DOLARES_AMERICANOS" or cab.get("moneda_origen") == "USD":
                raise ValueError("El archivo indica dólares. Selecciona Dólares e ingresa el tipo de cambio.")
            cab["moneda"] = "SOLES"
    return preparar_descripciones(doc)


def usar_m2(doc):
    """Corrección explícita de la etiqueta M. No infiere áreas a partir de longitudes."""
    modificadas = 0
    for fila in doc["partidas"]:
        if fila["um"] == "M":
            fila["um_origen"] = fila["um"]
            fila["um"] = "M2"
            modificadas += 1
    if modificadas:
        doc["avisos"].append(f"UM cambiada de M a M2 en {modificadas} filas por indicación del usuario. "
                             "Se conservan metrados y precios. Verificar que corresponda cobrar por superficie.")
    return modificadas


def validar(doc):
    cab = doc["cabecera"]
    avisos = list(doc.get("avisos", []))
    filas=doc["partidas"]
    if not filas:
        raise ValueError("Faltan las partidas.")
    if cab.get("ruc") and not re.fullmatch(r"\d{11}", str(cab["ruc"])):
        raise ValueError("El RUC debe contener once dígitos.")
    if cab.get("fecha"):
        datetime.strptime(cab["fecha"],"%d/%m/%Y")
    for campo in ("validez","entrega","garantia_meses"):
        if cab.get(campo):
            decimal(cab[campo])
    for campo in ("ruc","fecha","cliente","descripcion","moneda","pago","area","gastos","utilidad"):
        if cab.get(campo) in (None, ""):
            avisos.append(f"Falta {campo} en la cabecera. Revisar antes de emitir.")
    tasas = {k:decimal(cab.get(k) or "0") for k in ("gastos","utilidad","descuento")}
    if tasas["descuento"]>100:
        raise ValueError("Descuento superior a 100 %.")
    if cab.get("moneda") not in ("SOLES","DOLARES_AMERICANOS","",None):
        raise ValueError("Moneda no identificada.")
    if cab.get("moneda_origen")=="USD":
        if cab.get("valor_cambio"):
            cambio(cab["valor_cambio"])
    elif cab.get("moneda")=="DOLARES_AMERICANOS":
        cambio(cab.get("valor_cambio",""))
        avisos.append("Se usa el importe en soles como base y solo se convierte el total a dólares.")
    base = impresos = Decimal(0)
    vistos, diferencias, repetidas = {}, [], []
    for i,f in enumerate(filas,1):
        for k in ("descripcion","um","cantidad","precio","subtotal"):
            if not str(f.get(k) or "").strip():
                raise ValueError(f"Partida {i}, {f.get('origen','')}. Falta {k}.")
        for k in ("descripcion","agrupador","codigo","um"):
            if any(c in str(f.get(k,'')) for c in ("<",">","\0")):
                raise ValueError(f"Fila {i}. Revisar caracteres incompatibles con el ERP en {k}.")
        try:
            q,p,s=(decimal(f[k]) for k in ("cantidad","precio","subtotal"))
        except (ValueError,InvalidOperation) as exc:
            raise ValueError(f"Partida {i}. {exc}") from exc
        if not q or not p:
            avisos.append(f"Revisar precio o cantidad en cero de la partida {i}.")
        base+=q*p
        impresos+=s
        if redondear(q*p)!=redondear(s):
            diferencias.append(i)
        llave=tuple(str(f.get(k,"")).strip().upper() for k in ("agrupador","codigo","descripcion","um","cantidad","precio"))
        if llave in vistos:
            repetidas.append((vistos[llave],i))
        vistos[llave]=i
    if len(repetidas)==1:
        avisos.append("Se conservó una coincidencia de descripción, grupo e importes.")
    elif repetidas:
        avisos.append(f"Se conservaron {len(repetidas)} coincidencias de descripción, grupo e importes.")
    if len(diferencias)==1:
        avisos.append("Un parcial impreso difiere de cantidad × precio a dos decimales.")
    elif diferencias:
        avisos.append(f"{len(diferencias)} parciales impresos difieren de cantidad × precio a dos decimales.")
    gastos=base*tasas["gastos"]/100
    utilidad=base*tasas["utilidad"]/100
    bruto=base+gastos+utilidad
    descuento=bruto*tasas["descuento"]/100
    total=bruto-descuento
    calculo=dict(subtotal=base,gastos=gastos,utilidad=utilidad,descuento=descuento,total=total)
    if cab.get("igv"):
        igv=total*decimal(cab["igv"])/100
        calculo.update(igv=igv,total_con_igv=total+igv)
    delta={}
    for k,v in calculo.items():
        fuente=doc["totales"].get(k)
        if fuente not in (None,''):
            dif=redondear(v)-redondear(decimal(fuente))
            if dif:
                delta[k]=f"{dif:.2f}"
    if delta:
        avisos.append("Los totales calculados difieren del documento. No emitir ni ajustar precios para compensar.")
    if not doc['totales'].get('total'):
        avisos.append("Sin total declarado para cotejar la oferta.")
    campos=27+len(filas)*10
    if campos>1000:
        avisos.append(f"Se estiman {campos} campos. Capacidad del servidor sin verificar.")
    return dict(avisos=avisos, diferencias=diferencias, repetidas=repetidas,desvios=delta,
                parciales=f"{impresos:.2f}",calculado={k:f"{redondear(v):.2f}" for k,v in calculo.items()})

