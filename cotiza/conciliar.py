"""Conciliación por contenido, con una única decisión por partida distinta."""
from decimal import Decimal


def texto(valor):
    return " ".join(str(valor or "").upper().split())


def firma(fila):
    return (texto(fila["descripcion"]), texto(fila["agrupador"]), texto(fila["um"]),
            Decimal(fila["cantidad"]), Decimal(fila["precio"]))


def partidas_erp(modelo):
    return [
        dict(descripcion=d["descripcion"], agrupador=d["agrupador"], um=d["unidadMedida"],
             cantidad=d["cantidad"], precio=o["precio"], codigo=d["codigo"])
        for d, o in zip(modelo["detalles"], modelo["otros"], strict=True)
    ]


def comparar(lineas, modelo):
    """Asignar cada partida una vez. Priorizar coincidencias aun si las filas se movieron."""
    erp = partidas_erp(modelo)
    archivo = [dict(descripcion=f["descripcion"], agrupador=f.get("agrupador",""), um=f["um"],
                    cantidad=f["cantidad"], precio=f["precio"], codigo=f.get("codigo",""))
               for f in lineas]
    disponibles = dict.fromkeys(range(len(erp)))
    pendientes = dict.fromkeys(range(len(archivo)))
    exactas = {}
    for j, fila in enumerate(erp):
        exactas.setdefault(firma(fila), []).append(j)
    # Un servicio explícito tiene prioridad ante partidas repetidas sin servicio en el archivo.
    for i in sorted(pendientes, key=lambda n: not archivo[n]["codigo"]):
        f = archivo[i]
        candidatos = exactas.get(firma(f), ())
        for j in candidatos:
            if j in disponibles and (not f["codigo"] or texto(f["codigo"]) == texto(erp[j]["codigo"])):
                del disponibles[j], pendientes[i]
                break

    # Proponer pares para revisión. Ningún emparejamiento aproximado reemplaza datos por sí solo.
    pares = {}
    for campos in (("descripcion", "agrupador"), ("descripcion",)):
        indice = {}
        for j in reversed(disponibles):
            clave = tuple(texto(erp[j][k]) for k in campos)
            indice.setdefault(clave, []).append(j)
        for i in list(pendientes):
            clave = tuple(texto(archivo[i][k]) for k in campos)
            if indice.get(clave):
                j = indice[clave].pop()
                pares[i] = j
                del disponibles[j], pendientes[i]
    for i in list(pendientes):
        if i in disponibles:
            pares[i] = i
            del disponibles[i], pendientes[i]
    for i, j in list(zip(pendientes, disponibles)):
        pares[i] = j
        del disponibles[j], pendientes[i]
    diferencias = [
        dict(sourceIndex=i, targetIndex=j, source=archivo[i], target=erp[j], item=str(lineas[i].get("item", "")))
        for i, j in sorted(pares.items())
    ]
    return diferencias, list(pendientes)
