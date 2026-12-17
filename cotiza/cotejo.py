"""Compara una ficha de referencia con el archivo sin mezclar versiones."""
from datetime import datetime
from decimal import Decimal
from difflib import SequenceMatcher
import re
import unicodedata

from lxml import html


def _normal(t):
    return re.sub('[^A-Z0-9]', '', unicodedata.normalize("NFKD", t.upper()))


def leer_ficha(texto, codigo, ruc):
    arbol=html.fromstring(texto)
    if not codigo or not ruc or not arbol.xpath("//input[@value=$codigo]",codigo=codigo):
        raise ValueError("No coincide el código de la cotización de referencia.")
    if arbol.get_element_by_id("Cliente").value.split("/")[0].strip()!=ruc:
        raise ValueError("El RUC de la cotización de referencia es diferente.")
    datos={k:arbol.get_element_by_id(k).value for k in
           ("Fecha","Validez","TiempoEntrega","CostoIndirecto","Utilidad","Descuento")}
    datos.update({k:arbol.get_element_by_id(k).text_content().strip()
                  for k in ("SubTotal","TotalAfecto")})
    filas=[]
    for tr in arbol.xpath('//table[@id="tblDetalle"]/tbody/tr'):
        valores={clase: " ".join((e.value or "").split())
                 for e in tr.xpath(".//input|.//textarea") for clase in e.classes}
        filas.append(dict(agrupador=valores["agrupador"], descripcion=valores["descripcion"],
                          um=valores["unidadmedida"], cantidad=valores["cantidad"],
                          codigo=valores["codigo"],precio=tr.attrib["data-precio"]))
    return datos,filas


def comparar(doc,datos,original):
    """Alinear por orden, metrado y precio en lugar de asumir que la fila N es la misma."""
    partidas=doc["partidas"]
    def claves(lista):
        return [(Decimal(f["cantidad"]),Decimal(f["precio"])) for f in lista]
    secuencia=SequenceMatcher(None,claves(original),claves(partidas),autojunk=False)
    filas=[]
    grupos=0
    iguales=0
    for tipo,i,fin,j,tope in secuencia.get_opcodes():
        if tipo=="equal":
            for x,y in zip(range(i,fin),range(j,tope)):
                a,b=original[x],partidas[y]
                cambios=[]
                for campo,nombre in (("agrupador","Grupo"),("descripcion","Descripción"),("um","UM"),("codigo","Código")):
                    if campo=="codigo" and not b.get(campo):
                        continue
                    if _normal(a[campo])!=_normal(b[campo]):
                        cambios.append(nombre)
                if "Grupo" not in cambios:
                    grupos+=1
                iguales+=1
                filas.append((x+1,a,b,", ".join(cambios) or "Coincide"))
        else:
            for x in range(i,fin):
                filas.append((x+1,original[x],None,"Sin par en el archivo"))
            # El resto del documento puede no haberse digitado todavía.
            if fin<len(original):
                for y in range(j,tope):
                    filas.append((None,None,partidas[y],"Sin par en la ficha"))
    return dict(datos=datos,filas=filas,coinciden=iguales,grupos=grupos,
                cantidad=len(original),consulta=datetime.now().strftime("%d/%m/%Y %H:%M"))

