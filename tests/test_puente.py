"""Pruebas de envío desde un archivo real con un ERP en memoria, sin red ni credenciales."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from openpyxl import Workbook
import envio_directo as puente
from cotiza.erp import Sesion
from modelo_erp import CAMPOS


class PruebaPuente(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.enterContext(patch.object(puente, "CARPETA", root))
        self.enterContext(patch.object(puente, "conectar", side_effect=AssertionError("Sin red")))
        self.origen = root / "presupuesto.xlsx"
        self.libro = Workbook()
        self.libro.active.append(["Item", "Descripción", "UM", "Cantidad", "Precio", "Parcial"])
        self.libro.active.append([1, "Montaje", "UND", 3, 50, 150])
        self.libro.save(self.origen)
        self.sesion = Mock()
        self.sesion._cliente.return_value = dict(id=12, nombre="Cliente", nrodocumento="20123456789")
        self.sesion._area.return_value = dict(id=7)
        self.sesion._datos.side_effect = {6: [dict(Nombre="SERVICIO", Codigo="SRV")],
                                          7: [dict(Codigo="UND"), dict(Codigo="GLB"), dict(Codigo="M2")]}.__getitem__
        self.op = dict(mode="crear", service="SRV", ruc="20123456789", area="Taller")
        self.fila = dict(Codigo="CS-001-000001", Estado="EMITIDO", Id=1, FechaRegistro="11/12/2026",
                         Descripcion="OBRA", Cliente=dict(Nombre="Cliente", NroDocumento=self.op["ruc"]))
        self.sesion.listado.return_value = []
        self.sesion.ficha.return_value = (self.fila, "formulario")
        self.sesion.guardar.side_effect = self.guardar
        self.enterContext(patch("modelo_erp.cabecera", side_effect=lambda *_: (None, {
            **dict.fromkeys(CAMPOS, ""), "estado": "EMITIDO", "detalles": [], "otros": [],
        })))
        self.actual = self.enterContext(patch.object(puente, "leer_actual"))

    def guardar(self, modelo, cuerpo):
        self.formulario = parse_qs(cuerpo)
        self.sesion.listado.return_value = [self.fila]
        self.actual.return_value = deepcopy(modelo)

    def ejecutar(self, action, **options):
        return puente.ejecutar(dict(action=action, source=str(self.origen),
                                    options={**self.op, **options}), self.sesion)

    def test_crear_con_apostrofo_busca_sin_el_y_guarda_el_texto_completo(self):
        obra = "Hidrolavado Coolers TG's Planta"
        buscadas = []

        def listado(codigo="", limite=50, ruc="", asunto=""):
            # El buscador del ERP responde HTTP 400 si el filtro lleva un apóstrofo.
            if "'" in asunto:
                raise ValueError("El ERP respondió HTTP 400.")
            buscadas.append(asunto)
            return self.guardadas

        def guardar(modelo, cuerpo):
            self.guardar(modelo, cuerpo)
            self.guardadas = [otra, {**self.fila, "Descripcion": obra}]

        otra = {**self.fila, "Codigo": "CS-001-000009", "Descripcion": "Hidrolavado Coolers TG Norte"}
        self.guardadas = [otra]
        self.sesion.listado.side_effect = listado
        self.sesion.guardar.side_effect = guardar
        vista = self.ejecutar("preview", subject=obra)
        recibo = self.ejecutar("send", subject=obra, token=vista["token"], rates="file")
        self.assertEqual(recibo["code"], "CS-001-000001")
        self.assertEqual(set(buscadas), {"HIDROLAVADO COOLERS TG"})
        self.assertEqual(self.formulario["descripcion"], [obra.upper()])

    def configurar_creacion(self):
        self.op = dict(mode="crear", currency="PEN", ruc="20123456789", sheet="", service="", area="")
        self.catalogo = [dict(Nombre="PINTURA", Codigo="PINT"), dict(Nombre="OBRAS CIVILES", Codigo="OBCI")]
        self.sesion._datos.side_effect = {6: self.catalogo, 7: [dict(Codigo="UND"), dict(Codigo="GLB")]}.__getitem__
        self.ramas = [
            dict(id=1, text="Otra gerencia", children=[dict(id=7, text="Servicios Industriales")]),
            dict(id=2, text=" GERENCIA DE  OPERACIONES ", children=[dict(id=9, text="SERVICIOS INDUSTRIALES")]),
        ]
        self.areas = Sesion.__new__(Sesion)
        self.areas.areas = []
        self.areas._consulta = Mock(side_effect=lambda _: "let data = " + json.dumps(dict(children=self.ramas)))
        self.sesion._area = self.areas._area

    def test_crear_primera_visible_area_de_operaciones_y_servicio_del_archivo(self):
        self.configurar_creacion()
        hoja = self.libro.active
        hoja.title = "Cotización"
        hoja.insert_rows(1, 3)
        hoja["A1"] = "Obra: Obra"
        hoja["A2"] = "Servicio:"
        hoja["B2"] = "Resane de pinturas"
        hoja["A3"] = "Área: Almacén"
        hoja["G4"] = "Código de servicio"
        hoja.append([2, "Losa", "UND", 2, 15, 30, "OBCI"])
        oculta = self.libro.create_sheet("Auxiliar", 0)
        oculta.sheet_state = "hidden"
        otra = self.libro.copy_worksheet(hoja)
        otra["E5"] = 700
        self.libro.active = otra
        self.libro.save(self.origen)
        plan = self.ejecutar("preview")
        self.assertEqual((plan["areaId"], plan["count"], plan["fileTotal"]), ("9", 2, "180.00"))
        self.sesion.guardar.assert_not_called()
        self.assertTrue(self.ejecutar("send", token=plan["token"], rates="file")["verified"])
        self.sesion.guardar.assert_called_once()
        self.assertEqual(self.formulario["areaId"], ["9"])
        self.assertEqual(self.formulario["detalles[0][codigo]"], ["PINTURA"])
        self.assertEqual(self.formulario["detalles[1][codigo]"], ["OBRAS CIVILES"])
        self.assertEqual(self.formulario["descripcion"], ["OBRA"])
        self.assertEqual(self.ejecutar("preview", mode="completar")["required"]["sheets"],
                         [hoja.title, otra.title])

    def test_crear_no_elige_otra_gerencia_ni_un_servicio_ambiguo(self):
        self.configurar_creacion()
        hoja = self.libro.active
        hoja.insert_rows(1)
        hoja["A1"] = "Obra: Pintura y obras civiles"
        self.libro.save(self.origen)
        consulta = self.ejecutar("preview")
        self.assertEqual(consulta["serviceHint"]["obra"], "Pintura y obras civiles")
        self.assertNotIn("token", consulta)
        self.ramas[1]["children"] = []
        self.areas.areas = []
        with self.assertRaisesRegex(ValueError, "Gerencia de Operaciones"):
            self.ejecutar("preview")
        self.sesion.guardar.assert_not_called()

    def test_obra_sin_servicio_consulta_solo_el_contexto_y_verifica_la_eleccion(self):
        self.configurar_creacion()
        hoja = self.libro.active
        hoja.insert_rows(1, 4)
        hoja["A1"] = "Cliente: Cliente"
        hoja["A2"] = "Obra: Construcción de losa para Cliente"
        hoja["A3"] = "Atención: Personal privado"
        hoja["A4"] = "RUC: 20123456789"
        hoja["G5"] = "Agrupador"
        hoja["G6"] = "Cimentaciones"
        hoja["B6"] = "Texto privado de partida"
        hoja["H5"] = "Código de servicio"
        hoja.append([2, "Acabado", "UND", 1, 5, 5, "Recubrimientos", "PINT"])
        hoja.append([3, "Base", "UND", 1, 10, 10, "Cimentaciones", "OBCI"])
        self.libro.save(self.origen)
        self.assertEqual(self.ejecutar("preview"), {"serviceHint": {
            "obra": "Construcción de losa para", "grupos": ["Cimentaciones", "Recubrimientos"],
            "servicios": ["OBRAS CIVILES", "PINTURA"],
        }})
        self.sesion.guardar.assert_not_called()
        with self.assertRaisesRegex(ValueError, "ya no está disponible"):
            self.ejecutar("preview", service="INVENTADO")
        plan = self.ejecutar("preview", service="OBRAS CIVILES")
        self.assertEqual(plan["subject"], "CONSTRUCCIÓN DE LOSA PARA CLIENTE")
        self.fila["Descripcion"] = plan["subject"]
        self.sesion.guardar.assert_not_called()
        recibo = self.ejecutar("send", service="OBRAS CIVILES", token=plan["token"], rates="file")
        self.assertEqual([linea["codigo"] for linea in recibo["lines"]], ["OBRAS CIVILES", "PINTURA", "OBRAS CIVILES"])
        self.sesion.guardar.assert_called_once()

    def test_crear_servicio_de_cabecera_y_tipo_de_cambio_explicito(self):
        self.configurar_creacion()
        hoja = self.libro.active
        hoja.insert_rows(1, 3)
        hoja["A1"] = "Servicio: Obras civiles"
        hoja["A2"] = "Moneda: USD"
        hoja["A3"] = "Tipo de cambio: 3.48"
        self.libro.save(self.origen)
        plan = self.ejecutar("preview")
        self.assertEqual((plan["subject"], plan["documentRate"], plan["fileTotal"]),
                         ("OBRAS CIVILES", "3.48", "522.00"))
        manual = self.ejecutar("preview", rate="3.50")
        self.assertNotIn("documentRate", manual)
        self.assertEqual(manual["fileTotal"], "525.00")
        hoja["A3"] = None
        self.libro.save(self.origen)
        self.assertTrue(self.ejecutar("preview")["required"]["needsRate"])
        self.sesion.guardar.assert_not_called()

    def test_crear_servicio_por_partida_y_procedimientos_sin_importes(self):
        self.configurar_creacion()
        hoja = self.libro.active
        hoja.insert_rows(1, 2)
        hoja["A1"] = "ESTRUCTURA DE COSTOS DETALLADO"
        hoja["A2"] = "Obra: Obra"
        hoja["G3"] = "Servicio"
        hoja["G4"] = "PINT"
        hoja["H3"] = "Código"
        hoja["H4"] = "ITEM-001"
        hoja.append([None, "Lijado"])
        hoja.append([None, "Segunda mano"])
        hoja.append([2, "Inspección", "UND", 1, 10, 10])
        self.libro.save(self.origen)
        plan = self.ejecutar("preview")
        recibo = self.ejecutar("send", token=plan["token"], rates="file")
        self.assertEqual(recibo["count"], 2)
        self.assertIn("LIJADO", recibo["lines"][0]["descripcion"])
        self.assertEqual([r["codigo"] for r in recibo["lines"]], ["PINTURA", "PINTURA"])

    def test_crear_planilla_de_oferta_comprueba_capitulos_y_porcentajes(self):
        self.configurar_creacion()
        hoja = self.libro.active
        hoja.delete_rows(1, hoja.max_row)
        for fila in [
            ["ESTRUCTURA DE COSTOS DE GRANALLADO Y PINTURA", "Fecha:", "01/01/2020"],
            ["PLANILLA DE PRESENTACIÓN DE OFERTA"],
            ["Fecha:", "10/12/2026"],
            ["Servicio:", "Hidrolavado y aplicación de pinturas"],
            ["N° de Partida", "Descrición de la partida", "Unidad", "Cantidad",
             "Precio Unitario S/", "Parcial S/", "Subtotal S/"],
            ["1.00.00", "Preparación", None, None, None, None, 150],
            ["1.00.01", "Montaje", "UND", 3, 50, 150],
            ["Costo directo S/", None, None, None, None, None, 150],
            ["Gastos generales S/", None, None, None, None, "10%", 15],
            ["Presupuesto total S/ sin IGV", None, None, None, None, None, 165, None, 48],
        ]:
            hoja.append(fila)
        self.libro.save(self.origen)
        plan = self.ejecutar("preview")
        self.assertEqual((plan["count"], plan["fileTotal"]), (1, "165.00"))
        hoja["G6"] = 155
        self.libro.save(self.origen)
        with self.assertRaisesRegex(ValueError, "subtotal del capítulo"):
            self.ejecutar("preview")
        hoja["G6"] = 150
        hoja["G9"] = 16
        self.libro.save(self.origen)
        with self.assertRaisesRegex(ValueError, "gastos generales.*1.00"):
            self.ejecutar("preview")
        self.sesion.guardar.assert_not_called()

    def test_crear_no_sustituye_un_codigo_invalido_por_la_cabecera(self):
        self.configurar_creacion()
        hoja = self.libro.active
        hoja.insert_rows(1)
        hoja["A1"] = "Servicio: Pintura"
        hoja["G2"] = "Código ERP"
        hoja["G3"] = "NO-EXISTE"
        self.libro.save(self.origen)
        with self.assertRaisesRegex(ValueError, "servicio de la partida 1"):
            self.ejecutar("preview")
        self.sesion.guardar.assert_not_called()

    def test_crear_confirmar_y_consultar_sin_repetir(self):
        self.assertTrue(self.ejecutar("preview")["required"]["needsSubject"])
        self.op["subject"] = "Obra"
        plan = self.ejecutar("preview")
        self.assertEqual(plan["fileTotal"], "150.00")
        self.sesion.guardar.assert_not_called()
        with self.assertRaisesRegex(ValueError, "cambió"):
            self.ejecutar("send", token="incorrecto", rates="file")
        self.sesion.guardar.assert_not_called()
        recibo = self.ejecutar("send", token=plan["token"], rates="file")
        self.assertTrue(recibo["verified"])
        self.assertEqual(recibo["lines"][0]["descripcion"], "MONTAJE")
        self.assertEqual(self.formulario["detalles[0][cantidad]"], ["3"])
        self.assertEqual(self.formulario["otros[0][precio]"], ["50"])
        self.assertEqual(recibo["total"], "150.00")
        with self.assertRaisesRegex(ValueError, "Ya existe"):
            self.ejecutar("send", token=plan["token"], rates="file")
        self.sesion.guardar.assert_called_once()
        with patch.object(puente, "leer_ficha", return_value={"amount": 150.0}):
            datos = puente.ejecutar(dict(action="history", scope="dashboard", code=recibo["code"],
                                         includeLines=True), self.sesion)
        self.assertEqual(datos[0]["lines"], recibo["lines"])
        self.sesion.historial_inicio.assert_not_called()
        self.sesion.listado.assert_called_with(codigo=recibo["code"])

    def test_archivo_modificado_invalida_el_plan(self):
        self.op["subject"] = "Obra"
        plan = self.ejecutar("preview")
        self.libro.active["B2"] = "Otro trabajo"
        self.libro.save(self.origen)
        with self.assertRaisesRegex(ValueError, "cambió"):
            self.ejecutar("send", token=plan["token"], rates="erp")
        self.sesion.guardar.assert_not_called()

    def test_unidades_del_catalogo_al_crear_y_confirmar(self):
        self.op["subject"] = "Obra"
        hoja = self.libro.active
        hoja["C1"] = "Und. Med."
        hoja["C2"] = "unid."
        hoja.append([2, "Tendido", "m", 2.5, 8, 20])
        hoja.append([3, "Soldador", "h.h.", 8, 25, 200])
        hoja.append([4, "Apoyo", "sC/D", 10, 2.15, 21.50])
        hoja.append([5, "Adicional", "JORNAL", 3, 10.125, 30.38])
        hoja.append([6, "Obra", "GLB", 2, 100, 200])
        hoja.append([7, "Muro", "m²", 4, 4, 16])
        self.libro.save(self.origen)
        original = self.origen.read_bytes()
        plan = self.ejecutar("preview")
        self.assertEqual((plan["squareMeters"], plan["globalized"], plan["erpTotal"]), (1, 3, "637.88"))
        self.assertEqual([(c["sourceUnit"], c["unit"]) for c in plan["unitChanges"]],
                         [("UNID.", "UND"), ("M", "M2"), ("H.H.", "GLB"), ("SC/D", "GLB"), ("JORNAL", "GLB")])
        self.sesion.guardar.assert_not_called()
        recibo = self.ejecutar("send", token=plan["token"], rates="file")
        self.assertEqual(recibo["total"], plan["fileTotal"])
        self.assertEqual(self.origen.read_bytes(), original)
        for i, (unidad, cantidad, precio) in enumerate([
            ("UND", "3", "50"), ("M2", "2.5", "8"), ("GLB", "1", "200"),
            ("GLB", "1", "21.5"), ("GLB", "1", "30.375"), ("GLB", "2", "100"), ("M2", "4", "4")
        ]):
            self.assertEqual(self.formulario[f"detalles[{i}][unidadMedida]"], [unidad])
            self.assertEqual(self.formulario[f"detalles[{i}][cantidad]"], [cantidad])
            self.assertEqual(self.formulario[f"otros[{i}][precio]"], [precio])

    def test_catalogo_vacio_sin_global_y_cambio_antes_de_enviar(self):
        self.op["subject"] = "Obra"
        self.libro.active["C2"] = "HH"
        self.libro.save(self.origen)
        plan = self.ejecutar("preview")
        for catalogo, mensaje in [([], "catálogo de unidades"), ([dict(Codigo="HH")], "global activa"),
                                  ([dict(Codigo="GLOBAL")], "cambió")]:
            self.sesion._datos.side_effect = {6: [dict(Nombre="SERVICIO", Codigo="SRV")], 7: catalogo}.__getitem__
            with self.subTest(catalogo=catalogo), self.assertRaisesRegex(ValueError, mensaje):
                self.ejecutar("send", token=plan["token"], rates="file")
        self.sesion.guardar.assert_not_called()

    def test_diferencias_de_importe_no_llegan_al_erp(self):
        self.libro.active.append(["Total", 550])
        self.libro.save(self.origen)
        with self.assertRaisesRegex(ValueError, "no cuadran"):
            self.ejecutar("preview")
        self.assertFalse(self.sesion.mock_calls)
