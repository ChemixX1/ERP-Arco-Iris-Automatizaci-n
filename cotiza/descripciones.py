"""Espaciado de las descripciones de servicio, sin sustituir signos ni unidades."""
import re


def ordenar_descripcion(texto):
    """Elimina cortes de impresión y conserva las viñetas explícitas del documento."""
    # Un final de línea en UC- / 02 o 3- / 1X120 es un corte de código.
    # Un guion precedido por un espacio en cambio es un separador del texto.
    unido = re.sub(r"(?<=\w)([-/])[ \t]*[\r\n]+[ \t]*(?=\w)", r"\1", texto)
    bloques = re.split(r"(?:\r\n?|\n)[ \t]*(?=[•▪●])", unido)
    lineas = []
    for bloque in bloques:
        linea = " ".join(bloque.split())
        if not linea:
            continue
        linea = re.sub(r" +(?=[,;:)\]}]|\.(?!\d))", "", linea)
        linea = re.sub(r"(?<=[(\[{]) +", "", linea)
        # 1,25 / 1,000.50 / C:A / 1:4 / F'C / EE.TT. se mantienen intactos.
        linea = re.sub(r"(?<!\d),(?=\w)|,(?=[^\W\d_])", ", ", linea)
        linea = re.sub(r"(?<=;)(?=\w)|(?<=[^\W\d_]{2}:)(?=\w)", " ", linea)
        lineas.append(linea)
    resultado = "\n".join(lineas)
    if "".join(texto.split()) != "".join(resultado.split()):
        raise ValueError("El formato cambiaría caracteres de la descripción.")
    return resultado


def preparar_descripciones(doc):
    cabecera = doc["cabecera"]
    if cabecera.get("descripcion"):
        cabecera["descripcion"] = ordenar_descripcion(cabecera["descripcion"]).replace("\n", " ")
    revisar = []
    for fila in doc["partidas"]:
        descripcion = ordenar_descripcion(fila["descripcion"])
        fila["descripcion"] = descripcion
        if descripcion.count("(") != descripcion.count(")"):
            revisar.append(fila["item"])
    if revisar:
        doc["avisos"].append("Paréntesis sin pareja en el original. Se conservaron los signos en " +
                             ", ".join(revisar) + ".")
    return doc
