"""Moneda del archivo en Completar. Las fichas y el envío se simulan en memoria."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from openpyxl import Workbook

import envio_directo as puente
from modelo_erp import CAMPOS


class MonedaTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.enterContext(patch.object(puente, "CARPETA", self.folder))
        self.enterContext(patch.object(puente, "conectar", side_effect=AssertionError("Sin red")))
        self.path = self.folder / "Costos.xlsx"
        self.book = Workbook()
        self.sheet = self.book.active
        self.sheet.append(["Item", "Descripción", "UM", "Cantidad", "Precio", "Parcial"])
        self.sheet.append([1, "Instalación de tablero", "UND", 3, 50, 150])
        self.sheet.append([2, "Pintura", "M2", 2, 25, 50])
        self.sheet.append(["Total", 200])
        self.book.save(self.path)
        self.session = Mock()
        self.session.ficha.return_value = (dict(Cliente=dict(Nombre="Empresa de prueba", NroDocumento="20123456789")), "Ficha")
        self.session._datos.side_effect = {6: [dict(Nombre="SERVICIO", Codigo="SRV")],
                                           7: [dict(Codigo="UND"), dict(Codigo="M2"), dict(Codigo="GLB")]}.__getitem__
        self.current = {**dict.fromkeys(CAMPOS, ""), "descripcion": "MONTAJE", "id": "42",
                        "detalles": [], "otros": []}
        self.enterContext(patch("modelo_erp.leer_actual", side_effect=lambda *_: deepcopy(self.current)))
        self.enterContext(patch("envio_directo.leer_actual", side_effect=lambda *_: deepcopy(self.current)))

    def request(self, action="preview", **params):
        options = dict(mode="completar", erpCode="42", service="SRV", currency="USD", rate="3,75")
        options.update(params)
        return puente.ejecutar(dict(action=action, source=str(self.path), options=options), self.session)

    def test_mismos_precios_en_vista_previa_y_formulario(self):
        self.sheet["E1"] = "Precio unitario (USD)"
        self.sheet["F1"] = "Parcial US$"
        self.sheet["E2"] = "US$ 50.00"
        self.sheet["F3"].number_format = '"$" #,##0.00'
        self.book.save(self.path)
        before = self.path.read_bytes()
        plan = self.request()
        self.assertEqual(plan["conversionRate"], "3.75")
        self.assertEqual(plan["conversion"]["usd"], "200.00")
        self.assertEqual(plan["conversion"]["pen"], "750.00")
        self.assertEqual(plan["erpTotal"], "750.00")
        self.session.guardar.assert_not_called()
        with self.assertRaisesRegex(ValueError, "cambió"):
            self.request("send", rate="3.80", rates="erp", token=plan["token"])
        self.session.guardar.assert_not_called()
        def save(model, body):
            self.current = deepcopy(model)
            self.form = parse_qs(body)
        self.session.guardar.side_effect = save
        receipt = self.request("send", rates="erp", token=plan["token"])
        self.assertEqual(receipt["total"], plan["erpTotal"])
        for i, line in enumerate(plan["conversion"]["lines"]):
            self.assertEqual(self.form[f"otros[{i}][precio]"], [line["pricePen"]])
            self.assertEqual(self.form[f"detalles[{i}][cantidad]"], [line["quantity"]])
        self.assertEqual(before, self.path.read_bytes())

    def test_soles_y_precios_sin_etiqueta(self):
        plan = self.request(currency="PEN", rate="")
        self.assertIsNone(plan["conversionRate"])
        self.assertEqual(plan["erpTotal"], "200.00")
        self.assertEqual(self.request(rate="3.7525")["erpTotal"], "750.50")
        self.assertEqual(self.request(currency="PEN", rate="3.75")["fileCurrency"], "PEN")

    def test_global_en_dolares_no_multiplica_dos_veces_y_no_duplica(self):
        self.sheet["C2"] = "HH"
        self.book.save(self.path)
        plan = self.request()
        self.assertEqual(plan["erpTotal"], "750.00")
        self.assertEqual((plan["conversion"]["usd"], plan["conversion"]["pen"]), ("200.00", "750.00"))
        line = plan["conversion"]["lines"][0]
        self.assertEqual((line["sourceQuantity"], line["sourceUnit"], line["priceUsd"]), ("3", "HH", "50"))
        self.assertEqual((line["quantity"], line["unit"], line["pricePen"]), ("1", "GLB", "562.5"))
        self.current.update(
            detalles=[dict(orden=0, agrupador="", descripcion="INSTALACIÓN DE TABLERO",
                           codigo="SERVICIO", cantidad="1", unidadMedida="GLB")],
            otros=[dict(orden=0, item=0, descripcion="Anterior", precio="562.50")])
        plan = self.request()
        self.assertEqual((plan["previous"], plan["count"]), (1, 2))
        self.assertNotIn("unitChanges", plan)
        self.assertEqual(plan["conversion"]["pen"], "187.50")
        self.current["otros"][0]["precio"] = "300"
        review = self.request()["review"]
        conflict = review["conflicts"][0]
        self.assertEqual(conflict["original"], dict(quantity="3", unit="HH"))
        self.assertEqual(conflict["source"]["um"], "GLB")
        kept = self.request(resolution=dict(key=review["key"], choices=["keep"]))
        self.assertNotIn("unitChanges", kept)
        self.assertEqual(kept["erpTotal"], "487.50")
        replaced = self.request(resolution=dict(key=review["key"], choices=["replace"]))
        self.assertEqual((replaced["globalized"], replaced["erpTotal"]), (1, "750.00"))
        self.session.guardar.assert_not_called()

    def test_archivo_en_dolares_no_se_convierte_dos_veces(self):
        self.sheet.insert_rows(1)
        self.sheet["A1"] = "Moneda: USD"
        self.sheet["B1"] = "Tipo de cambio: 3.25"
        self.book.save(self.path)
        self.assertEqual(self.request()["erpTotal"], "750.00")
        pendiente = self.request(currency="PEN", rate="")
        self.assertEqual(pendiente["required"]["needsRate"], True)
        self.assertEqual(pendiente["required"]["currency"], "USD")
        self.assertEqual(self.request(currency="PEN", rate="3.75")["erpTotal"], "750.00")

    def test_archivo_en_soles_ajusta_el_filtro(self):
        for cell, text in [("E1", "Precio S/"), ("F2", "S/ 150.00"), ("A4", "Total S/")]:
            original = self.sheet[cell].value
            self.sheet[cell] = text
            self.book.save(self.path)
            with self.subTest(cell=cell):
                plan = self.request()
                self.assertEqual(plan["fileCurrency"], "PEN")
                self.assertIsNone(plan["conversionRate"])
                self.assertEqual(plan["erpTotal"], "200.00")
            self.sheet[cell] = original
        self.sheet.insert_rows(1)
        self.sheet["A1"] = "Moneda: SOLES"
        self.book.save(self.path)
        plan = self.request()
        self.assertEqual(plan["fileCurrency"], "PEN")
        self.assertEqual(plan["erpTotal"], "200.00")
        self.session.guardar.assert_not_called()

    def test_rechaza_tasa_invalida_antes_del_erp(self):
        pendiente = self.request(rate="")
        self.assertEqual(pendiente["required"]["needsRate"], True)
        self.assertEqual(pendiente["required"]["currency"], "USD")
        for rate in ("0", "0.09", "10.01", "375", "3e2", "3,5.1", "3.12345678901"):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                self.request(rate=rate)
        self.assertEqual(self.request(currency="PEN", rate="3.75")["erpTotal"], "200.00")
        self.session.guardar.assert_not_called()

    def test_conservadas_no_se_convierten(self):
        self.current.update(
            detalles=[dict(orden=0, agrupador="", descripcion="INSTALACIÓN DE TABLERO",
                           codigo="SERVICIO", cantidad="3", unidadMedida="UND")],
            otros=[dict(orden=0, item=0, descripcion="Anterior", precio="125")])
        review = self.request()["review"]
        self.assertEqual(review["conversionRate"], "3.75")
        self.assertEqual(review["conflicts"][0]["source"]["precio"], "187.5")
        plan = self.request(resolution=dict(key=review["key"], choices=["keep"]))
        self.assertEqual(plan["conversion"]["usd"], "50.00")
        self.assertEqual(plan["conversion"]["pen"], "187.50")
        self.assertEqual(plan["erpTotal"], "562.50")
        plan = self.request(resolution=dict(key=review["key"], choices=["replace"]))
        self.assertEqual(plan["conversion"]["pen"], "750.00")
        self.assertEqual(plan["erpTotal"], "750.00")
        self.session.guardar.assert_not_called()
