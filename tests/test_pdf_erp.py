from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, ImageFont

from cotiza.pdf_erp import _cabecera_comercial, _importe_celda, _numero, _partidas, _verificar, leer_pdf
from cotiza.resumen import leer_resumen


RAIZ = Path(__file__).resolve().parents[1]
REPORTE = Path.home() / "Downloads" / "CS-001-005795.pdf"
PROPUESTA = next(RAIZ.glob("CS-001-005631*.pdf"), None)
COMERCIAL = Path.home() / "Downloads" / "COT 0242-2026 - CS-001-005886 - SERVICIO DE CAMBIO DE TECHO BOMBAS COP - KALLPA Rev1.pdf"


def pagina(*filas):
    hoja = Mock(page_number=1)
    hoja.extract_tables.return_value = [list(filas)]
    return hoja


class TestPdf(unittest.TestCase):
    def test_cabecera_multilinea_y_fechas(self):
        portada = (
            "FORMATO rev.0\n20/04/2026\nCOTIZACIÓN N° 0075– 2026\nFecha: 08/09/2026\n"
            "CLIENTE: Empresa de\nprueba SAC\nRUC: 20123456789\n"
            "ATENCIÓN: Persona\nASUNTO: Trabajo\ncon dos líneas\nCAIM: CS-001-123456"
        )
        cierre = (
            "1. Forma de Pago: Factura a 30\ndías.\n2. Validez de la oferta: 10 días.\n"
            "3. Inicio de obra: 5 días.\n4. Duración de la obra: 90 días."
        )
        datos = _cabecera_comercial(portada, cierre)
        self.assertEqual(datos["fecha"], "08/09/2026")
        self.assertEqual(datos["cotizacion"], "0075-2026")
        self.assertEqual(datos["codigo"], "CS-001-123456")
        self.assertEqual(datos["cliente"], "Empresa de prueba SAC")
        self.assertEqual(datos["descripcion"], "Trabajo con dos líneas")
        self.assertEqual(datos["pago"], "Factura a 30 días.")
        self.assertEqual((datos["validez"], datos["entrega"]), ("10", "90"))
        self.assertEqual(datos["moneda"], "")

    def test_rechaza_importes_ambiguos(self):
        self.assertEqual(_numero("12,345.60"), "12345.60")
        for valor in ("12,50", "12,50.00", "", "1.000,00", "NaN"):
            with self.subTest(valor=valor), self.assertRaises(ValueError):
                _numero(valor)

    def test_lee_importes_con_signo_dolar(self):
        self.assertEqual(_importe_celda("$ 954.84"), "954.84")
        self.assertEqual(_importe_celda("$1,126.71"), "1126.71")
        self.assertEqual(_importe_celda("US$ 954.84"), "954.84")
        self.assertEqual(_importe_celda("S/ 954.84"), "954.84")

    def test_agrupador_sobrevive_al_cambio_de_pagina_y_no_fusiona_filas(self):
        inicio = pagina(["1", "Trabajo\nprincipal", "", "", "", ""])
        celdas = ["Línea 1\n• Línea 2", None, "GLB", "1.00", "40.00", "40.00"]
        fin = pagina([None, "1.01", *celdas], [None, "1.02", *celdas])
        filas = list(_partidas([inicio, fin]))
        self.assertEqual([f["item"] for f in filas], ["1.01", "1.02"])
        self.assertEqual(filas[1]["agrupador"], "Trabajo principal")
        self.assertEqual(filas[0]["descripcion"], celdas[0])

    def test_rechaza_filas_incompletas_o_sin_agrupador(self):
        for fila in (["1.01", "A"], ["1.01", "B", "GLB", "1.00", "1.50", "1.50"]):
            with self.subTest(fila=fila), self.assertRaises(ValueError):
                list(_partidas([pagina(fila)]))

    def test_verifica_importes_y_descuento(self):
        filas = [{"item": "1.01", "cantidad": "2.50", "precio": "2.01", "subtotal": "5.03"}]
        totales = dict(subtotal="5.03", gastos="0.50", utilidad="0.50", descuento="0.03", total="6.00")
        _verificar(filas, totales)
        for clave in ("subtotal", "total", "gastos", "utilidad", "descuento"):
            with self.subTest(clave=clave), self.assertRaises(ValueError):
                _verificar(filas, {**totales, clave: "0.00"})
        with self.assertRaisesRegex(ValueError, "1.01"):
            _verificar([{**filas[0], "cantidad": "3.50"}], totales)

    @unittest.skipUnless(REPORTE.exists(), "No se encontró el informe de ejemplo en Descargas.")
    def test_reporte_local(self):
        datos = leer_pdf(REPORTE)
        cabecera = datos["cabecera"]
        self.assertEqual(cabecera["ruc"], "")
        self.assertEqual((cabecera["gastos"], cabecera["utilidad"]), ("8.00", "10.00"))
        self.assertEqual(cabecera["fecha"], "02/10/2026")
        self.assertEqual(datos["totales"]["subtotal"], "66112.00")
        self.assertEqual(datos["totales"]["total"], "78012.16")
        filas = datos["partidas"]
        self.assertEqual(len(filas), 44)
        self.assertEqual(len({r["agrupador"] for r in filas}), 29)
        self.assertEqual(filas[0]["item"], "1.01")
        self.assertEqual(filas[-1]["item"], "29.01")
        self.assertIn("\n• ", filas[6]["descripcion"])
        self.assertEqual({r["um"] for r in filas}, {"GLB", "ML", "M2", "UNID"})

    @unittest.skipUnless(PROPUESTA, "No se encontró la propuesta de ejemplo en la raíz.")
    def test_portada_local_sin_ocr(self):
        imagenes = Mock()
        imagenes.leer_tablas.return_value = {
            "cabecera": {"moneda": "SOLES", "gastos": "12", "cliente": ""},
            "partidas": [], "totales": {}, "avisos": [],
        }
        with patch.dict(sys.modules, {"cotiza.imagenes": imagenes}):
            cabecera = leer_pdf(PROPUESTA)["cabecera"]
        imagenes.leer_tablas.assert_called_once_with(PROPUESTA)
        self.assertEqual(cabecera["codigo"], "CS-001-005631")
        self.assertEqual(cabecera["cotizacion"], "0067-2026")
        self.assertEqual(cabecera["fecha"], "08/08/2026")
        self.assertEqual((cabecera["validez"], cabecera["entrega"]), ("60", "180"))
        self.assertIn("CONELSUR", cabecera["cliente"])
        self.assertEqual((cabecera["moneda"], cabecera["gastos"]), ("SOLES", "12"))

    @unittest.skipUnless(COMERCIAL.exists(), "No se encontró la cotización comercial de ejemplo en Descargas.")
    def test_comercial_con_tabla_de_texto(self):
        datos = leer_pdf(COMERCIAL)
        cabecera = datos["cabecera"]
        self.assertEqual(cabecera["codigo"], "CS-001-005886")
        self.assertEqual(cabecera["cotizacion"], "0242-2026")
        self.assertEqual(cabecera["cliente"], "KALLPA GENERACION S.A.")
        self.assertEqual(cabecera["ruc"], "20538810682")
        self.assertEqual((cabecera["gastos"], cabecera["utilidad"], cabecera["entrega"]), ("8", "9", "05"))
        self.assertEqual((cabecera["moneda"], cabecera["moneda_origen"]), ("DOLARES_AMERICANOS", "USD"))
        self.assertEqual(datos["totales"]["subtotal"], "9178.80")
        self.assertEqual(datos["totales"]["total"], "10739.19")
        filas = datos["partidas"]
        self.assertEqual(len(filas), 20)
        self.assertEqual(filas[0]["item"], "1.01")
        self.assertEqual(filas[2]["descripcion"], "PROTECCIÓN DE BOMBAS COP OPERATIVAS MEDIANTE MANTAS IGNÍFUGAS\nY BIOMBOS")
        self.assertEqual(filas[-1]["item"], "6.02")
        self.assertEqual({fila["agrupador"] for fila in filas}, {
            "TRABAJOS PRELIMINARES",
            "DESMONTAJE DE TECHO Y ESTRUCTURA EXISTENTE",
            "FABRICACIÓN DE ESTRUCTURA METÁLICA NUEVA",
            "SUMINISTRO DE COBERTURA Y DRENAJE",
            "SUMINISTRO DE COBERTURA METÁLICA TR4 Y ACCESORIOS",
            "SUPERVISIÓN",
        })


@unittest.skipUnless(sys.platform == "win32", "La plantilla requiere las fuentes de Windows.")
class TestResumen(unittest.TestCase):
    def setUp(self):
        self.filas = []
        negrita = ImageFont.truetype("arialbd.ttf", 16)
        regular = ImageFont.truetype("arial.ttf", 16)
        for nombre, tasa, monto in [
            ("COSTO DIRECTO", "", "2,000.00"),
            ("GASTOS GENERALES", "5%", "100.00"),
            ("UTILIDAD", "8%", "160.00"),
            ("SUBTOTAL", "", "2,260.00"),
            ("IGV", "10%", "226.00"),
            ("COSTO TOTAL", "", "2,486.00"),
        ]:
            fila = Image.new("L", (900, 28), 255)
            pincel = ImageDraw.Draw(fila)
            fuente = regular if tasa else negrita
            pincel.text((90, 4), nombre, font=fuente, fill=0)
            pincel.text((642, 4), tasa, font=negrita, fill=0)
            pincel.text((800, 4), "S/ " + monto, font=fuente, fill=0)
            self.filas.append(fila)

    def test_resumen_con_otras_tasas(self):
        datos = leer_resumen(self.filas)
        self.assertEqual(datos["cabecera"], {"moneda": "SOLES", "gastos": "5", "utilidad": "8", "igv": "10"})
        self.assertEqual(datos["totales"]["subtotal"], "2000.00")
        self.assertEqual(datos["totales"]["total"], "2260.00")
        self.assertEqual(datos["totales"]["total_con_igv"], "2486.00")

    def test_rechaza_resumen_incompleto_o_incoherente(self):
        with self.assertRaises(ValueError):
            leer_resumen(self.filas[1:])
        with self.assertRaises(ValueError):
            leer_resumen(self.filas[::-1])
        self.filas[1].paste(255, (630, 0, 715, 28))
        fuente = ImageFont.truetype("arialbd.ttf", 16)
        ImageDraw.Draw(self.filas[1]).text((642, 4), "8%", font=fuente, fill=0)
        with self.assertRaisesRegex(ValueError, "no cuadra"):
            leer_resumen(self.filas)

    @unittest.skipUnless(PROPUESTA, "No se encontró la propuesta de ejemplo en la raíz.")
    def test_resumen_real(self):
        from cotiza.grilla import tablas

        _, imagenes = tablas(PROPUESTA)
        datos = leer_resumen(imagenes)
        self.assertEqual(datos["totales"]["subtotal"], "3313843.31")
        self.assertEqual(datos["totales"]["total"], "4042888.84")
        self.assertEqual(datos["totales"]["total_con_igv"], "4770608.83")


class PruebaFuentes(unittest.TestCase):
    def test_cmap_con_varios_segmentos_conserva_cada_cifra(self):
        # Dos segmentos con salto, como en las fuentes del ERP: «19:30» se leía «6DE85».
        from io import BytesIO
        from struct import pack
        from pdfminer.pdffont import TrueTypeFont
        import cotiza.fuentes_pdf  # noqa: F401
        glifos = [1004 + n for n in range(10)] + [855]
        datos = pack(">HH4H", 64, 0, 6, 0, 0, 0) + pack(">3H", 0x39, 0x3A, 0xFFFF) + pack(">H", 0)
        datos += pack(">3H", 0x30, 0x3A, 0xFFFF) + pack(">3h", 0, 0, 1) + pack(">3H", 6, 24, 0) + pack(">11H", *glifos)
        mapa = {}
        TrueTypeFont.parse_cmap_format_4(None, BytesIO(datos), mapa)
        inverso = {glifo: chr(codigo) for codigo, glifo in mapa.items()}
        self.assertEqual("".join(inverso[g] for g in (1005, 1013, 855, 1007, 1004)), "19:30")
