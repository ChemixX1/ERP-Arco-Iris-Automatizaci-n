"""Puente JSON del proceso principal de Electron. Vista previa y envío son operaciones distintas."""
from pathlib import Path
import json
import sys
from uuid import NAMESPACE_OID, uuid5
from decimal import Decimal, InvalidOperation

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / ".deps")]
from cotiza.control import leer, cambio, criterio_fecha
from cotiza.conciliar import partidas_erp
from cotiza.excel import FechaDocumental, HojaPendiente
from conexion_erp import CARPETA, EDITAR, conectar, configurar
from importes_erp import completar_importes, leer_ficha
from modelo_erp import (OpcionesPendientes, RevisionPendiente, validar_origen, preparar_validado,
                        serializar, leer_actual, huella, clave, normal, importe)


def etapa(nombre):
    print("QT_STAGE:" + nombre, file=sys.stderr, flush=True)


def leer_origen(ruta, op):
    etapa("read")
    doc=leer(ruta, op.get("sheet") or None, moneda_origen=op.get("currency"), tasa=op.get("rate"),
             criterio_fecha=criterio_fecha(op))
    etapa("structure")
    cab=doc["cabecera"]
    if op.get("rate") and op.get("currency") is None:
        cab.update(moneda="DOLARES_AMERICANOS",valor_cambio=str(cambio(op["rate"],op.get("roundRate"))))
    if op["mode"]=="crear":
        if not (cab.get("descripcion") or "").strip() and op.get("subject", "").strip():
            cab["descripcion"] = op["subject"].strip()
        for a,b in (("requester","solicitante"),("paymentCondition","pago"),
                    ("overheadPct","gastos"),("profitPct","utilidad")):
            if op.get(a):
                cab[b]=op[a].replace(",",".") if b in ("gastos","utilidad") else op[a]
    etapa("validate")
    return validar_origen(doc, op)


def verificar(s,codigo,modelo):
    reg,html=s.ficha(codigo)
    actual=leer_actual(reg,html)
    if len(actual["detalles"])!=len(modelo["detalles"]):
        return False
    for k in ("clienteId","areaId","descripcion","fecha","tipoDocumento","condicionPago","tipoCambio",
              "observacion","solicitante","nroSolicitudPedido","nroPeticionOferta","garantia"):
        if normal(modelo[k])!=normal(actual[k]):
            return False
    for k in ("costoIndirecto","utilidad","descuento","valorCambio"):
        if Decimal(modelo[k] or 0)!=Decimal(actual[k] or 0):
            return False
    for esperado,real,otro,costo in zip(modelo["detalles"],actual["detalles"],modelo["otros"],actual["otros"],strict=True):
        if any(normal(esperado[k])!=normal(real[k]) for k in ("codigo","agrupador","descripcion","unidadMedida")):
            return False
        if (Decimal(esperado["cantidad"])!=Decimal(real["cantidad"]) or
                Decimal(otro["precio"])!=Decimal(costo["precio"]) or
                normal(otro["descripcion"])!=normal(costo["descripcion"])):
            return False
    return True


def buscar_iguales(s, m, ruc):
    return [r for r in s.listado(ruc=ruc,asunto=m["descripcion"][:70],limite=100)
            if str(r["Cliente"]["NroDocumento"])==str(ruc)
            and clave(r["Descripcion"])==clave(m["descripcion"]) and r["Estado"]!="ANULADO"]


def enviar(s,plan,op,carpeta):
    vista,erp,archivo,ruc=plan
    if op.get("token")!=vista["token"] or op.get("rates") not in ("erp","file"):
        raise ValueError("La ficha o el archivo cambió. Vuelve a preparar el envío.")
    m=archivo if op["rates"]=="file" else erp
    codigo=vista["code"]
    if vista["previous"]==vista["count"]:
        raise ValueError("Todas las partidas ya están registradas.")
    if codigo:
        if huella(leer_actual(*s.ficha(codigo)))!=vista["original"]:
            raise ValueError("La ficha cambió durante la revisión. Actualízala.")
    elif buscar_iguales(s,m,ruc):
        raise ValueError("Ya existe una cotización de este cliente y obra. Comprueba su código.")
    cuerpo=serializar(m)
    carpeta.mkdir(parents=True, exist_ok=True)
    # El bloqueo sobrevive a un corte de red. Nunca repetir un POST de resultado incierto.
    llave=huella([codigo,ruc,clave(m["descripcion"]),vista["original"]])
    registro=carpeta/(llave+".json")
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
        if not verificar(s,codigo,m):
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


def ejecutar(datos, sesion=None):
    accion=datos["action"]
    if accion == "configure":
        usuario, clave_acceso = datos.get("user"), datos.get("password")
        if not isinstance(usuario, str) or not isinstance(clave_acceso, str) or not usuario.strip() or not clave_acceso:
            raise ValueError("Ingresa el usuario y la clave del ERP.")
        configurar(usuario.strip(), clave_acceso)
        return True
    if accion == "history":
        s = sesion or conectar()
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
    # A partir de aquí los errores son del ERP. Electron no debe intentar reparar el Excel.
    etapa("erp")
    s=sesion or conectar()
    try:
        plan=preparar_validado(s,doc,op)
    except RevisionPendiente as pendientes:
        if accion=="preview":
            return {"review":pendientes.datos}
        raise
    except OpcionesPendientes as faltan:
        if accion=="preview":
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
