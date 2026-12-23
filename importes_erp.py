"""Importes y datos de cabecera para el Inicio. Solo lee la ficha Editar del ERP, nunca la guarda."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
import os
import re
import time

from lxml import html

from conexion_erp import CARPETA, EDITAR

VERSION = 1
ARCHIVO = CARPETA/"importes.json"
FINALES = {"APROBADO", "ANULADO"}
HILOS = 6
PLAZO = 20  # segundos por lectura del Inicio; el resto se completa en la siguiente.


def _texto(arbol, ident):
    el = arbol.get_element_by_id(ident, None)
    if el is None:
        return ""
    if el.tag == "select":
        elegida = el.xpath(".//option[@selected]")
        return elegida[0].text_content().strip() if elegida and el.value else ""
    dato = el.value if el.tag in ("input", "textarea") else el.text_content()
    return " ".join((dato or "").split())


def _numero(texto):
    hallado = re.search(r"-?\d[\d,]*(?:\.\d+)?", texto)
    if not hallado:
        raise ValueError("Importe ausente.")
    return float(Decimal(hallado[0].replace(",", "")).quantize(Decimal("0.01")))


def _pago(texto):
    if not texto:
        return ""
    limpio = texto.replace("_", " ").lower().replace("credito", "crédito").replace("dias", "días")
    return limpio[:1].upper() + limpio[1:]


def leer_ficha(pagina, fila):
    """Total en soles sin IGV y datos visibles en la cabecera de la ficha."""
    arbol = html.fromstring(pagina)
    if (_texto(arbol, "Id") != str(fila["Id"])
            or not arbol.xpath("//input[@value=$c]", c=fila["Codigo"])):
        raise ValueError("La ficha no coincide con el listado.")
    total = _numero(_texto(arbol, "Total") or _texto(arbol, "TotalAfecto"))
    dolares = "DOLAR" in _texto(arbol, "TipoCambio").upper()
    datos = dict(amount=total, currency="USD" if dolares else "PEN", area=_texto(arbol, "Area"),
                 requester=_texto(arbol, "Solicitante"), payment=_pago(_texto(arbol, "CondicionPago")))
    if dolares:
        try:
            datos["amountUsd"] = _numero(_texto(arbol, "TotalAfectoCambio"))
        except ValueError:
            datos["amountUsd"] = None
    return datos


def _cargar():
    try:
        datos = json.loads(ARCHIVO.read_text("utf8"))
        if datos.get("v") == VERSION and isinstance(datos.get("fichas"), dict):
            return datos["fichas"]
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def _guardar(fichas):
    try:
        CARPETA.mkdir(parents=True, exist_ok=True)
        temporal = ARCHIVO.with_suffix(".tmp")
        temporal.write_text(json.dumps({"v": VERSION, "fichas": fichas}, ensure_ascii=False), "utf8")
        os.replace(temporal, ARCHIVO)
    except OSError:
        pass  # Sin caché se vuelve a leer en la próxima actualización.


def vigente(guardada, fila, ahora, hoy=None):
    if not guardada or guardada.get("estado") != fila["Estado"]:
        return False
    if guardada.get("currency") == "USD" and "amountUsd" not in guardada:
        return False
    if fila["Estado"] in FINALES:
        return True
    registro = datetime.strptime(fila["FechaRegistro"].split()[0], "%d/%m/%Y").date()
    reciente = ((hoy or date.today()) - registro).days <= 3
    return ahora - guardada.get("leido", 0) < (600 if reciente else 6 * 3600)


def completar_importes(sesion, filas, plazo=PLAZO, hilos=HILOS):
    """Devuelve, en el orden de `filas`, los datos de cada ficha o la marca de pendiente."""
    ahora = time.time()
    claves = [str(int(f["Id"])) for f in filas]
    fichas = {k: v for k, v in _cargar().items() if k in set(claves)}
    pendientes = [f for f, k in zip(filas, claves) if not vigente(fichas.get(k), f, ahora)]
    # Primero las que nunca se leyeron. El listado ya viene del más reciente al más antiguo.
    pendientes.sort(key=lambda f: str(int(f["Id"])) in fichas)
    fin = time.monotonic() + plazo
    cambios = False

    def leer(fila):
        return leer_ficha(sesion._consulta(EDITAR + "/" + str(int(fila["Id"]))), fila)

    if pendientes:
        cola = iter(pendientes)
        with ThreadPoolExecutor(hilos) as grupo:
            activos = {}
            for fila in cola:
                activos[grupo.submit(leer, fila)] = fila
                if len(activos) == hilos:
                    break
            while activos:
                hechos, _ = wait(activos, return_when=FIRST_COMPLETED)
                for hecho in hechos:
                    fila = activos.pop(hecho)
                    try:
                        datos = hecho.result()
                    except (ValueError, KeyError, InvalidOperation):
                        datos = dict(amount=None)  # Ficha ilegible: no se reintenta hasta que caduque.
                    except OSError:
                        continue  # Corte de red: queda pendiente.
                    fichas[str(int(fila["Id"]))] = dict(datos, estado=fila["Estado"], leido=time.time())
                    cambios = True
                    if time.monotonic() < fin:
                        siguiente = next(cola, None)
                        if siguiente is not None:
                            activos[grupo.submit(leer, siguiente)] = siguiente
    if cambios:
        _guardar(fichas)

    resultado = []
    for fila, clave in zip(filas, claves):
        guardada = fichas.get(clave)
        if not guardada or guardada.get("estado") != fila["Estado"]:
            resultado.append(dict(amount=None, amountPending=True))
            continue
        resultado.append({k: guardada.get(k) for k in ("amount", "amountUsd", "currency", "area", "requester", "payment")}
                         | dict(amountPending=False))
    return resultado
