"""Adaptadores de lectura de libros binarios. No abren Excel ni ejecutan macros."""
import shutil
import subprocess
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell

XML = {".xlsx", ".xlsm", ".xltx", ".xltm"}
BINARIOS = {".xls", ".xlt", ".xlsb"}
FORMATOS = XML | BINARIOS


def _celda(hoja, valor, formato="General", error=False):
    celda = WriteOnlyCell(hoja, value=valor)
    # Los lectores solo entregan resultados almacenados, incluidos textos que empiezan por '='.
    if isinstance(valor, str):
        celda.data_type = "e" if error else "s"
    celda.number_format = formato
    return celda


def _xls(datos, libro):
    import xlrd
    origen = xlrd.open_workbook(file_contents=datos, formatting_info=True, on_demand=True)
    try:
        for nombre in origen.sheet_names():
            entrada = origen.sheet_by_name(nombre)
            salida = libro.create_sheet(nombre)
            if entrada.visibility:
                salida.sheet_state = "hidden"
            for fila in entrada.get_rows():
                valores = []
                for celda in fila:
                    tipo, valor = celda.ctype, celda.value
                    if tipo in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        valores.append(None)
                        continue
                    if tipo == xlrd.XL_CELL_DATE:
                        valor = xlrd.xldate_as_datetime(valor, origen.datemode)
                    if tipo == xlrd.XL_CELL_ERROR:
                        valor = xlrd.error_text_from_code.get(valor, "#VALUE!")
                    if tipo == xlrd.XL_CELL_BOOLEAN:
                        valor = bool(valor)
                    if tipo == xlrd.XL_CELL_NUMBER and valor.is_integer():
                        valor = int(valor)
                    xf = origen.xf_list[celda.xf_index]
                    fmt = origen.format_map.get(xf.format_key)
                    valores.append(_celda(salida, valor, fmt.format_str if fmt else "General",
                                           tipo == xlrd.XL_CELL_ERROR))
                salida.append(valores)
            origen.unload_sheet(nombre)
    finally:
        origen.release_resources()


def _xlsb_sheetjs(datos):
    """SheetJS reconoce BrtCellSt y las celdas contiguas BrtShort* que omite pyxlsb."""
    modulo = Path(__file__).resolve().parent.parent
    # En la versión independiente solo está instalado el lector Python.
    if modulo.parts[-3:] != ("src", "components", "Script Cotizaciones"):
        return None
    raiz = modulo.parents[2]
    lector = raiz / "scripts" / "quotes" / "read_xlsb.cjs"
    node = shutil.which("node")
    if not node or not lector.is_file() or not (raiz / "node_modules" / "xlsx").is_dir():
        return None

    try:
        with ZipFile(BytesIO(datos)) as archivo:
            if "xl/workbook.bin" not in archivo.namelist():
                raise ValueError("El archivo no contiene un libro XLSB.")
            if sum(item.file_size for item in archivo.infolist()) > 256 * 1024 * 1024:
                raise ValueError("El XLSB supera los 256 MB descomprimido. Reduce el tamaño del libro.")
        resultado = subprocess.run(
            [node, "--max-old-space-size=512", str(lector)], input=datos, cwd=raiz,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("La lectura del XLSB tardó demasiado. Guarda una copia .xlsx.") from exc
    except (BadZipFile, OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("No se pudo leer el XLSB. Comprueba el formato y el cifrado.") from exc
    return resultado.stdout


def _xlsb(datos, libro):
    from pyxlsb import open_workbook
    with open_workbook(BytesIO(datos)) as origen:
        for nombre in origen.sheets:
            salida = libro.create_sheet(nombre)
            with origen.get_sheet(nombre) as entrada:
                ultima = -1
                for fila in entrada.rows(sparse=True):
                    if not fila:
                        continue
                    for _ in range(ultima+1, fila[0].r):
                        salida.append([])
                    ultima = fila[0].r
                    salida.append([_celda(salida, c.v) if c.v is not None else None for c in fila])


def abrir_binario(datos, extension):
    if extension == ".xlsb":
        convertido = _xlsb_sheetjs(datos)
        if convertido is not None:
            return convertido
    libro = Workbook(write_only=True)
    try:
        (_xlsb if extension == ".xlsb" else _xls)(datos, libro)
        salida = BytesIO()
        libro.save(salida)
        return salida.getvalue()
    except ImportError as exc:
        raise ValueError("Falta el lector de libros binarios de Cotizaciones.") from exc
    except Exception as exc:
        raise ValueError("No se pudo leer el libro binario. Comprueba el formato y el cifrado.") from exc
    finally:
        libro.close()
