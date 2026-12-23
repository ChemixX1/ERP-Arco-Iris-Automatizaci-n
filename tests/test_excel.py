"""Casos OOXML mínimos en memoria. No dependen de una instalación de Excel."""

import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape
from zipfile import ZipFile

from cotiza.control import validar
from cotiza.excel import leer_excel


TABLA = ["N°", "Agrupador", "Cod. servicio", "Descripción", "Cant.", "U.M.", "P.U. S/", "Parcial"]
BASE = ["01.01", "Acabados", "PINTURA", "Limpieza\nAplicación", 2, "m²", 50, 100]
XML = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _celda(posicion, valor):
    if valor is None:
        return ""
    ref = f'<c r="{posicion}"'
    if isinstance(valor, tuple):
        formula, cache = valor
        if formula == "%":
            return f'{ref} s="1"><v>{cache}</v></c>'
        return f'{ref}><f>{formula}</f><v>{cache}</v></c>'
    if isinstance(valor, (float, int)):
        return f'{ref}><v>{valor}</v></c>'
    if valor.startswith("#"):
        return f'{ref} t="e"><v>{valor}</v></c>'
    return f'{ref} t="inlineStr"><is><t>{escape(valor)}</t></is></c>'


def _ejemplo(*hojas):
    archivo = BytesIO()
    with ZipFile(archivo, "w") as zipfile:
        zipfile.writestr("[Content_Types].xml", (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.styles+xml"/></Types>'
        ))
        zipfile.writestr("xl/styles.xml", f'<styleSheet xmlns="{XML}">'
                         '<fonts count="1"><font/></fonts><fills count="1"><fill><patternFill/></fill></fills>'
                         '<borders count="1"><border/></borders>'
                         '<cellStyleXfs count="1"><xf numFmtId="0"/></cellStyleXfs>'
                         '<cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="10"/></cellXfs>'
                         '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
                         '</styleSheet>')
        nombres, referencias = [], []
        for i, filas in enumerate(hojas, 1):
            nombres.append(f'<sheet name="Hoja{i}" sheetId="{i}" r:id="rId{i}"/>')
            referencias.append(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="hoja{i}.xml"/>')
            lineas = []
            for n, fila in enumerate(filas, 1):
                contenido = "".join(_celda(f"{chr(65 + j)}{n}", v) for j, v in enumerate(fila))
                lineas.append(f'<row r="{n}">{contenido}</row>')
            zipfile.writestr(f"xl/hoja{i}.xml",
                             f'<worksheet xmlns="{XML}"><sheetData>{"".join(lineas)}</sheetData></worksheet>')
        zipfile.writestr("xl/workbook.xml", f'<workbook xmlns="{XML}" xmlns:r="{REL}">'
                         f'<sheets>{"".join(nombres)}</sheets></workbook>')
        zipfile.writestr("xl/_rels/workbook.xml.rels",
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         f'{"".join(referencias)}</Relationships>')
    return archivo.getvalue()


def _leer(*hojas, hoja=None, criterio_fecha=None):
    with patch.object(Path, "read_bytes", return_value=_ejemplo(*hojas)):
        return leer_excel("prueba.xlsx", hoja=hoja, criterio_fecha=criterio_fecha)


class PruebasExcel(unittest.TestCase):
    def test_documento_revision_y_fecha_de_presupuesto(self):
        filas = [
            [None, "ESTRUCTURA DE COSTOS DETALLADO", None, "Documento:", "COM-FR-002"],
            [None, None, None, "Revision:", 0],
            [None, None, None, "Fecha:", "15/08/2026"],
            [None, "SISTEMA INTEGRADO DE GESTION", None, "Pagina:", "1 de 1"],
            [], ["Cliente:", "Ejemplo"], ["Fecha:", "21/12/2026", None, "Revisión:", 0],
            ["Obra:", "Montaje"], TABLA, BASE,
        ]
        for criterio in (None, "erp", "consultar"):
            doc = _leer(filas, criterio_fecha=criterio)
            self.assertEqual(doc["cabecera"]["fecha"], "21/12/2026")
            self.assertEqual(doc["partidas"][0]["precio"], "50")

    def test_completar_no_sustituye_la_fecha_del_erp(self):
        filas = [["Fecha:", "20/12/2026"], ["Fecha de emisión:", "21/12/2026"], TABLA, BASE]
        self.assertNotIn("fecha", _leer(filas, criterio_fecha="erp")["cabecera"])
        for criterio in ("consultar", "confirmada"):
            with self.assertRaisesRegex(ValueError, "dos valores distintos para fecha"):
                _leer(filas, criterio_fecha=criterio)
        with self.assertRaisesRegex(ValueError, "subtotal no coincide"):
            _leer([*filas[:-1], BASE[:-1] + [200]], criterio_fecha="erp")

    def test_membrete_incompleto_sin_conflicto_no_necesita_asistente(self):
        for encabezado in (["Fecha: 21/12/2026"], ["Fecha:"]):
            filas = [["Revisión: 1"], encabezado, ["Página: 1 de 1"],
                     [None, "Fecha de emisión:", "21/12/2026"], TABLA, BASE]
            for criterio in ("consultar", "erp"):
                doc = _leer(filas, criterio_fecha=criterio)
                self.assertEqual(doc["cabecera"]["fecha"], "21/12/2026")

    def test_datos_comerciales_junto_al_control_documental(self):
        cabecera = [
            ["Cliente:", "Ejemplo", None, "Código:", "DOC-FOR-01"],
            ["Código de cotización:", "CS-001-000001", None, "Versión:", 1],
            ["Fecha:", "17/09/2026", None, "Fecha:", "15/08/2026"],
            [None, None, None, "Página:", "1 de 1"],
        ]
        doc = _leer([*cabecera, TABLA, BASE])
        self.assertEqual(doc["cabecera"], {
            "cliente": "Ejemplo", "codigo": "CS-001-000001", "fecha": "17/09/2026",
        })
        with self.assertRaisesRegex(ValueError, "fila 5.*dos valores distintos para fecha"):
            _leer([*cabecera, ["Fecha de cotización:", "03/10/2026"], TABLA, BASE])

    def test_fecha_de_formato_no_sustituye_fecha_comercial(self):
        doc = _leer([["Código: DOC-FOR-01"], ["Versión: 1"], ["Fecha: 15/08/2026"],
                     ["Página: 1 de 1"], TABLA, BASE])
        self.assertNotIn("fecha", doc["cabecera"])
        self.assertNotIn("codigo", doc["cabecera"])

    def test_subtotal_despues_de_recargos_se_coteja_con_el_total_sin_igv(self):
        filas = [TABLA, BASE, ["Costo directo", 100], ["Gastos generales", "10%", 10],
                 ["Utilidad", "10%", 10]]
        doc = _leer([*filas, ["Subtotal", 120], ["Los montos no incluyen IGV"]])
        self.assertEqual(doc["totales"]["subtotal"], "100")
        self.assertEqual(doc["totales"]["total"], "120")
        self.assertEqual(validar(doc)["desvios"], {})
        incorrecto = _leer([*filas, ["Subtotal", 121]])
        self.assertEqual(validar(incorrecto)["desvios"], {"total": "-1.00"})

    def test_lectura_y_resumen(self):
        doc = _leer([
            ["Cliente: Empresa de prueba", "RUC", 20111111111],
            ["Fecha", "15/08/2026", "Área:", "Servicios", "Validez de oferta: 15 días"],
            ["Moneda", "S/", "Forma de pago", "Crédito", "Tiempo entrega", 7],
            TABLA, BASE, [], ["Sub-total", 100], ["Gastos generales (8 %)", 8],
            ["Utilidad", "10%", 10], ["Total sin IGV", "S/ 118,00"],
        ])
        self.assertEqual(doc["cabecera"], {
            "cliente": "Empresa de prueba", "ruc": "20111111111", "fecha": "15/08/2026",
            "area": "Servicios", "validez": "15", "moneda": "SOLES", "pago": "Crédito",
            "entrega": "7", "gastos": "8", "utilidad": "10",
        })
        self.assertEqual(doc["totales"], {"subtotal": "100", "gastos": "8", "utilidad": "10", "total": "118.00"})
        self.assertEqual(doc["partidas"][0], {
            "item": "01.01", "agrupador": "Acabados", "codigo": "PINTURA",
            "descripcion": "Limpieza\nAplicación", "cantidad": "2", "um": "M2",
            "precio": "50", "subtotal": "100", "origen": "Hoja1, fila 5",
        })

    def test_grupos_y_duplicados(self):
        doc = _leer([
            ["ITEM", "Descripción de la partida", "Unidad", "Metrado", "Precio Unitario (S/)"],
            ["18", "Trabajos preliminares"],
            ["18.01", "A", "GLB", "1,5", "1,234.50"],
            ["18.02", "A", "GLB", "1.5", "1.234,50"],
            [19, "Tuberías"],
            ["19.01", "B", "ML", 0.5, "1 000,20"],
        ])
        partidas = doc["partidas"]
        self.assertEqual([p["subtotal"] for p in partidas], ["1851.75", "1851.75", "500.10"])
        self.assertEqual(partidas[1]["agrupador"], "Trabajos preliminares")
        self.assertEqual(partidas[2]["agrupador"], "Tuberías")
        self.assertEqual(partidas[2]["codigo"], "")

    def test_formulas(self):
        with self.assertRaisesRegex(ValueError, "fila 2.*H2.*sin resultado"):
            _leer([TABLA, BASE[:-1] + [("E2*G2", "")]])
        doc = _leer([TABLA, BASE[:-1] + [("E2*G2", 100)]])
        self.assertIn("fórmulas", doc["avisos"][0])
        self.assertEqual(doc["partidas"][0]["subtotal"], "100")

    def test_subgrupos_con_filas_en_blanco(self):
        doc=_leer([
            ["Item","Descripción","Unidad","Metrado","Precio"],
            ["2.03.00","OBRAS DE CONCRETO ARMADO"],[],["2.03.01","VIGAS"],
            ["2.03.01.01","Acero","KG",2,10],[],["2.03.05","ESCALERAS CON IP"],
            ["2.03.05.01","Acero","KG",2,10],["03.00.00","ACERO"],
            ["03.01.00","Trazo","M2",1,5],["03.02.00","Zapatas","M3",1,10]])
        self.assertEqual([p['agrupador'] for p in doc['partidas']],[
            "OBRAS DE CONCRETO ARMADO - VIGAS","OBRAS DE CONCRETO ARMADO - ESCALERAS CON IP",
            "ACERO","ACERO"])

    def test_errores_en_fila(self):
        for columna, valor, mensaje in [
            (4, None, "cantidad"), (5, None, "um"), (6, None, "precio"),
            (4, "1,234", "ambiguo"), (4, 0, "cantidad"),
            (6, "#DIV/0!", "G3.*#DIV"), (7, 201, "subtotal"),
            (7, 0, "subtotal"), (6, "NaN", "inválido"),
        ]:
            with self.subTest(valor=valor, columna=columna):
                fila = BASE.copy()
                fila[columna] = valor
                with self.assertRaisesRegex(ValueError, f"Hoja1, fila 3.*{mensaje}"):
                    _leer([TABLA, [], fila])

    def test_encabezados_ambiguos(self):
        with self.assertRaisesRegex(ValueError, "fila 1.*repetidas"):
            _leer([TABLA + ["P.U. USD"], BASE])
        with self.assertRaisesRegex(ValueError, "otra tabla"):
            _leer([TABLA, BASE, TABLA, BASE])

    def test_seleccion_de_hojas(self):
        a, b = [TABLA, BASE], [TABLA, BASE, BASE]
        with self.assertRaisesRegex(ValueError, "Hoja1, Hoja2"):
            _leer(a, b)
        self.assertEqual(len(_leer(a, b, hoja="Hoja2")["partidas"]), 2)
        self.assertEqual(len(_leer([["Portada"]], a)["partidas"]), 1)
        with self.assertRaisesRegex(ValueError, "No existe"):
            _leer(a, b, hoja="Hoja3")

    def test_pa_no_permitido(self):
        with self.assertRaisesRegex(ValueError, "fila 2.*PA"):
            _leer([TABLA + ["PA"], BASE + [0.05]])
        with self.assertRaisesRegex(ValueError, "fila 1.*PA"):
            _leer([["Tamaño de empresa: 5%"], TABLA, BASE])

    def test_conversion_y_porcentajes(self):
        doc = _leer([
            ["Tipo cambio: DÓLARES", "Valor cambio", "3,60", "Gastos generales", ("%", 0.08)],
            TABLA, BASE, ["Subtotal", 100], ["Gastos generales", "8%", 8],
            ["Utilidad", ("%", 0.1), 10], ["Total", 118], ["Dsto (10 %)", 11.8],
            ["Valor de la oferta", 106.2], ["IGV 18%", 19.12], ["Total con IGV", 125.32],
        ])
        self.assertEqual(doc["cabecera"]["valor_cambio"], "3.60")
        self.assertEqual(doc["cabecera"]["moneda"], "DOLARES_AMERICANOS")
        self.assertEqual(float(doc["cabecera"]["utilidad"]), 10)
        self.assertEqual(float(doc["cabecera"]["gastos"]), 8)
        self.assertEqual(doc["totales"]["total"], "106.2")
        self.assertEqual(doc["cabecera"]["igv"], "18")
        self.assertEqual(doc["totales"]["total_con_igv"], "125.32")

    def test_importes_en_dolares_bloqueados(self):
        for titulo in ("Precio unitario USD", "P.U. (US$)", "Precio $", "Precio DÓLARES"):
            with self.subTest(titulo=titulo), self.assertRaisesRegex(ValueError, "fila 1.*dólares.*soles"):
                _leer([TABLA[:-2] + [titulo, "Total"], BASE])
        with self.assertRaisesRegex(ValueError, "fila 2.*dólares.*soles"):
            _leer([TABLA, BASE[:-2] + ["US$ 50", 100]])
        with self.assertRaisesRegex(ValueError, "fila 3.*dólares.*soles"):
            _leer([TABLA, BASE, ["TOTAL", "$", 100]])

    def test_lote_grande(self):
        doc = _leer([TABLA, *[[str(i)] + BASE[1:] for i in range(1, 1001)]])
        self.assertEqual(len(doc["partidas"]), 1000)
        self.assertEqual(doc["partidas"][-1]["item"], "1000")
