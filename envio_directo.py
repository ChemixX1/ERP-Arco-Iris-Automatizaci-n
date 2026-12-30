"""Puente JSON del proceso principal de Electron. Vista previa y envío son operaciones distintas."""
from pathlib import Path
import json
import re
import sys
import time
from uuid import NAMESPACE_OID, uuid5
from decimal import Decimal, InvalidOperation

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / ".deps")]
from cotiza.control import leer, cambio, criterio_fecha
from cotiza.conciliar import partidas_erp
from cotiza.erp import texto_busqueda
from cotiza.excel import FechaDocumental, HojaPendiente
from conexion_erp import CARPETA, EDITAR, conectar
from importes_erp import completar_importes, leer_ficha
from modelo_erp import (OpcionesPendientes, RevisionPendiente, validar_origen, preparar_validado,
                        serializar, leer_actual, huella, clave, normal, importe, mismo_importe)


def etapa(nombre):
    print("QT_STAGE:" + nombre, file=sys.stderr, flush=True)


def leer_origen(ruta, op):
    etapa("read")
    doc=leer(ruta, op.get("sheet") or None, moneda_origen=op.get("currency"), tasa=op.get("rate"),
             criterio_fecha=criterio_fecha(op), crear=op["mode"]=="crear")
    etapa("structure")
    cab=doc["cabecera"]
    if op.get("rate") and op.get("currency") is None:
        cab.update(moneda="DOLARES_AMERICANOS",valor_cambio=str(cambio(op["rate"],op.get("roundRate"))))
    if op["mode"]=="crear":
        if not (cab.get("descripcion") or "").strip():
            asunto = (cab.get("servicio") or op.get("subject") or "").strip()
            if asunto:
                cab["descripcion"] = asunto
        for a,b in (("requester","solicitante"),("paymentCondition","pago"),
                    ("overheadPct","gastos"),("profitPct","utilidad")):
            if op.get(a):
                cab[b]=op[a].replace(",",".") if b in ("gastos","utilidad") else op[a]
    etapa("validate")
    return validar_origen(doc, op)


def coincide_texto(enviado, guardado):
    origen, actual = normal(enviado), normal(guardado)
    if origen == actual:
        return True
    # El ERP puede recortar un texto largo. Si lo guardado es el inicio de lo enviado, la subida sí quedó.
    return len(actual) >= 40 and origen.startswith(actual)


def coincide_fecha(enviado, guardado):
    def solo_dia(valor):
        hallado = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", str(valor or ""))
        if not hallado:
            return normal(valor)
        dia, mes, anio = hallado.groups()
        return f"{int(dia):02d}/{int(mes):02d}/{anio}"
    return solo_dia(enviado) == solo_dia(guardado)


def verificar(s,codigo,modelo):
    reg,html=s.ficha(codigo)
    actual=leer_actual(reg,html)
    if len(actual["detalles"])!=len(modelo["detalles"]):
        return False
    for k in ("clienteId","areaId","tipoDocumento","condicionPago","tipoCambio",
              "nroSolicitudPedido","nroPeticionOferta"):
        if normal(modelo.get(k))!=normal(actual.get(k)):
            return False
    if not coincide_fecha(modelo.get("fecha"), actual.get("fecha")):
        return False
    for k in ("descripcion","observacion","solicitante","garantia"):
        if not coincide_texto(modelo.get(k), actual.get(k)):
            return False
    for k in ("costoIndirecto","utilidad","descuento","valorCambio"):
        if not mismo_importe(modelo.get(k), actual.get(k)):
            return False
    for esperado,real,otro,costo in zip(modelo["detalles"],actual["detalles"],modelo["otros"],actual["otros"],strict=True):
        if any(normal(esperado[k])!=normal(real[k]) for k in ("codigo","unidadMedida")):
            return False
        if not coincide_texto(esperado["agrupador"], real["agrupador"]) or not coincide_texto(esperado["descripcion"], real["descripcion"]):
            return False
        if (Decimal(esperado["cantidad"])!=Decimal(real["cantidad"]) or
                not mismo_importe(otro["precio"], costo["precio"]) or
                not coincide_texto(otro["descripcion"], costo["descripcion"])):
            return False
    return True


def buscar_iguales(s, m, ruc):
    asunto=m["descripcion"][:70]
    filtro=texto_busqueda(asunto)
    # Un filtro recortado abarca más fichas del cliente. La obra completa se compara abajo.
    return [r for r in s.listado(ruc=ruc,asunto=filtro,limite=100 if filtro==asunto.strip() else 1000)
            if str(r["Cliente"]["NroDocumento"])==str(ruc)
            and clave(r["Descripcion"])==clave(m["descripcion"]) and r["Estado"]!="ANULADO"]


def leer_registro(registro):
    try:
        datos=json.loads(registro.read_text(encoding="utf8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    return datos if isinstance(datos, dict) else {}


def enviar(s,plan,op,carpeta):
    vista,erp,archivo,ruc=plan
    if op.get("token")!=vista["token"] or op.get("rates") not in ("erp","file"):
        raise ValueError("La ficha o el archivo cambió. Vuelve a preparar el envío.")
    m=archivo if op["rates"]=="file" else erp
    codigo=vista["code"]
    if vista["previous"]==vista["count"] and not vista.get("removed"):
        raise ValueError("Todas las partidas ya están registradas.")
    if codigo:
        if huella(leer_actual(*s.ficha(codigo)))!=vista["original"]:
            raise ValueError("La ficha cambió durante la revisión. Actualízala.")
    elif buscar_iguales(s,m,ruc):
        raise ValueError("Ya existe una cotización de este cliente y obra. Comprueba su código.")
    cuerpo=serializar(m)
    carpeta.mkdir(parents=True, exist_ok=True)
    # El registro evita dos POST a la vez. Otra subida del mismo PDF reemplaza la ficha
    # si el ERP todavía no tiene ese contenido; si ya lo tiene, se confirma sin repetir.
    llave=huella([codigo,ruc,clave(m["descripcion"]),vista["original"]])
    registro=carpeta/(llave+".json")
    if registro.exists():
        destino=str(leer_registro(registro).get("codigo") or codigo or "")
        if destino:
            try:
                ya_esta=verificar(s,destino,m)
            except Exception as exc:
                raise ValueError("Ya hay un envío registrado o pendiente de verificar. Revisa la ficha en el ERP.") from exc
            if ya_esta:
                registro.write_text(json.dumps({"estado":"verificado","codigo":destino}),encoding="utf8")
                return dict(code=destino,count=vista["count"],total=importe(m),verified=True,lines=partidas_erp(m))
            if not m.get("id"):
                codigo=destino
                m["id"]=leer_actual(*s.ficha(codigo))["id"]
                cuerpo=serializar(m)
        registro.unlink(missing_ok=True)
    try:
        with registro.open("x",encoding="utf8") as salida:
            json.dump({"estado":"pendiente","codigo":codigo},salida)
    except FileExistsError as exc:
        raise ValueError("Ya hay un envío registrado o pendiente de verificar. Revisa la ficha en el ERP.") from exc
    try:
        etapa("send")
        s.guardar(m,cuerpo)
        if not codigo:
            iguales=buscar_iguales(s,m,ruc)
            if len(iguales)!=1:
                raise ValueError()
            codigo=iguales[0]["Codigo"]
        confirmado = False
        for intento in range(5):
            if intento:
                time.sleep(0.7)
            try:
                if verificar(s,codigo,m):
                    confirmado = True
                    break
            except Exception:
                if intento == 4:
                    raise
        if not confirmado:
            raise ValueError()
        registro.write_text(json.dumps({"estado":"verificado","codigo":codigo}),encoding="utf8")
    except Exception as exc:
        raise ValueError("Envío sin confirmar. Revisa la ficha en el ERP antes de reintentar.") from exc
    return dict(code=codigo,count=vista["count"],total=importe(m),verified=True,lines=partidas_erp(m))


def detalle_historial(s, codigo, incluir_partidas):
    # Una lectura puntual no debe descargar ni reemplazar la caché del tablero anual.
    filas = [f for f in s.listado(codigo=codigo) if f["Codigo"] == codigo]
    if len(filas) != 1:
        return filas, [{} for _ in filas]
    fila = filas[0]
    pagina = s._consulta(EDITAR + "/" + str(int(fila["Id"])))
    extra = leer_ficha(pagina, fila)
    if incluir_partidas and fila["Estado"] == "EMITIDO":
        try:
            extra["lines"] = partidas_erp(leer_actual(fila, pagina))
        except (ValueError, KeyError, InvalidOperation):
            # No inventar partidas si la ficha incluye desgloses no compatibles.
            pass
    return filas, [extra]


def contexto_servicio(doc, servicios):
    """Solo la obra y los capítulos de la primera hoja, sin enviar el libro ni las partidas."""
    cab = doc["cabecera"]

    def limpiar(texto, largo):
        valor = " ".join((texto or "").split())
        for campo in ("cliente", "solicitante", "comprador", "ruc"):
            dato = " ".join(str(cab.get(campo) or "").split())
            if len(dato) >= 4:
                valor = re.sub(re.escape(dato), " ", valor, flags=re.I)
        valor = re.sub(r"(?i)https?://\S+|\S+@\S+|\b\d{8,}\b|(?:S/\.?|US\$|\$)\s*[\d.,]+", " ", valor)
        return " ".join(valor.split())[:largo]

    obra = limpiar(cab.get("descripcion"), 500)
    grupos = []
    for fila in doc["partidas"]:
        grupo = limpiar(fila.get("agrupador"), 100)
        if grupo and grupo != obra and grupo not in grupos:
            grupos.append(grupo)
            if len(grupos) == 8:
                break
    return dict(obra=obra, grupos=grupos, servicios=servicios)


def ejecutar(datos, sesion=None):
    accion=datos["action"]
    if accion == "history":
        s = sesion or conectar(datos.get("access"))
        inicio = datos.get("scope") != "recent"
        if inicio and datos.get("code"):
            filas, extras = detalle_historial(s, datos["code"], datos.get("includeLines"))
        else:
            filas = s.historial_inicio() if inicio else s.listado(limite=50)
            extras = completar_importes(s, filas) if inicio else [{}] * len(filas)
        # La clave se mantiene entre lecturas aunque cambie el orden de los clientes.
        registros = []
        for fila, extra in zip(filas, extras):
            cliente = fila.get("Cliente") or {}
            nombre = (cliente.get("Nombre") or "").strip()
            clave_cliente = cliente.get("NroDocumento") or nombre.upper()
            grupo = uuid5(NAMESPACE_OID, str(clave_cliente)).hex if clave_cliente else None
            registros.append(dict(code=fila["Codigo"], state=fila["Estado"], date=fila["FechaRegistro"],
                                  client=nombre or "Sin cliente", clientKey=grupo,
                                  subject=" ".join((fila.get("Descripcion") or "").split()), **extra))
        return registros
    if accion not in ("preview","send"):
        raise ValueError("Acción de cotizaciones no válida.")
    op=datos["options"]
    if op.get("mode") not in ("crear","completar"):
        raise ValueError("Selecciona el modo de la cotización.")
    try:
        doc=leer_origen(Path(datos["source"]),op)
    except FechaDocumental as pendiente:
        if accion == "preview":
            return {"dateHint": pendiente.etiquetas}
        raise
    except HojaPendiente as pendiente:
        if accion=="preview":
            return {"required":dict(needsRate=False,services=[],sheets=pendiente.hojas)}
        raise
    cab=doc["cabecera"]
    # Crear pide el tipo de cambio en cuanto el archivo resulta estar en dólares.
    if (accion=="preview" and op.get("mode")=="crear" and cab.get("moneda_origen")=="USD"
            and not cab.get("valor_cambio")):
        return {"required":dict(needsRate=True,services=[],currency="USD")}
    # A partir de aquí los errores son del ERP. Electron no debe intentar reparar el Excel.
    etapa("erp")
    s=sesion or conectar(datos.get("access"))
    try:
        plan=preparar_validado(s,doc,op)
    except RevisionPendiente as pendientes:
        if accion=="preview":
            return {"review":pendientes.datos}
        raise
    except OpcionesPendientes as faltan:
        if accion=="preview":
            if (op["mode"] == "crear" and "hoja" in doc and faltan.datos["services"]
                    and not faltan.datos["needsRate"]):
                return {"serviceHint": contexto_servicio(doc, faltan.datos["services"])}
            return {"required":faltan.datos}
        raise
    if accion=="preview":
        return plan[0]
    return enviar(s,plan,op,CARPETA/"envios")


if __name__=="__main__":
    try:
        resultado=ejecutar(json.load(sys.stdin))
        print(json.dumps({"data":resultado},ensure_ascii=False))
    except Exception as exc:
        if isinstance(exc, (OSError,TimeoutError)):
            mensaje="No se pudo acceder al archivo o al ERP. Revisa la red de la empresa."
        elif isinstance(exc, ValueError) and not isinstance(exc,json.JSONDecodeError):
            mensaje=str(exc).splitlines()[0][:300] if str(exc) else "La ficha no es válida."
        else:
            mensaje="No se reconoció la respuesta del ERP. Comprueba la ficha."
        print(json.dumps({"error":mensaje},ensure_ascii=False))
