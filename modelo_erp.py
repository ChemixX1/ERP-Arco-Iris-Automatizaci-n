"""Construcción y cotejo del formulario nativo, sin ejecutar scripts del ERP."""
from collections import Counter
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from hashlib import sha256
from html import unescape
from urllib.parse import urlencode
import json
import re
from datetime import date

from lxml import html
from cotiza.erp import normal, coincidir, NUEVO
from cotiza.control import redondear, validar
from cotiza.conciliar import comparar
from cotiza.destino import para_erp
from cotiza.unidades import UnidadesERP
from conexion_erp import EDITAR

CAMPOS = ("fecha estado sedeId areaId condicionPago validez descuento tipoDocumento clienteId "
          "descripcion observacion fechaInicio fechaFin porcentajeCondicionPago tamano costoIndirecto "
          "tiempoGarantia tiempoEntrega garantia nroSolicitudPedido nroPeticionOferta solicitante "
          "areaSolicitante compradorResponsable utilidad tipoCambio valorCambio").split()
TASAS = {"gastos":"costoIndirecto","utilidad":"utilidad","descuento":"descuento"}


def clave(s):
    return re.sub("[^A-Z0-9]", "", normal(s or ""))


def codigo(valor):
    limpio = valor.strip().upper()
    coincidencia = re.fullmatch(r"(?:CS-(\d+)-)?(\d{1,6})", limpio)
    if not coincidencia or not int(coincidencia[2]):
        raise ValueError("Revisa el código de la ficha ERP.")
    return f"CS-{coincidencia[1] or '001'}-{int(coincidencia[2]):06d}"


def huella(datos):
    return sha256(json.dumps(datos, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def valor(campo):
    dato = (campo.value or "").replace("\r\n","\n")
    return dato.removeprefix("\n") if campo.tag=="textarea" else dato


def cabecera(pagina, existente):
    arbol = html.fromstring(pagina)
    boton = arbol.get_element_by_id("btnGuardar",None)
    url = EDITAR if existente else NUEVO
    if boton is None or "disabled" in boton.attrib or not re.search(r'url:\s*["\']'+url+r'["\']',pagina):
        raise ValueError("La ficha no permite guardar o cambió el formulario del ERP.")
    m = {}
    for k in CAMPOS:
        el = arbol.get_element_by_id(k[0].upper()+k[1:],None)
        if el is None:
            if existente and k=="sedeId":
                m[k]=""
                continue
            raise ValueError("Cambió el formulario del ERP. Falta "+k+".")
        m[k]=valor(el)
    if m["estado"] != "EMITIDO":
        raise ValueError("El documento no es editable.")
    m.update(detalles=[],otros=[])
    return arbol,m


def mismo_importe(enviado, guardado):
    """El ERP puede devolver el mismo precio con otro redondeo o recorte decimal."""
    try:
        origen, actual = Decimal(str(enviado or 0)), Decimal(str(guardado or 0))
    except (InvalidOperation, ValueError):
        return False
    if origen == actual:
        return True
    for escala in (Decimal("0.01"), Decimal("0.001"), Decimal("0.0001")):
        if origen.quantize(escala, ROUND_HALF_UP) == actual or origen.quantize(escala, ROUND_DOWN) == actual:
            return True
        if actual.quantize(escala, ROUND_HALF_UP) == origen:
            return True
    return False


def _texto_erp(valor):
    return re.sub(r"\\(.)", r"\1", unescape(str(valor or "")))


def otros_guardados(pagina, numero):
    # Solo se admite la estructura conocida de un concepto en Otros por partida.
    # No evaluar JavaScript ni borrar cargos, materiales u otros desgloses.
    fragmento = re.search(r"\bDetalles\s*:\s*\[(.*?)\]\s*,\s*ObtenerModelo\s*:", pagina, re.S)
    if not fragmento:
        raise ValueError("El ERP no devolvió el detalle necesario para completar.")
    texto = fragmento[1]
    patron = re.compile(
        r"\{\s*id:\s*['\"][^'\"]+['\"]\s*,\s*"
        + "".join(k+r":\s*\[\s*\]\s*,\s*" for k in ("cargos","materiales","equipos","transportes","viaticos","seguros"))
        + r"otros:\s*\[\s*\{\s*item:\s*[01]\s*,\s*descripcion:\s*(?:"
        + r"`((?:\\.|[^`\\])*)`|'((?:\\.|[^'\\])*)'|\"((?:\\.|[^\"\\])*)\")"
        + r"\s*,\s*precio:\s*(\d+(?:\.\d+)?)\s*,?\s*\}\s*,?\s*\]\s*,\s*"
        + r"proveedores:\s*\[\s*\]\s*,?\s*\}\s*,?",re.S)
    encontrados = patron.findall(texto)
    if len(encontrados)!=numero or patron.sub("",texto).strip():
        raise ValueError("La ficha contiene desgloses que no se pueden sustituir al completar.")
    return [dict(orden=i, item=0, descripcion=_texto_erp(next((parte for parte in partes[:3] if parte), "")),
                 precio=partes[3])
            for i, partes in enumerate(encontrados)]


def leer_actual(reg,pagina):
    arbol,m=cabecera(pagina,True)
    ruc=str(reg["Cliente"]["NroDocumento"]).strip()
    m["id"]=arbol.get_element_by_id("Id").value
    if (str(reg["Id"])!=m["id"] or not arbol.xpath("//input[@value=$c]",c=reg["Codigo"]) or
            not ruc or arbol.get_element_by_id("Cliente").value.split("/")[0].strip()!=ruc):
        raise ValueError("No coinciden el código, el cliente y la ficha del ERP.")
    filas=arbol.xpath('//table[@id="tblDetalle"]/tbody/tr')
    m["otros"]=otros_guardados(pagina,len(filas))
    for i,tr in enumerate(filas):
        c={clase:valor(e) for e in tr.xpath(".//input|.//textarea") for clase in e.classes}
        m["detalles"].append(dict(orden=i,codigo=c["codigo"],descripcion=c["descripcion"],
            cantidad=c["cantidad"],unidadMedida=c["unidadmedida"],agrupador=c["agrupador"]))
        precio_fila = tr.attrib.get("data-precio")
        if precio_fila is not None and not mismo_importe(m["otros"][i]["precio"], precio_fila):
            raise ValueError("El precio guardado tiene un desglose diferente.")
    return m


def elegir(arbol,campo,nombre):
    opciones=arbol.get_element_by_id(campo).xpath(".//option")
    coincide=[op for op in opciones if clave(op.text_content())==clave(nombre)]
    if len(coincide)!=1:
        raise ValueError(f"Revisa {campo} en el ERP.")
    return coincide[0].get("value")


def cliente_para_crear(s, cab, empresa):
    # El selector manual es un criterio de búsqueda, no una sustitución de los datos del archivo.
    filtro = cab
    if empresa:
        filtro = {"ruc": empresa} if empresa.isdecimal() else {"cliente": empresa}
    cliente = s._cliente(filtro)
    if not cliente:
        raise ValueError("No hay una coincidencia única en el ERP. Indica la razón social exacta o el RUC de 11 dígitos.")
    if empresa:
        ruc = str(cab.get("ruc") or "").strip()
        nombre = normal(cab.get("cliente") or "")
        if ((ruc and ruc != str(cliente["nrodocumento"]).strip())
                or (nombre and nombre != normal(cliente["nombre"]))):
            raise ValueError("El cliente indicado no coincide con el archivo. Revisa la razón social y el RUC.")
    return cliente


def nuevo(s, cab, op, *, desde_excel=False):
    cliente = cliente_para_crear(s, cab, op.get("company", "").strip())
    arbol,m=cabecera(s._consulta(NUEVO),False)
    if desde_excel:
        area = s._area("Servicios Industriales", gerencia="Gerencia de Operaciones")
        if not area:
            raise ValueError("No se encontró un área única de Servicios Industriales en Gerencia de Operaciones del ERP.")
    else:
        area = s._area(op.get("area") or cab.get("area"))
    falta_asunto=not (cab.get("descripcion") or m.get("descripcion") or "").strip()
    if not area:
        areas=sorted({a["nombre"] for a in s._areas() if a.get("nombre")})
        if areas:
            raise OpcionesPendientes(False,[],areas, falta_asunto)
        raise ValueError("El catálogo del ERP no devolvió áreas disponibles.")
    if falta_asunto:
        raise OpcionesPendientes(False, [], asunto=True)
    m.update(clienteId=str(cliente["id"]),areaId=str(area["id"]),
             fecha=cab.get("fecha") or date.today().strftime("%d/%m/%Y"))
    for a,b in {"descripcion":"descripcion","observacion":"observacion","solicitante":"solicitante",
                "pedido":"nroSolicitudPedido","oferta":"nroPeticionOferta","fecha_inicio":"fechaInicio",
                "fecha_fin":"fechaFin","garantia":"garantia","comprador":"compradorResponsable",
                "area_solicitante":"areaSolicitante","validez":"validez","entrega":"tiempoEntrega",
                "garantia_meses":"tiempoGarantia",**TASAS}.items():
        if cab.get(a) not in (None,""):
            m[b]=str(cab[a])
    if not m["descripcion"].strip():
        raise ValueError("Falta la descripción de la obra.")
    if cab.get("pago"):
        pago=cab["pago"]
        dias=re.search(r"(\d+)\s*d[ií]as",pago,re.I)
        if dias and not re.search(r"letra|cheque|factura_7",pago,re.I):
            pago="CREDITO_"+dias[1]+"_DIAS"
        m["condicionPago"]=elegir(arbol,"CondicionPago",pago)
    for a,b in (("tipo_documento","tipoDocumento"),("sede","sedeId")):
        if cab.get(a):
            m[b]=elegir(arbol,b[0].upper()+b[1:],cab[a])
    if cab.get("moneda")=="DOLARES_AMERICANOS":
        m.update(tipoCambio="1",valorCambio=cab["valor_cambio"])
    return m,cliente["nombre"],cliente["nrodocumento"]


class RevisionPendiente(ValueError):
    def __init__(self, datos):
        self.datos = datos
        super().__init__("Revisa las diferencias antes de enviar las partidas.")


def serializar(modelo):
    campos=[]
    for k,v in modelo.items():
        if k in ("detalles","otros"):
            for i,f in enumerate(v):
                campos.extend((f"{k}[{i}][{nombre}]",dato) for nombre,dato in f.items())
        else:
            campos.append((k,v))
    return urlencode(campos)


def importe(m):
    base=sum(Decimal(d["cantidad"])*Decimal(o["precio"]) for d,o in zip(m["detalles"],m["otros"],strict=True))
    gg,u,ds=(Decimal(m[k] or "0") for k in TASAS.values())
    if any(n<0 or n>100 for n in (gg,u,ds)):
        raise ValueError("Revisa los porcentajes de la cotización.")
    total=base*(1+(gg+u)/100)*(1-ds/100)
    return str(total.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP))


class OpcionesPendientes(ValueError):
    """El archivo es legible y necesita datos adicionales antes de preparar el envío."""
    def __init__(self, tasa, servicios, areas=None, asunto=False, moneda=None):
        self.datos = dict(needsRate=tasa, services=servicios)
        if moneda:
            self.datos["currency"] = moneda
        if areas:
            self.datos["areas"] = areas
        if asunto:
            self.datos["needsSubject"] = True
        campos = [k for k, falta in (("tipo de cambio", tasa), ("servicio", servicios), ("área", areas),
                                     ("descripción de la obra", asunto)) if falta]
        super().__init__("Indica " + " y ".join(campos) + " en Opciones.")


def validar_origen(documento, op):
    cab = dict(documento["cabecera"])
    if op["mode"] == "completar":
        cab.pop("ruc", None)
    elif op.get("company", "").strip():
        empresa = op["company"].strip()
        if empresa.isdecimal() and not re.fullmatch(r"[0-9]{11}", empresa):
            raise ValueError("El RUC debe tener 11 dígitos.")
    elif op.get("ruc", "").strip():
        cab["ruc"] = op["ruc"].strip()
    documento = {**documento, "cabecera": cab}
    control = validar(documento)
    if op["mode"] == "crear" and "hoja" in documento:
        for campo, etiqueta in (("gastos", "gastos generales"), ("utilidad", "utilidad")):
            diferencia = abs(Decimal(control["desvios"].get(campo, "0")))
            if diferencia > Decimal("0.01"):
                raise ValueError(f"Los importes no cuadran. Revisa el porcentaje y el importe de {etiqueta} "
                                 f"en la hoja {documento['hoja']}. La diferencia es de {diferencia:.2f}.")
    if control["diferencias"] or any(abs(Decimal(v)) > Decimal("0.01") for v in control["desvios"].values()):
        raise ValueError("Los importes no cuadran con el archivo. Revisa la cotización.")
    return documento


def preparar(s,documento,op):
    return preparar_validado(s,validar_origen(documento,op),op)


def resumen_conversion(origen, convertidas, indices):
    """Solo el costo directo que se agrega o reemplaza, sin reconvertir partidas del ERP."""
    usd, pen = Decimal(0), Decimal(0)
    filas = []
    for i in indices:
        f, g = origen[i], convertidas[i]
        cantidad = Decimal(f["cantidad"])
        usd += cantidad * Decimal(f["precio"])
        pen += Decimal(g["cantidad"]) * Decimal(g["precio"])
        filas.append(dict(description=g["descripcion"], quantity=g["cantidad"],
                          sourceQuantity=f["cantidad"], sourceUnit=f["um"], unit=g["um"],
                          priceUsd=f["precio"], pricePen=g["precio"], subtotalPen=g["subtotal"]))
    return dict(usd=str(redondear(usd)), pen=str(redondear(pen)), lines=filas)


def buscar_servicio(catalogo, valor):
    if valor:
        return coincidir(catalogo, "Nombre", valor) or coincidir(catalogo, "Codigo", valor)


def servicio_del_excel(catalogo, cab, lineas):
    """Resuelve solo valores presentes en el documento y vigentes en el ERP."""
    codigo = cab.get("codigo_servicio")
    if codigo:
        return buscar_servicio(catalogo, codigo)

    def en_texto(valor):
        texto = " " + re.sub(r"[^A-Z0-9]+", " ", normal(valor)) + " "
        # Los presupuestos también usan «resane de pinturas» y «pintado de ...».
        texto = re.sub(r"\b(PINTURAS|PINTAD[OA]S?)\b", "PINTURA", texto)
        texto = re.sub(r"\bOBRA CIVIL\b", "OBRAS CIVILES", texto)
        return [r for r in catalogo if r.get("Nombre") and
                " " + normal(r["Nombre"]) + " " in texto]

    for campo in ("servicio", "descripcion"):
        valor = cab.get(campo)
        if not valor:
            continue
        exacto = buscar_servicio(catalogo, valor)
        if exacto:
            return exacto
        opciones = en_texto(valor)
        if opciones or campo == "servicio":
            return opciones[0] if len(opciones) == 1 else None

    # Un único servicio explícito en las partidas puede completar las filas vacías.
    codigos = [buscar_servicio(catalogo, f["codigo"]) for f in lineas if f.get("codigo")]
    if codigos:
        return codigos[0] if all(dato == codigos[0] for dato in codigos) else None
    for campo in ("agrupador", "descripcion"):
        opciones = en_texto(" / ".join({f[campo] for f in lineas if f.get(campo)}))
        if opciones:
            return opciones[0] if len(opciones) == 1 else None


def preparar_validado(s,documento,op):
    completar=op["mode"]=="completar"
    crear_excel = not completar and "hoja" in documento
    # La selección del operador manda. Las referencias del archivo solo son valores por defecto.
    original=documento["cabecera"]
    dest=""
    if completar:
        dest=codigo(op.get("erpCode","").strip() or str(original.get("codigo") or ""))
        reg,pagina=s.ficha(dest)
        m=leer_actual(reg,pagina)
        nombre=reg["Cliente"]["Nombre"]
        ruc=str(reg["Cliente"]["NroDocumento"])
        # Al completar se conserva la cabecera del ERP, incluido su cliente.
        if original.get("moneda_origen")=="USD" and not original.get("valor_cambio") and m["tipoCambio"]=="1":
            original["valor_cambio"]=m["valorCambio"]
    existentes=m["detalles"] if completar else []
    previas=len(existentes)
    usados={r["codigo"] for r in existentes if r["codigo"]}
    servicio=op.get("service","").strip() or (next(iter(usados)) if len(usados)==1 else "")

    moneda_archivo = "USD" if original.get("moneda_origen") == "USD" else "PEN"

    def pedir_servicio(catalogo, tasa=False):
        opciones=sorted({r["Nombre"].upper() for r in catalogo if r.get("Nombre")})
        if not opciones:
            raise ValueError("El catálogo del ERP no devolvió servicios disponibles.")
        raise OpcionesPendientes(tasa, opciones, moneda=moneda_archivo)

    if original.get("moneda_origen")=="USD" and not original.get("valor_cambio"):
        if not servicio and any(not f.get("codigo") for f in documento["partidas"][previas:]):
            pedir_servicio(s._datos(6),True)
        raise OpcionesPendientes(True, [], moneda="USD")

    unidades=UnidadesERP(s._datos(7))
    doc=para_erp(documento, unidades, cambiar_m=op.get("squareMeters", True))
    cab=doc["cabecera"]
    tipo_cambio = cab.get("valor_cambio") if original.get("moneda_origen") == "USD" else None
    if not completar:
        m,nombre,ruc=nuevo(s,cab,op,desde_excel=crear_excel)
    lineas=doc["partidas"]
    anterior=huella(m)
    diferencias,nuevas,sobrantes=comparar(lineas,m)
    reemplazar_todo=completar and op.get("strategy")=="replaceAll"
    reemplazos={}
    conservadas=0
    if diferencias:
        for par in diferencias:
            fuente = documento["partidas"][par["sourceIndex"]]
            if lineas[par["sourceIndex"]].get("ajuste_um"):
                par["original"] = dict(quantity=fuente["cantidad"], unit=fuente["um"])
        # No reutilizar decisiones si cambió la ficha, el orden o el contenido importado.
        llave=huella([dest,anterior,lineas,cab,documento["partidas"]])
        seleccion=op.get("resolution") or {}
        acciones=seleccion.get("choices",[])
        if (seleccion.get("key")!=llave or not isinstance(acciones,list) or
                len(acciones)!=len(diferencias) or any(a not in ("keep","replace","append") for a in acciones)):
            raise RevisionPendiente(dict(key=llave,code=dest,client=nombre,conflicts=diferencias,conversionRate=tipo_cambio,
                fileCurrency=moneda_archivo, matched=len(lineas)-len(diferencias)-len(nuevas),newCount=len(nuevas),
                extraCount=max(0,previas-len(lineas))))
        for par,accion in zip(diferencias,acciones,strict=True):
            i=par["sourceIndex"]
            if accion=="replace":
                reemplazos[i]=par["targetIndex"]
            elif accion=="append":
                nuevas.append(i)
            else:
                conservadas+=1

    catalogo=s._datos(6) if nuevas or reemplazos else []
    servicio_excel = None
    if crear_excel and any(not f.get("codigo") for f in lineas):
        servicio_excel = servicio_del_excel(catalogo, cab, lineas)
        if not servicio_excel and cab.get("codigo_servicio"):
            raise ValueError("El código de servicio de la cabecera no coincide con el catálogo del ERP.")
        if not servicio_excel and not servicio:
            # Solo proponer nombres que identifican una única entrada activa.
            nombres = [str(r.get("Nombre") or "").strip() for r in catalogo]
            repeticiones = Counter(map(normal, nombres))
            unicos = [nombre for nombre in nombres if nombre and repeticiones[normal(nombre)] == 1]
            if not unicos:
                raise ValueError("El catálogo del ERP no devolvió servicios con nombre único.")
            for i, fila in enumerate(lineas, 1):
                if fila.get("codigo") and not buscar_servicio(catalogo, fila["codigo"]):
                    raise ValueError(f"El servicio de la partida {i} no coincide con el catálogo del ERP. Revisa el código en el Excel.")
            raise OpcionesPendientes(False, sorted(unicos))

    cambios = sorted([*nuevas, *reemplazos])
    for i in cambios:
        f=lineas[i]
        j=reemplazos.get(i,len(m["detalles"]))
        previo=existentes[j]["codigo"] if i in reemplazos else ""
        codigo_fila = f.get("codigo") or previo
        if codigo_fila:
            dato = buscar_servicio(catalogo, codigo_fila)
            if not dato and not crear_excel and op.get("service"):
                dato = buscar_servicio(catalogo, op["service"].strip())
        else:
            dato = servicio_excel or buscar_servicio(catalogo, servicio)
        if not dato and crear_excel:
            if not catalogo:
                raise ValueError("El catálogo del ERP no devolvió servicios disponibles.")
            if f.get("codigo"):
                raise ValueError(f"El servicio de la partida {i+1} no coincide con el catálogo del ERP. Revisa el código en el Excel.")
            raise ValueError("El servicio seleccionado para la obra ya no está disponible en el ERP. Vuelve a preparar la cotización.")
        if not dato:
            pedir_servicio(catalogo)
        detalle=dict(orden=j,codigo=dato["Nombre"].upper(),descripcion=f["descripcion"],
                     cantidad=f["cantidad"],unidadMedida=f["um"],agrupador=f.get("agrupador",""))
        otro=dict(orden=j,item=0,descripcion=" ".join(f["descripcion"].split()),precio=f["precio"])
        if i in reemplazos:
            m["detalles"][j]=detalle
            m["otros"][j]=otro
        else:
            m["detalles"].append(detalle)
            m["otros"].append(otro)
    # Reemplazar todo deja solo las partidas del archivo. Las que sobran en el ERP se quitan.
    quitadas=0
    if reemplazar_todo and sobrantes:
        for j in sorted(sobrantes, reverse=True):
            del m["detalles"][j]
            del m["otros"][j]
        quitadas=len(sobrantes)
        for i,(detalle,otro) in enumerate(zip(m["detalles"],m["otros"],strict=True)):
            detalle["orden"]=i
            otro["orden"]=i
    if cambios:
        unidades.verificar(m["detalles"])
    archivo={**m}
    for a,b in TASAS.items():
        if cab.get(a) not in ("",None):
            archivo[b]=str(cab[a])
    def tasas(modelo):
        return [float(modelo[k] or 0) for k in TASAS.values()]
    # previous cuenta las partidas intactas. Una sustitución también requiere confirmación y envío.
    resumen=dict(code=dest,client=nombre,subject=m["descripcion"],previous=previas-len(reemplazos)-quitadas,
                 count=len(m["detalles"]),updated=len(reemplazos),kept=conservadas,removed=quitadas,
                 erpTotal=importe(m),fileTotal=importe(archivo),erpRates=tasas(m),fileRates=tasas(archivo),
                 payment=m["condicionPago"],areaId=m["areaId"],currency="S/",original=anterior,
                 conversionRate=tipo_cambio, fileCurrency=moneda_archivo)
    ajustes = []
    for i in cambios:
        fila, fuente = lineas[i], documento["partidas"][i]
        if fila.get("ajuste_um"):
            ajustes.append(dict(description=fila["descripcion"], kind=fila["ajuste_um"],
                                sourceQuantity=fuente["cantidad"], sourceUnit=fuente["um"],
                                quantity=fila["cantidad"], unit=fila["um"], price=fila["precio"]))
    if ajustes:
        resumen.update(unitChanges=ajustes, globalized=sum(a["kind"]=="global" for a in ajustes),
                       squareMeters=sum(a["kind"]=="m2" for a in ajustes))
    if tipo_cambio and cambios:
        resumen["conversion"] = resumen_conversion(documento["partidas"], lineas, cambios)
        if crear_excel and documento.get("tasa_documento"):
            resumen["documentRate"] = documento["tasa_documento"]
    resumen["token"]=huella([m,archivo,resumen])
    return resumen,m,archivo,ruc
