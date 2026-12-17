import unittest
from cotiza.control import cambio, validar, leer
from cotiza.erp import autorizar, ORIGEN, NUEVO, coincidir
from pathlib import Path


def ejemplo():
    fila=dict(item="1.01",agrupador="Servicio",descripcion="Obra",codigo="PINTURA",
              um="M2",precio="1.01",cantidad="1.50",subtotal="1.52")
    return dict(cabecera=dict(gastos="8",utilidad="10"),partidas=[fila,fila.copy()],totales={})


class Control(unittest.TestCase):
    def test_conversion(self):
        self.assertEqual(str(cambio("3,58",True)),"3.6")
        self.assertEqual(str(cambio("3.52")),"3.52")
        for t in ("360","0","NaN",""):
            with self.assertRaises(ValueError):
                cambio(t)

    def test_repeticiones_y_redondeo(self):
        c=validar(ejemplo())
        self.assertEqual(c["parciales"],"3.04")
        self.assertEqual(c["calculado"]["subtotal"],"3.03")
        self.assertEqual(c["repetidas"],[(1,2)])

    def test_inconsistencia(self):
        doc=ejemplo()
        doc["partidas"][1]["subtotal"]="2.00"
        doc["totales"]["subtotal"]="9.03"
        c=validar(doc)
        self.assertEqual(c["diferencias"],[2])
        self.assertEqual(c["desvios"]["subtotal"],"-6.00")

    def test_campos(self):
        for campo,valor in [("cantidad","1,50"),("descripcion","<input>"),("um","")]:
            d=ejemplo()
            d["partidas"][0][campo]=valor
            with self.assertRaises(ValueError):
                validar(d)

    def test_lectura_exclusiva(self):
        self.assertTrue(autorizar("GET", ORIGEN+NUEVO))
        self.assertTrue(autorizar("GET", ORIGEN+"/Assets/js/site.js"))
        for url in (ORIGEN+NUEVO,ORIGEN+"/Account/Login",ORIGEN+"/Venta/CotizacionServicio/Editar"):
            for metodo in ["POST","PUT","DELETE","PATCH"]:
                self.assertFalse(autorizar(metodo,url))
        for url in (ORIGEN+"/Venta/CotizacionServicio/Editar/5631",ORIGEN+".ejemplo.com"+NUEVO,
                    "https://ejemplo.org/Assets/js/site.js"):
            self.assertFalse(autorizar("GET",url))

    def test_ambiguedad(self):
        self.assertIsNone(coincidir([{"Nombre":"ÁREA"},{"Nombre":"area"}],"Nombre","area"))

    def test_conelsur_si_disponible(self):
        p=next(Path(__file__).resolve().parents[1].glob("CS-001-005631-067*.pdf"),None)
        if not p:
            self.skipTest("Documento de integración no incluido.")
        d=leer(p)
        self.assertEqual(len(d["partidas"]),417)
        c=validar(d)
        self.assertEqual(c["parciales"],"3295845.59")
        self.assertEqual(c["calculado"]["subtotal"],"3295845.40")
        self.assertEqual(d["totales"]["subtotal"],"3313843.31")
        self.assertEqual(len(c["diferencias"]),23)
        self.assertEqual(c["calculado"]["total"],"4020931.39")

