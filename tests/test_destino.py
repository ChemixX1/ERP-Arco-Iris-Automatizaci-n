import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from cotiza.control import validar
from cotiza.destino import Destino, para_erp
from cotiza.excel import leer_excel
from cotiza.pdf_erp import _leer_gloria
from test_excel import _ejemplo
from test_pdf_erp import pagina


class DestinoTest(unittest.TestCase):
    def test_estructura_usd_y_plantillas(self):
        contenido = _ejemplo([
            ["SISTEMA INTEGRADO DE GESTION", "Código:", "AIM-COM-FOR-003"],
            ["Fecha:", 46322],
            ["ESTRUCTURA DE COSTOS DETALLADO"],
            ["Moneda:", "DOLARES"],
            ["Item","Descripción","Und.","Metrado/Cant","Precio\nUnitario","Precio Parcial"],
            [1, "Suministro"],
            ["1.01", "Material", "GLB", 3, 10.125, 30.375],
            ["COSTO DIRECTO", 30.375],
            ["GASTOS GENERALES", ("%", 0.1), 3.0375],
            ["SUBTOTAL", 33.4125],
            ["IGV", ("%", 0.18), 6.01425],
            ["COSTO TOTAL", 39.42675],
        ])
        with patch.object(Path, "read_bytes", return_value=contenido):
            for ext in (".xlsx", ".xlsm", ".xltx", ".xltm"):
                doc = leer_excel("ejemplo" + ext)
                self.assertEqual(validar(doc)["desvios"], {})
                self.assertEqual(doc["cabecera"]["moneda_origen"], "USD")
        with self.assertRaisesRegex(ValueError, "tipo de cambio"):
            para_erp(doc)
        doc["cabecera"]["valor_cambio"] = "3.50"
        original = deepcopy(doc)
        erp = para_erp(doc)
        self.assertEqual(erp["partidas"][0]["precio"], "35.4375")
        self.assertEqual(doc, original)

    def test_gloria(self):
        p = pagina(["1", "Pintura", "", "", "", ""], ["1.01","Muro","M2","3.00","2.00","6.00"])
        texto = """LECHE GLORIA S.A.
FECHA: 17.12.2026
N° COTIZACIÓN: CS-001-000123
Sub Total S/ 6.00
Gastos Generales (10.00 %) S/ 0.60
Utilidad (0.00 %) 0.00
Total 6.60
Dsto (0.00 %) 0.00
Valor de la Oferta S/ 6.60
I.G.V. (18%) 1.19
Valor Total de la Oferta S/ 7.79"""
        doc = _leer_gloria([p], texto)
        self.assertEqual(validar(doc)["desvios"], {})
        self.assertEqual(doc["cabecera"]["codigo"], "CS-001-000123")
        with self.assertRaisesRegex(ValueError, "IGV"):
            _leer_gloria([p], texto.replace("7.79", "8.79"))

    def test_bloquea_reemplazos_y_duplicados(self):
        ficha = dict(Id=42, Codigo="CS-001-000042", Estado="EMITIDO",
                     Cliente={"Nombre":"Ejemplo S.A.", "NroDocumento":"20111111111"})
        destino = Destino.__new__(Destino)
        with patch.object(destino, "_listar", return_value=[ficha]):
            def buscar(modo="completar"):
                return destino.buscar(ficha["Codigo"], modo)
            self.assertEqual(buscar(), ficha)
            with self.assertRaisesRegex(ValueError, "existe"):
                buscar(modo="crear")
            ficha["Estado"] = "APROBADO"
            with self.assertRaisesRegex(ValueError, "aprobada"):
                buscar()
