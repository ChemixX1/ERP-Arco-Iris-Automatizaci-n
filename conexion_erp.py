"""Sesión del ERP limitada a los catálogos y las cotizaciones de servicios."""
import ctypes
import json
import os
import re
import threading
from ctypes import wintypes
from datetime import date, datetime
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlencode

from cotiza.erp import LOGIN, MODULO, NUEVO, ORIGEN, Sesion

EDITAR = MODULO + "/Editar"
LISTA = MODULO + "/ListarPorPagina"
CARPETA = Path(os.environ["LOCALAPPDATA"]) / "ArcoIris" / "Cotizaciones"
# Las fichas del Inicio se leen en paralelo y comparten las cookies de la sesión.
COOKIES = threading.Lock()
PERMITIDAS = {LOGIN, NUEVO, LISTA, "/General/Area/SelectOne",
              "/General/Dato/ListarPorPagina", "/General/SocioNegocio/ListarPorPagina"}


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def proteger(datos, guardar):
    memoria = ctypes.create_string_buffer(datos)
    entrada = Blob(len(datos), ctypes.addressof(memoria))
    salida = Blob()
    crypt = ctypes.windll.crypt32
    funcion = crypt.CryptProtectData if guardar else crypt.CryptUnprotectData
    if not funcion(ctypes.byref(entrada), None, None, None, None, 1, ctypes.byref(salida)):
        raise ValueError("Windows no pudo abrir la credencial del ERP para este usuario.")
    try:
        return ctypes.string_at(salida.data, salida.size)
    finally:
        ctypes.memset(salida.data, 0, salida.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(salida.data))


def configurar(usuario, clave):
    sesion = Conexion(usuario, clave)
    sesion.listado(limite=1)
    CARPETA.mkdir(parents=True, exist_ok=True)
    destino = CARPETA/"acceso.bin"
    if destino.exists():
        if json.loads(proteger(destino.read_bytes(), False)) == [usuario, clave]:
            return
        raise ValueError("Ya existe otro acceso para este usuario de Windows.")
    with destino.open("xb") as archivo:
        archivo.write(proteger(json.dumps([usuario, clave]).encode(), True))


def conectar():
    destino = CARPETA/"acceso.bin"
    if not destino.is_file():
        raise ValueError("Falta configurar el acceso al ERP para este usuario de Windows.")
    return Conexion(*json.loads(proteger(destino.read_bytes(), False)))


class Conexion(Sesion):
    def __init__(self, usuario, clave):
        self.cookies = SimpleCookie()
        self.areas, self.catalogos = [], {}
        pantalla = self._consulta(LOGIN)
        if 'name="Nombre"' not in pantalla or 'name="Clave"' not in pantalla:
            raise ValueError("No se reconoció el acceso del ERP.")
        self._peticion(LOGIN, urlencode({"Nombre": usuario, "Clave": clave}))

    def _consulta(self, ruta, parametros=None):
        if ruta not in PERMITIDAS and not re.fullmatch(EDITAR+r"/\d+", ruta):
            raise ValueError("Ruta de consulta no válida.")
        return self._peticion(ruta + ("?"+urlencode(parametros) if parametros else ""))

    def _peticion(self, ruta, cuerpo=None, referencia=None):
        if cuerpo is not None and ruta not in {LOGIN, NUEVO, EDITAR}:
            raise ValueError("Destino de envío inválido.")
        conexion = HTTPConnection(ORIGEN.split("://")[1], timeout=75 if referencia else 20)
        with COOKIES:
            cab = {"Cookie": "; ".join(k+"="+v.coded_value for k,v in self.cookies.items())}
        if cuerpo is not None:
            cab["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        if referencia:
            cab.update({"Origin": ORIGEN, "Referer": ORIGEN+referencia, "X-Requested-With":"XMLHttpRequest"})
        try:
            conexion.request("POST" if cuerpo is not None else "GET", ruta, body=cuerpo, headers=cab)
            res = conexion.getresponse()
            for k,v in res.getheaders():
                if k.lower()=="set-cookie":
                    with COOKIES:
                        self.cookies.load(v)
            texto = res.read().decode("utf-8-sig", errors="replace")
            if ruta == LOGIN and cuerpo is not None:
                if res.status!=302 or res.getheader("Location") not in ("/",ORIGEN+"/"):
                    raise ValueError("El ERP rechazó el acceso.")
            elif res.status != 200:
                raise ValueError(f"El ERP respondió HTTP {res.status}.")
            return texto
        finally:
            conexion.close()

    def _pagina(self, codigo="", limite=50, ruc="", asunto="", pagina=1, desde="", hasta=""):
        filtros = dict(Codigo=codigo, Estado="", FechaRegistroDesde=desde, FechaRegistroHasta=hasta,
                       Descripcion=asunto, ClienteNroDocumento=ruc, ClienteNombre="", TipoDocumento="")
        params = dict(pageIndex=pagina, pageSize=limite, orderBy="T1.fecharegistro", sort="desc",
                      **{"filter."+k:v for k,v in filtros.items()})
        return json.loads(self._consulta(LISTA, params))

    def listado(self, codigo="", limite=50, ruc="", asunto=""):
        return self._pagina(codigo, limite, ruc, asunto)["lista"] or []

    def historial_inicio(self):
        """Doce meses del listado de servicios, incluyendo el mes en curso."""
        hoy = date.today()
        desde = date(hoy.year - 1, hoy.month + 1, 1) if hoy.month < 12 else date(hoy.year, 1, 1)
        registros = {}
        total = None
        pagina = 1
        while True:
            datos = self._pagina(limite=1000, pagina=pagina, desde=desde.strftime("%d/%m/%Y"),
                                 hasta=hoy.strftime("%d/%m/%Y"))
            filas = datos["lista"] or []
            cantidad = int(datos["totalRows"])
            if total is None:
                total = cantidad
            if total != cantidad or len(registros) + len(filas) > total:
                break
            for fila in filas:
                fecha = datetime.strptime(fila["FechaRegistro"].split()[0], "%d/%m/%Y").date()
                if not desde <= fecha <= hoy:
                    raise ValueError("Las fechas del ERP no coinciden con el período solicitado.")
                registros[fila["Codigo"]] = fila
            if len(registros) == total:
                return list(registros.values())
            if not filas or pagina * 1000 >= total:
                break
            pagina += 1
        raise ValueError("El listado del ERP cambió o está incompleto. Vuelve a actualizar.")

    def ficha(self, codigo):
        filas = [r for r in self.listado(codigo) if r["Codigo"] == codigo]
        if len(filas)!=1 or not str(filas[0]["Id"]).isdigit():
            raise ValueError("No se encontró una ficha única para ese código.")
        registro = filas[0]
        if registro["Estado"]!="EMITIDO":
            raise ValueError("La ficha ya está aprobada o anulada.")
        return registro, self._consulta(EDITAR+"/"+str(registro["Id"]))

    def guardar(self, modelo, cuerpo):
        ruta = EDITAR if "id" in modelo else NUEVO
        referencia = EDITAR+"/"+str(int(modelo["id"])) if ruta==EDITAR else NUEVO
        return self._peticion(ruta, cuerpo, referencia)
