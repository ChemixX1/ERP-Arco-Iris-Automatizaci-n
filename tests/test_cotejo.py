import unittest
from cotiza.cotejo import comparar, leer_ficha


def _fila(nombre, precio):
    return dict(cantidad="1.00", precio=precio, agrupador=nombre, descripcion="ACERO",
                um="KG", codigo="OBRAS CIVILES")


class Cotejo(unittest.TestCase):
    def test_alinear_omision_y_repeticion(self):
        a,b,c = [_fila("OBRA",q) for q in ("10","20","30")]
        anterior=[a,a,c]
        cotejo=comparar({"partidas":[a,b,c,_fila("OTRO","40")]},{},anterior)
        self.assertEqual(cotejo["coinciden"],2)
        self.assertEqual(cotejo["grupos"],2)
        self.assertEqual(len(cotejo['filas']),4)
        self.assertEqual(cotejo["filas"][-1][2],c)

    def test_grupo_y_unidad_se_comparan_sin_copiarlos(self):
        fuente=_fila("VIGAS","4.60")
        ficha=dict(fuente,agrupador="ZAPATAS",um="M3")
        cotejo=comparar({"partidas":[fuente]},{},[ficha])
        self.assertEqual(cotejo["filas"][0][-1],"Grupo, UM")
        self.assertEqual(fuente["agrupador"],"VIGAS")
        self.assertEqual(ficha["agrupador"],"ZAPATAS")

    def test_rechaza_otra_cotizacion(self):
        contenido='<input value="CS-001-000123"><input id="Cliente" value="20111111111 / EMPRESA">'
        with self.assertRaisesRegex(ValueError,"código"):
            leer_ficha(contenido,"CS-001-000124","20111111111")
        with self.assertRaisesRegex(ValueError,"RUC"):
            leer_ficha(contenido,"CS-001-000123","20999999999")

