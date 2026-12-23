"""Interfaz de escritorio. Rellena la pantalla oficial y deja el guardado al operador."""
from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import re
from urllib.parse import urlsplit

from .control import cambio, redondear, validar
from .erp import Sesion, ORIGEN, LOGIN, MODULO, NUEVO, coincidir
from .unidades import UnidadesERP


def mayusculas(datos, campos):
    for campo in campos:
        if isinstance(datos.get(campo), str):
            datos[campo] = datos[campo].upper()


def para_erp(original, unidades=None, *, cambiar_m=True):
    doc = deepcopy(original)
    cab = doc["cabecera"]
    # Solo el texto que se importa. Conservar identificadores, valores numéricos y el archivo original.
    mayusculas(cab, ("descripcion", "observacion", "solicitante", "comprador", "area_solicitante",
                     "pedido", "oferta", "garantia", "cotizacion", "pago"))
    for fila in doc["partidas"]:
        mayusculas(fila, ("descripcion", "agrupador", "um", "codigo"))
    if cab.get("moneda_origen") == "USD":
        if not cab.get("valor_cambio"):
            raise ValueError("Indica el tipo de cambio en Opciones para convertir las partidas a soles.")
        tasa = cambio(cab["valor_cambio"])
        cab["valor_cambio"] = str(tasa)
        cab.pop("moneda_origen")
        for fila in doc["partidas"]:
            precio = (Decimal(fila["precio"]) * tasa).quantize(Decimal("0.0000000001"), ROUND_HALF_UP)
            fila["precio"] = format(precio.normalize(), "f")
            fila["subtotal"] = str(redondear(precio * Decimal(fila["cantidad"])))
        doc["totales"] = {}
    esperado = validar(doc)["calculado"]
    if unidades is not None:
        unidades.adaptar(doc["partidas"], cambiar_m)
        if validar(doc)["calculado"] != esperado:
            raise ValueError("El cambio de unidad alteraría los totales de la cotización.")
    return doc


class Destino(Sesion):
    def __init__(self, contexto):
        self.contexto = contexto
        self.api = contexto.request
        self.catalogos, self.areas = {}, []

    def buscar(self, codigo, modo):
        if not codigo:
            if modo == "completar":
                raise ValueError("Falta el código de la cotización.")
            return None
        if not re.fullmatch(r"CS-\d+-\d{6}", codigo):
            raise ValueError("Código de cotización no válido.")
        lista = self._listar(MODULO+"/ListarPorPagina", dict(Codigo=codigo, Estado="",
            FechaRegistroDesde="", FechaRegistroHasta="", Descripcion="", ClienteNroDocumento="",
            ClienteNombre="", TipoDocumento=""), "T1.fecharegistro")
        exactos = [r for r in lista if r.get("Codigo") == codigo]
        if modo == "crear":
            if exactos:
                raise ValueError("El código ya existe. Selecciona Completar.")
            raise ValueError("El ERP asigna el código al crear. Deja el código en blanco.")
        if len(exactos) != 1 or not str(exactos[0]["Id"]).isdigit():
            raise ValueError("No se encontró una cotización única con ese código.")
        ficha = exactos[0]
        if ficha.get("Estado") != "EMITIDO":
            raise ValueError("La cotización está aprobada o anulada.")
        return ficha

    def preparar_destino(self, pagina, doc, modo, servicio):
        cab = doc["cabecera"]
        ficha = self.buscar(cab.get("codigo") if modo == "completar" else None, modo)
        ruta = MODULO+"/Editar/"+str(ficha["Id"]) if ficha else NUEVO
        cliente = area = None
        if not ficha:
            cliente = self._cliente(cab)
            if not cliente and cab.get("ruc"):
                raise ValueError("El RUC no coincide con un cliente único del ERP.")
            area = self._area(cab.get("area"))
            if cab.get("area") and not area:
                raise ValueError("Revisa el área en Opciones.")
        pagina.goto(ORIGEN+ruta, wait_until="load", timeout=45000)
        if pagina.url != ORIGEN+ruta:
            raise ValueError("El ERP no abrió la cotización de destino.")
        pagina.evaluate("() => { document.body.inert=true; }")
        pagina.wait_for_function("() => !!window.nuevo && !!window.jQuery && jQuery.isReady", timeout=15000)
        actuales = pagina.evaluate("() => nuevo.ObtenerModelo().detalles.map(d => d.codigo)")
        unicos = {s for s in actuales if s}
        predeterminado = servicio or (next(iter(unicos)) if len(unicos) == 1 else "")
        filas = []
        for n, partida in enumerate(doc["partidas"]):
            fila = dict(partida)
            valor = fila.get("codigo") or (actuales[n] if n < len(actuales) else predeterminado)
            if valor:
                servicios = self._datos(6)
                dato = coincidir(servicios,"Nombre",valor) or coincidir(servicios,"Codigo",valor)
                if not dato:
                    raise ValueError(f"Revisa el servicio de la partida {n+1}.")
                fila["codigo"] = dato["Nombre"].upper()
            else:
                fila["codigo"] = ""
            filas.append(fila)
        script = Path(__file__).with_name("destino.js").read_text(encoding="utf8")
        return pagina.evaluate(script, dict(ruta=ruta, cab=cab, filas=filas, cliente=cliente, area=area,
            id=str(ficha["Id"]) if ficha else "", ruc=str(ficha["Cliente"]["NroDocumento"]) if ficha else ""))


def abrir(original, modo, servicio, navegador):
    from playwright.sync_api import sync_playwright, TimeoutError as Espera, Error as ErrorNavegador
    if modo == "completar" and not original["cabecera"].get("codigo"):
        raise ValueError("Falta el código de la cotización.")
    with sync_playwright() as motor:
        nav = motor.chromium.launch(channel=navegador, headless=False, args=["--start-maximized"])
        try:
            ctx = nav.new_context(service_workers="block", accept_downloads=False, no_viewport=True, locale="es-PE")
            def filtrar(route):
                req = route.request
                url = urlsplit(req.url)
                if (url.scheme+"://"+url.netloc == ORIGEN and
                        (req.method == "GET" or (req.method == "POST" and url.path == LOGIN))):
                    route.continue_()
                else:
                    route.abort()
            ctx.route("**/*", filtrar)
            acceso = ctx.new_page()
            acceso.goto(ORIGEN+LOGIN, timeout=25000)
            acceso.wait_for_url(ORIGEN+"/", timeout=180000, wait_until="commit")
            pagina = ctx.new_page()
            destino = Destino(ctx)
            doc = para_erp(original, UnidadesERP(destino._datos(7)))
            destino.preparar_destino(pagina, doc, modo, servicio)
            acceso.close()
            ctx.unroute("**/*", filtrar)
            pagina.evaluate("() => { document.body.inert=false; }")
            pagina.bring_to_front()
            print("ERP_LISTO", flush=True)
            while nav.is_connected() and not pagina.is_closed():
                try:
                    pagina.wait_for_timeout(500)
                except ErrorNavegador:
                    break
        except Espera as exc:
            raise ValueError("Se agotó la espera del ERP o del inicio de sesión.") from exc
        except ErrorNavegador as exc:
            motivo = str(exc).splitlines()[0]
            if "Error: " in motivo:
                raise ValueError(motivo.rsplit("Error: ", 1)[1]) from exc
            raise ValueError("La ventana se cerró o el ERP no está disponible.") from exc
        finally:
            nav.close()
