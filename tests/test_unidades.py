"""Adaptación a los códigos del ERP sin conexión ni escrituras."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock

from cotiza.control import validar
from cotiza.destino import para_erp
from cotiza.erp import Sesion
from cotiza.unidades import UnidadesERP


def presupuesto(*unidades):
    return dict(cabecera=dict(moneda="SOLES", gastos="10", utilidad="5"), totales={}, avisos=[],
                partidas=[dict(descripcion="Prueba", um=um, cantidad="2.5", precio="4.05", subtotal="10.13")
                          for um in unidades])


class UnidadesTest(TestCase):
    def test_codigos_reales_alias_y_sin_confundir_magnitudes(self):
        catalogo = UnidadesERP([dict(Codigo=k) for k in ("M", "M²", "ML", "M3", "UNID.", "GLB", "KG/M2")])
        original = presupuesto("m", "m²", "m3", "ML", "und.", "unidad", "kg/m²", "kg", "glb")
        copia = deepcopy(original)
        doc = para_erp(original, catalogo)
        self.assertEqual(original, copia)
        self.assertEqual([f["um"] for f in doc["partidas"]],
                         ["M²", "M²", "M3", "ML", "UNID.", "UNID.", "KG/M2", "GLB", "GLB"])
        self.assertEqual([f["cantidad"] for f in doc["partidas"]], ["2.5"] * 7 + ["1", "2.5"])
        self.assertEqual(para_erp(original, catalogo, cambiar_m=False)["partidas"][0]["um"], "M")
        self.assertEqual(validar(original)["calculado"], validar(doc)["calculado"])

    def test_global_por_nombre_y_redondeo_solo_al_final(self):
        catalogo = UnidadesERP([dict(Codigo="G", Nombre="Global"), dict(Codigo="HH"), dict(Codigo="SC/D")])
        original = presupuesto("HH", "h.h.", "Horas hombre", "SC/D", "s c / d", "desconocida")
        doc = para_erp(original, catalogo)
        for f in doc["partidas"]:
            self.assertEqual((f["um"], f["cantidad"], f["precio"]), ("G", "1", "10.125"))
        self.assertEqual(validar(doc)["calculado"]["subtotal"], "60.75")
        self.assertEqual(validar(original)["calculado"], validar(doc)["calculado"])

    def test_catalogo_incompleto_no_se_utiliza_para_asignar_globales(self):
        sesion = Sesion.__new__(Sesion)
        sesion.catalogos = {}
        sesion._consulta = Mock(side_effect=['{"lista":[{"Codigo":"GLB"}],"totalRows":2}',
                                             '{"lista":[],"totalRows":2}'])
        with self.assertRaisesRegex(ValueError, "todo el catálogo"):
            sesion._datos(7)
        self.assertNotIn(7, sesion.catalogos)

    def test_misma_adaptacion_en_formulario_de_revision(self):
        sesion = Sesion.__new__(Sesion)
        sesion._datos = {6: [dict(Nombre="Obra", Codigo="OB")],
                         7: [dict(Codigo="GLB"), dict(Codigo="M2")]}.__getitem__
        sesion._cliente = Mock(return_value=dict(nombre="Cliente"))
        sesion._area = Mock(return_value=dict(nombre="Área"))
        resultado = sesion.preparar(presupuesto("HH", "M"), servicio="OB")
        self.assertEqual([(f["cantidad"], f["um"], f["precio"]) for f in resultado["filas"]],
                         [("1", "GLB", "10.125"), ("2.5", "M2", "4.05")])
