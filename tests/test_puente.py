"""Pruebas de envío desde un archivo real con un ERP en memoria, sin red ni credenciales."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from openpyxl import Workbook
import envio_directo as puente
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
