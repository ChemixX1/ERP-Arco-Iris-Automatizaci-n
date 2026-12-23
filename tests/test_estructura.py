import unittest
from unittest.mock import Mock

from cotiza.control import validar
from cotiza.pdf_costos import leer_estructura, _fecha
from test_excel import _leer


TITULOS = ["Item", "Descripción", "Und.", "Metrado", "Precio\nUnitario", "Precio Parcial"]
DETALLE = [
    ["5", "Montaje", "", "", "", ""],
    ["5.1", "Equipo", "glb", "1.00", "1,000.00", "1,000.00"],
    ["5", "Limpieza", "", "", "", ""],
    ["5.1", "Retiro", "días", "2.00", "25.00", "50.00"],
]
RESUMEN = [
    ["COSTO DIRECTO", None, "1,050.00"],
    ["GASTOS GENERALES", "10%", "105.00"],
    ["UTILIDAD", "10%", "105.00"],
    ["SUBTOTAL", None, "1,260.00"],
    ["IGV", "18%", "226.80"],
    ["COSTO TOTAL", None, "1,486.80"],
]
PORTADA = """Codigo: AIM-COM-FOR-003
Fecha: 15/08/2026
ESTRUCTURA DE COSTOS DETALLADO
Cliente: Cliente de prueba Correlativo:
Fecha: 18-Dic Revision:
Obra: Plazo: 3 SEMANAS
MONTAJE DE EQUIPO
Moneda: SOLES
Atención: Persona"""


def estructura(filas, portada=PORTADA, resumen=RESUMEN):
    pdf = Mock(metadata={"CreationDate": "D:20261218140000"})
    pagina = Mock(width=610, height=790)
    pdf.pages = [pagina]
    items, pie = Mock(), Mock(bbox=(310, 610, 500, 670))
    items.extract.return_value = [TITULOS, *filas]
    pie.extract.return_value = resumen
    pagina.find_tables.return_value = [items, pie]
    pagina.crop.return_value.extract_text.return_value = "No incluye repuestos."
    return leer_estructura(pdf, portada)


class EstructuraTest(unittest.TestCase):
    def test_repetidos_y_notas(self):
        doc = estructura(DETALLE)
        self.assertEqual(doc["cabecera"]["fecha"], "18/12/2026")
        self.assertEqual(doc["cabecera"]["descripcion"], "MONTAJE DE EQUIPO")
        self.assertEqual(doc["cabecera"]["cliente"], "Cliente de prueba")
        self.assertEqual(doc["cabecera"]["observacion"], "No incluye repuestos.")
        self.assertEqual([r["agrupador"] for r in doc["partidas"]], ["Montaje", "Limpieza"])
        self.assertEqual(validar(doc)["desvios"], {})
        self.assertEqual(_fecha("18-Dic", "D:20260619000000"), "")

    def test_pdf_contable_dolares(self):
        portada = PORTADA.replace("SOLES", "DOLARES").replace("Atención: Persona", "AtenciónP: ersona")
        pie = [["COSTO DIRECTO", None, "$ 1,979.60"], ["SUBTOTAL", None, "$ 1,979.60"]]
        fila = ["2.01", "Gabinete", "Und.", "49.00", "$ 4 0.40", "$ 1,979.60"]
        doc = estructura([fila], portada, pie)
        self.assertEqual(doc["partidas"][0]["precio"], "40.40")
        self.assertEqual(doc["cabecera"]["solicitante"], "Persona")
        self.assertEqual(validar(doc)["desvios"], {})
        with self.assertRaisesRegex(ValueError, "subtotal"):
            estructura([[*fila[:4], "$ 4 1.40", fila[5]]], portada, pie)

    def test_excel_con_valor_auxiliar_a_la_izquierda_del_subtotal(self):
        pie = [[None, None, None, *r] for r in RESUMEN]
        pie[3][2] = 98.144943
        tabla = [[*r[:2], None, *r[2:]] for r in [TITULOS, *DETALLE]]
        doc = _leer([["ESTRUCTURA DE COSTOS DETALLADO"], *tabla, *pie])
        self.assertEqual(len(doc["partidas"]), 2)
        self.assertEqual(doc["totales"]["total"], "1260.00")
        self.assertEqual(validar(doc)["desvios"], {})

    def test_incompleto(self):
        with self.assertRaisesRegex(ValueError, "no coinciden"):
            estructura(DETALLE[:-2])
        with self.assertRaisesRegex(ValueError, "parcial"):
            estructura([*DETALLE[:-1], [*DETALLE[-1][:-1], ""]])

    def test_personal_fuera_del_presupuesto(self):
        doc = _leer([["ESTRUCTURA DE COSTOS DETALLADO"], ["Moneda:", "SOLES"], TITULOS,
                     *DETALLE, *[[None, "01 Operario", *r] for r in RESUMEN],
                     [None, "No incluye repuestos."]])
        self.assertEqual(len(doc["partidas"]), 2)
        self.assertEqual(doc["cabecera"]["observacion"], "No incluye repuestos.")
        self.assertEqual(validar(doc)["calculado"]["total_con_igv"], "1486.80")
