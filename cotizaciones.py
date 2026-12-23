"""Punto de entrada para Windows. El modo predeterminado no accede a la red."""
from pathlib import Path
import argparse
import getpass
import os
import re
import sys
import time

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ/".deps"))
from cotiza.control import leer, validar, cambio, usar_m2
from cotiza.libros import FORMATOS


def archivos(entradas):
    repetidos=set()
    for nombre in entradas or [RAIZ]:
        p = Path(nombre).resolve()
        for ruta in sorted(p.iterdir()) if p.is_dir() else [p]:
            if ruta.name.startswith("~$") or ruta in repetidos:
                continue
            if ruta.suffix.lower() not in FORMATOS | {".pdf"}:
                if ruta==p:
                    raise ValueError(f"No se reconoce el formato de {ruta.name}")
                continue
            if not ruta.is_file():
                raise FileNotFoundError(ruta)
            repetidos.add(ruta)
            yield ruta


def _normalizar_codigo_erp(valor: str) -> str:
    limpio = valor.strip().upper()
    if not limpio:
        return ""
    if re.fullmatch(r"\d{1,6}", limpio):
        return f"CS-001-{int(limpio):06d}"
    coincidencia = re.fullmatch(r"CS-(\d+)-(\d{1,6})", limpio)
    if coincidencia:
        return f"CS-{coincidencia[1]}-{int(coincidencia[2]):06d}"
    return limpio


def procesar(op):
    from cotiza.informe import guardar_informe
    lotes=[]
    errores=0
    lista=list(archivos(op.archivos))
    if not lista:
        raise ValueError("Coloca el PDF o Excel en la carpeta del programa o arrástralo sobre Revisar.cmd.")
    for ruta in lista:
        try:
            print(f"Leyendo {ruta.name}…",flush=True)
            doc=leer(ruta,op.hoja)
            if op.m_como_m2:
                print(f"  Partidas ajustadas de M a M2: {usar_m2(doc)}.")
            cab=doc["cabecera"]
            if getattr(op, "codigo", ""):
                cab["codigo"]=_normalizar_codigo_erp(op.codigo)
            if getattr(op, "modo", "crear") == "crear":
                if getattr(op, "solicitante", ""):
                    cab["solicitante"]=op.solicitante.strip()
                if getattr(op, "pago", ""):
                    cab["pago"]=op.pago.strip()
                if getattr(op, "gastos", ""):
                    cab["gastos"]=op.gastos.strip().replace(",", ".")
                if getattr(op, "utilidad", ""):
                    cab["utilidad"]=op.utilidad.strip().replace(",", ".")
            if op.area and not cab.get("area"):
                cab["area"]=op.area
            if op.servicio:
                for f in doc["partidas"]:
                    if not f.get("codigo"):
                        f["codigo"]=op.servicio
            if op.tc:
                cab["moneda"]="DOLARES_AMERICANOS"
                cab["valor_cambio"]=f"{cambio(op.tc, op.decima):.3f}"
                doc["avisos"].append(f"Tipo de cambio ingresado {op.tc}. Aplicado {cab['valor_cambio']} soles por dólar.")
            control=validar(doc)
            if getattr(op, "abrir_erp", False):
                from cotiza.destino import abrir
                abrir(doc, op.modo, op.servicio, op.navegador)
                continue
            carpeta=RAIZ/"Revision"
            carpeta.mkdir(exist_ok=True)
            salida=carpeta/(ruta.name+".html")
            if any(salida==otro[2] for otro in lotes):
                raise ValueError("Ya existe un archivo con este nombre en el lote. Diferencia los nombres.")
            guardar_informe(doc,control,salida)
            lotes.append((doc,control,salida))
            moneda = "US$" if cab.get("moneda_origen")=="USD" else "S/"
            print(f"  {len(doc['partidas'])} partidas. Parciales del archivo {moneda} {control['parciales']}.")
            print(f"  Base calculada {moneda} {control['calculado']['subtotal']}. Oferta sin IGV {moneda} {control['calculado']['total']}.")
            print(f"  {len(control['diferencias'])} diferencias de línea. Informe {salida}",flush=True)
            if op.ver and not op.erp and not op.interactivo:
                os.startfile(salida)
        except Exception as exc:
            print(f"  NO PROCESADO. {exc}",file=sys.stderr,flush=True)
            errores+=1
    return lotes,errores


def mostrar_erp(op,lotes):
    from playwright.sync_api import sync_playwright
    from cotiza.erp import Sesion
    from cotiza.informe import guardar_informe
    usuario=op.usuario or input("Usuario del ERP: ").strip()
    clave=getpass.getpass("Clave temporal del ERP: ")
    if not usuario or not clave:
        raise ValueError("Falta el usuario o la contraseña.")
    fallos=0
    with sync_playwright() as motor:
        navegador=motor.chromium.launch(channel=op.navegador,headless=op.comprobar,
                                        args=["--start-maximized"])
        try:
            sesion=Sesion(navegador,usuario,clave)
            del clave
            for doc,control,salida in lotes:
                try:
                    datos=sesion.preparar(doc,op.servicio,op.area,cotejar=op.cotejar)
                    control["cotejo"]=datos.pop("cotejo",None)
                    if control["cotejo"]:
                        cotejo=control["cotejo"]
                        print(f"Referencia con {cotejo['cantidad']} filas. {cotejo['coinciden']} pares por cantidad y precio, {cotejo['grupos']} con igual agrupador.")
                    print("Catálogos verificados.",flush=True)
                    pestana,resultado=sesion.rellenar(datos)
                    if op.comprobar:
                        resultado["signosVerificados"]=sesion.verificar_signos(pestana,datos["filas"])
                    control["erp"]=resultado.pop("parciales")
                    print("FORMULARIO VERIFICADO. Guardado bloqueado.",flush=True)
                    for k,v in resultado.items():
                        print(f"  {k} = {v}",flush=True)
                    control["avisos"]=list(dict.fromkeys(resultado["avisos"]))
                    guardar_informe(doc,control,salida)
                    if op.comprobar:
                        pestana.close()
                except Exception as exc:
                    print(f"No se pudo completar {salida.stem}. {exc}",file=sys.stderr,flush=True)
                    fallos+=1
            if sesion.contexto.pages and not op.comprobar:
                print("Revisa en el navegador. Cierra las pestañas para descartar la precarga.",flush=True)
                # Mantener vivo el controlador y el bloqueo de escritura hasta cerrar el navegador.
                while navegador.is_connected() and sesion.contexto.pages:
                    try:
                        sesion.contexto.pages[0].wait_for_timeout(800)
                    except Exception:
                        if not navegador.is_connected() or not sesion.contexto.pages:
                            break
                        time.sleep(.2)
        finally:
            if navegador.is_connected():
                navegador.close()
    return fallos


def main():
    p=argparse.ArgumentParser(description="Cotejar PDF y Excel y precargar el ERP sin guardar.")
    p.add_argument("archivos",nargs="*",help="Archivos o carpetas. Por defecto la raíz del proyecto.")
    p.add_argument("--hoja",help="Hoja de Excel cuando varias contienen tablas.")
    p.add_argument("--modo",choices=["crear","completar"],default="crear",help="Modo de carga hacia el ERP.")
    p.add_argument("--codigo",default="",help="Código ERP objetivo (ej. 005631 o CS-001-005631).")
    p.add_argument("--solicitante",default="",help="Solicitante opcional para la cabecera.")
    p.add_argument("--pago",default="",help="Condición de pago opcional para la cabecera.")
    p.add_argument("--gastos",default="",help="Porcentaje opcional de gastos generales.")
    p.add_argument("--utilidad",default="",help="Porcentaje opcional de utilidad.")
    p.add_argument("--m-como-m2",action="store_true",help="Cambiar solo la UM exacta M a M2, sin modificar los metrados.")
    p.add_argument("--servicio",default="",help="Servicio del catálogo cuando falta en el archivo.")
    p.add_argument("--area",default="",help="Área cuando falta en el archivo.")
    p.add_argument("--tc",help="Tipo de cambio de referencia en soles por dólar.")
    p.add_argument("--decima",action="store_true",help="Redondear el TC hacia arriba a la décima.")
    p.add_argument("--usuario",help="Login del ERP. La clave siempre se solicita sin eco.")
    p.add_argument("--erp",action="store_true",help="Abrir una revisión temporal en el ERP.")
    p.add_argument("--abrir-erp",action="store_true",help="Preparar el formulario interactivo del ERP.")
    p.add_argument("--cotejar",action="store_true",help="Comparar al precargar con la ficha original del mismo código y RUC.")
    p.add_argument("--comprobar",action="store_true",help="Verificar la precarga y cerrar el navegador.")
    p.add_argument("--ver",action="store_true",help="Abrir el informe local al acabar.")
    p.add_argument("--interactivo",action="store_true",help="Elegir en consola si se desea precargar.")
    p.add_argument("--navegador",choices=["chrome","msedge"],default="chrome")
    op=p.parse_args()
    if op.abrir_erp and (len(op.archivos)!=1 or not Path(op.archivos[0]).is_file()
                         or op.erp or op.interactivo or op.comprobar or op.ver):
        p.error("Elige un archivo para el ERP.")
    if op.interactivo and not op.tc:
        print("Deja en blanco para conservar la moneda de cada documento.")
        op.tc=input("Tipo de cambio opcional para mostrar también dólares (ej. 3.60): ").strip()
        if op.tc:
            op.decima=input("¿Redondear hacia arriba a la décima? [s/N] ").strip().lower()=="s"
    if op.decima and not op.tc:
        p.error("--decima requiere --tc")
    lotes,fallos=procesar(op)
    if lotes and op.interactivo:
        if len(lotes)==1:
            os.startfile(lotes[0][2])
        else:
            os.startfile(RAIZ/"Revision")
        op.erp=input("¿Precargar los informes válidos en el ERP sin guardar? [s/N] ").strip().lower()=="s"
        if op.erp:
            if any(not d["cabecera"].get("area") for d,_,_ in lotes):
                op.area=input("Área para documentos sin área: ").strip()
            if any(not f.get("codigo") for d,_,_ in lotes for f in d["partidas"]):
                op.servicio=input("Servicio para partidas sin código: ").strip()
    if lotes and (op.erp or op.comprobar):
        if op.interactivo and not op.cotejar and any(d['cabecera'].get('codigo') and d['cabecera'].get('ruc') for d,_,_ in lotes):
            op.cotejar=input("¿Comparar con la ficha guardada del mismo código y RUC? [s/N] ").strip().lower()=="s"
        fallos+=mostrar_erp(op,lotes)
    return 1 if fallos else 0


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Cancelado.")
        raise SystemExit(130)
    except Exception as exc:
        print(f"No se completó el proceso. {exc}",file=sys.stderr)
        raise SystemExit(1)

