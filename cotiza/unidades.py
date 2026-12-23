"""Adapta cada partida a los códigos activos del catálogo de unidades del ERP."""
import re
import unicodedata
from decimal import Decimal, ROUND_HALF_UP

from .control import decimal, redondear


def clave_um(valor):
    # Equiparar M² con M2 y H.H. con HH, pero conservar divisores como el de KG/M2.
    texto = unicodedata.normalize("NFKC", valor or "").upper()
    return re.sub(r"[\s.]+", "", texto)


GLOBALES = ("GLB", "GLOBAL", "GBL", "GLOB")
POR_PARTIDA = {"HH", "H-H", "H/H", "HORAHOMBRE", "HORASHOMBRE", "HORA-HOMBRE",
               "HORAS-HOMBRE", "SC/D", "S/C/D", "SCD"}
EQUIVALENCIAS = (
    ("UND", "UNID", "UNIDAD", "UNIDADES", "UD", "UDS", "UNI", "UN", "U"),
    ("M2", "METROCUADRADO", "METROSCUADRADOS"),
    ("M3", "METROCUBICO", "METROCÚBICO", "METROSCUBICOS", "METROSCÚBICOS"),
    GLOBALES,
)


class UnidadesERP:
    def __init__(self, catalogo):
        self.codigos = set()
        self.indice = {}
        for registro in catalogo or ():
            codigo = str(registro.get("Codigo") or "").strip()
            if not codigo:
                continue
            self.codigos.add(codigo)
            for campo in (codigo, registro.get("Nombre")):
                clave = clave_um(campo)
                if clave:
                    self.indice.setdefault(clave, set()).add(codigo)
        if not self.codigos:
            raise ValueError("El catálogo de unidades del ERP está vacío. Revisa las unidades activas.")

    def buscar(self, unidad):
        if unidad in self.codigos:
            return unidad
        clave = clave_um(unidad)
        equivalentes = next((grupo for grupo in EQUIVALENCIAS if clave in grupo), ())
        for alias in (clave, *equivalentes):
            if alias in self.codigos:
                return alias
            opciones = self.indice.get(alias, set())
            if len(opciones) == 1:
                return next(iter(opciones))

    def adaptar(self, filas, cambiar_m=True):
        """Operar sobre la copia en soles, antes de compararla con las partidas existentes."""
        global_erp = self.buscar("GLB")
        metros_cuadrados = self.buscar("M2")
        for i, fila in enumerate(filas, 1):
            unidad = fila["um"]
            clave = clave_um(unidad)
            if not clave:
                raise ValueError(f"Partida {i}. Falta la unidad de medida.")
            codigo = self.buscar(unidad)
            ajuste = "equivalente"
            if clave == "M" and (cambiar_m or not codigo) and metros_cuadrados:
                codigo = metros_cuadrados
                ajuste = "m2"
            if clave in POR_PARTIDA or not codigo:
                codigo = global_erp
                if not codigo:
                    raise ValueError(f"Partida {i} ({unidad}). Falta una unidad global activa en el catálogo del ERP.")
                # El ERP suma los productos sin redondear. Conservar los decimales del
                # producto en lugar de acumular diferencias de un céntimo por fila.
                importe = decimal(fila["cantidad"]) * decimal(fila["precio"])
                if importe >= 10**14:
                    raise ValueError(f"Partida {i}. El precio global supera el límite de 14 dígitos enteros.")
                precio = importe.quantize(Decimal("0.0000000001"), rounding=ROUND_HALF_UP)
                if redondear(precio) != redondear(importe):
                    raise ValueError(f"Partida {i}. La unidad global cambiaría el parcial por redondeo.")
                fila["cantidad"] = "1"
                fila["precio"] = format(precio.normalize(), "f")
                ajuste = "global"
            if codigo != unidad or ajuste == "global":
                fila.setdefault("um_origen", unidad)
                fila.update(um=codigo, ajuste_um=ajuste)

    def verificar(self, detalles):
        for i, fila in enumerate(detalles, 1):
            if fila["unidadMedida"] not in self.codigos:
                raise ValueError(f"Partida {i} del ERP. La unidad {fila['unidadMedida']} ya no figura en el catálogo "
                                 "de unidades. Reemplaza esa partida o corrige la ficha antes de completar.")
