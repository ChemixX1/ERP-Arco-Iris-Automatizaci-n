"""Integración exclusiva con el formulario en blanco. Nunca emite ni actualiza."""
from pathlib import Path
import json
import re
import unicodedata
from urllib.parse import urlsplit
from .control import validar
from .unidades import UnidadesERP

ORIGEN = "http://192.168.1.253"
MODULO = "/Venta/CotizacionServicio"
NUEVO = MODULO+"/Nuevo"
LOGIN = "/Account/Login"


def autorizar(metodo, url):
    """Permite cargar la vista y sus recursos, sin aceptar escrituras del navegador."""
    partes = urlsplit(url)
    if metodo != "GET" or partes.scheme+"://"+partes.netloc!=ORIGEN:
        return False
    return partes.path in (NUEVO,LOGIN,"/favicon.ico") or partes.path.startswith("/Assets/")


def normal(s):
    return " ".join(unicodedata.normalize("NFKD",str(s)).encode("ascii","ignore").decode().upper().split())


def texto_busqueda(texto):
    """El buscador del ERP falla con un apóstrofo. Se busca lo anterior y el texto completo se compara aquí."""
    return texto.split("'")[0].strip()


def coincidir(lista,campo,valor):
    coincidencias = [r for r in lista if normal(r.get(campo,''))==normal(valor)]
    return coincidencias[0] if len(coincidencias)==1 else None


class Sesion:
    def __init__(self, navegador, usuario, clave):
        self.contexto = navegador.new_context(service_workers="block", accept_downloads=False,
                                               no_viewport=True, locale="es-PE")
        self.contexto.route("**/*", self._filtro)
        self.api = self.contexto.request
        pagina = self._consulta(LOGIN)
        if 'name="Clave"' not in pagina or 'name="Nombre"' not in pagina:
            raise ValueError("Cambió la pantalla de acceso al ERP.")
        # Única solicitud POST del programa. Las credenciales no se escriben en disco.
        r = self.api.post(ORIGEN+LOGIN,form={"Nombre":usuario,"Clave":clave},
                          max_redirects=0, timeout=15000)
        if r.status!=302 or r.headers.get("location") not in ("/",ORIGEN+"/"):
            raise ValueError("El ERP rechazó el inicio de sesión o cambió su respuesta.")
        self.catalogos={}
        self.areas=[]

    @staticmethod
    def _filtro(route):
        req = route.request
        if autorizar(req.method,req.url):
            route.continue_()
        else:
            route.abort()

    def _consulta(self, ruta, parametros=None):
        if ruta not in {LOGIN,"/General/Area/SelectOne","/General/Dato/ListarPorPagina",
                        "/General/SocioNegocio/ListarPorPagina", MODULO+"/ListarPorPagina"}:
            raise ValueError("Ruta no permitida.")
        r=self.api.get(ORIGEN+ruta,params=parametros or {},timeout=20000,max_redirects=0)
        if r.status!=200:
            raise ValueError(f"El ERP no respondió a la consulta {ruta} (HTTP {r.status}).")
        return r.text()

    def _listar(self, ruta, filtros, orden, completo=False):
        lista=[]
        for pagina in range(1,51):
            texto=self._consulta(ruta,dict(pageIndex=pagina,pageSize=25,orderBy=orden,
                                           sort="asc",**{"filter."+k:v for k,v in filtros.items()}))
            try:
                datos=json.loads(texto)
                filas=datos["lista"] or []
                lista.extend(filas)
                if not completo or len(lista)==int(datos["totalRows"]):
                    return lista
                if not filas or len(lista)>int(datos["totalRows"]):
                    break
            except (ValueError,KeyError,TypeError) as exc:
                raise ValueError(f"No se reconoció la lista del ERP en {ruta}.") from exc
        raise ValueError("No se pudo verificar todo el catálogo.")

    def _datos(self,padre):
        if padre not in self.catalogos:
            self.catalogos[padre]=self._listar("/General/Dato/ListarPorPagina",
                 {"PadreId":padre,"Estado":1,"Codigo":"","Nombre":""},"Codigo",True)
        return self.catalogos[padre]

    def _areas(self):
        if not self.areas:
            texto=self._consulta("/General/Area/SelectOne")
            patron=re.search(r"\blet\s+data\s*=\s*",texto)
            if not patron:
                raise ValueError("El ERP cambió la selección de áreas.")
            raiz,_=json.JSONDecoder().raw_decode(texto[patron.end():])
            def agregar(nodo, ruta=()):
                nombre = nodo.get("text") or ""
                if nombre and str(nodo.get("id", "")).isdigit() and int(nodo["id"]) > 0:
                    self.areas.append(dict(nombre=nombre, id=nodo["id"], ruta=ruta))
                for hijo in nodo.get("children") or []:
                    agregar(hijo, ruta + (normal(nombre),))
            for nodo in raiz if isinstance(raiz, list) else [raiz]:
                agregar(nodo)
        return self.areas

    def _area(self, nombre, *, gerencia=None):
        if not nombre:
            return None
        areas = self._areas()
        if gerencia:
            areas = [area for area in areas if normal(gerencia) in area["ruta"]]
        return coincidir(areas, "nombre", nombre)

    def _cliente(self,cab):
        if not (cab.get("ruc") or cab.get("cliente")):
            return None
        ruc=cab.get("ruc") or ""
        clientes=self._listar("/General/SocioNegocio/ListarPorPagina",
           {"NroDocumento":ruc,"Nombre":"" if ruc else texto_busqueda(cab["cliente"]),"Tipos[0]":1,"Tipos[1]":3},"Nombre",completo=True)
        r=coincidir(clientes,"NroDocumento" if ruc else "Nombre",ruc or cab["cliente"])
        if r:
            return dict(id=r["Id"],nrodocumento=r["NroDocumento"],nombre=r["Nombre"],deudor=r.get("Deudor",False))
        return None

    def preparar(self,doc,servicio="",area="",cotejar=False):
        from .destino import para_erp
        doc = para_erp(doc, UnidadesERP(self._datos(7)))
        cab=dict(doc["cabecera"])
        cab["area"]=cab.get("area") or area
        control=validar({**doc,"cabecera":cab})
        avisos=control["avisos"]
        ficha=None
        cliente=self._cliente(cab)
        destino=self._area(cab.get("area"))
        if not cliente:
            raise ValueError("Cliente sin coincidencia única en el ERP. Revise el RUC.")
        if not destino:
            raise ValueError("Indique el área exacta del catálogo mediante --area.")
        if normal(cliente["nombre"])!=normal(cab.get("cliente","")):
            avisos.append("El nombre del cliente difiere del documento. Se tomó el RUC exacto del catálogo.")
        if cliente.get("deudor"):
            avisos.append("El ERP marca al cliente como deudor.")
        if cab.get("codigo"):
            encontrados=self._listar(MODULO+"/ListarPorPagina",{"Codigo":cab["codigo"],
                "Estado":"","FechaRegistroDesde":"","FechaRegistroHasta":"","Descripcion":"",
                "ClienteNroDocumento":"","ClienteNombre":"","TipoDocumento":""},"T1.fecharegistro")
            if any(r.get("Codigo")==cab["codigo"] for r in encontrados):
                avisos.insert(0, f"Ya existe {cab['codigo']}. Esta vista temporal no modifica el original.")
                if cotejar:
                    from .cotejo import leer_ficha
                    ref=coincidir(encontrados,"Codigo",cab["codigo"])
                    if not ref or not str(ref["Id"]).isdigit() or not cab.get("ruc"):
                        raise ValueError("Para cotejar se requiere un código único y RUC del archivo.")
                    # Solo HTML de lectura del mismo código localizado en el listado.
                    r=self.api.get(ORIGEN+MODULO+"/Editar/"+str(ref["Id"]),max_redirects=0,timeout=20000)
                    if r.status!=200:
                        raise ValueError(f"No se pudo consultar la ficha (HTTP {r.status}).")
                    ficha=leer_ficha(r.text(),cab["codigo"],cab["ruc"])
        if cab.get("cotizacion"):
            cab["observacion"]=(cab.get("observacion","")+"\nCOTIZACIÓN "+cab["cotizacion"]).strip()
        if cab.get("pago") and "negociable" in cab["pago"].lower():
            cab["observacion"]+="\n"+cab["pago"]
        servicios=self._datos(6)
        filas=[]
        revisar=set(control["diferencias"])
        for i,orig in enumerate(doc["partidas"],1):
            f=dict(orig)
            codigo=f.get("codigo") or servicio
            dato=coincidir(servicios,"Nombre",codigo) or coincidir(servicios,"Codigo",codigo)
            if not dato:
                raise ValueError(f"Fila {i}. Indique el servicio exacto del catálogo. Recibido {codigo!r}.")
            f["codigo"]=dato["Nombre"].upper()
            f["revisar"]=i in revisar or f.get("ajuste_um") == "global"
            filas.append(f)
        ajustes = sorted({f"{f['um_origen']} → {f['um']}" for f in filas if f.get("um_origen")})
        if ajustes:
            avisos.append("Unidades adaptadas al catálogo del ERP: " + ", ".join(ajustes))
        datos=dict(cab=cab,cliente=cliente,area=destino,filas=filas,
                   avisos=avisos,esperado=control["calculado"])
        if ficha:
            from .cotejo import comparar
            datos["cotejo"]=comparar({"partidas":filas},*ficha)
            avisos.append(f"Ficha de referencia con {len(ficha[1])} partidas y {ficha[0]['CostoIndirecto']} % de gastos generales. Revisar el cotejo en el informe.")
        return datos

    def rellenar(self, datos):
        pagina=self.contexto.new_page()
        try:
            pagina.goto(ORIGEN+NUEVO,wait_until="load",timeout=45000)
            if pagina.url!=ORIGEN+NUEVO:
                raise ValueError("El ERP no abrió una cotización nueva.")
            pagina.wait_for_function("() => !!window.nuevo && !!window.jQuery && jQuery.isReady",timeout=10000)
            fuente=Path(__file__).with_name("formulario.js").read_text(encoding="utf-8")
            resultado=pagina.evaluate(fuente,datos)
            return pagina,resultado
        except Exception:
            pagina.close()
            raise

    @staticmethod
    def verificar_signos(pagina, filas):
        """Solo para la prueba sin ventana. Seleccionar no envía el detalle al servidor."""
        casos=[(i," ".join(f["descripcion"].split())) for i,f in enumerate(filas)
               if any(c in f["descripcion"] for c in ('"', "'", "&", "°", "Ø"))]
        return pagina.evaluate("""casos => {
          const filas=document.querySelectorAll('#tblDetalle tbody tr');
          for(const [i,esperado] of casos){
            const fila=filas[i];
            fila.querySelector('span.seleccionar').click();
            const campo=document.querySelector('#tblOtro tbody input.descripcion');
            const detalle=nuevo.Detalles.find(d=>d.id===fila.id);
            if (!campo || campo.value!==esperado || detalle.otros[0].descripcion!==esperado)
              throw Error('Texto incompleto en Otros, fila '+(i+1));
          }
          return casos.length;
        }""",casos)

