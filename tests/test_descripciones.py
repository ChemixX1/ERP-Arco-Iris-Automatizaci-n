from pathlib import Path
import unittest

from cotiza.descripciones import ordenar_descripcion, preparar_descripciones


class Descripciones(unittest.TestCase):
    def test_cortes_de_codigos_y_saltos_visualizacion(self):
        entrada=' PISO  "TF-\n00001"   UC-\r\n 02,UNIDAD \n (3-\n1X120MM2+1X70MM2(T)) '
        self.assertEqual(ordenar_descripcion(entrada),
                         'PISO "TF-00001" UC-02, UNIDAD (3-1X120MM2+1X70MM2(T))')
        self.assertEqual(ordenar_descripcion("SUMINISTRO -\n (PRUEBA)"),"SUMINISTRO - (PRUEBA)")

    def test_puntuacion(self):
        t = """F'C= 210 KG/CM2,Ø 3/8",  1,25 × 5.25 ± 3 % ,  IP42;PRUEBA
                ( VÁLVULAS  ),1.50 M² · 12"X12" N° 9  EE.TT.  C:A 1:4 18:30  °C"""
        self.assertEqual(ordenar_descripcion(t),
            """F'C= 210 KG/CM2, Ø 3/8", 1,25 × 5.25 ± 3 %, IP42; PRUEBA (VÁLVULAS), 1.50 M² · 12"X12" N° 9 EE.TT. C:A 1:4 18:30 °C""")

    def test_acentos_y_vinetas(self):
        self.assertEqual(ordenar_descripcion("  • REPARACIÓN   DE \n  PARED\n\n•  PINTURA "),
                         "• REPARACIÓN DE PARED\n• PINTURA")

    def test_parentesis_incompletos(self):
        doc={"cabecera":{}, "avisos":[], "partidas":[{"item":"3.01","descripcion":"AZUL (N"}]}
        preparar_descripciones(doc)
        self.assertIn("3.01",doc["avisos"][0])
        self.assertEqual(doc["partidas"][0]["descripcion"], "AZUL (N")

    def test_integridad_de_todas_las_partidas(self):
        from cotiza.pdf_erp import leer_pdf
        p=next(Path(__file__).resolve().parents[1].glob("CS-001-005631-067*.pdf"),None)
        if not p:
            self.skipTest("Sin el ejemplo comercial.")
        doc=leer_pdf(p)
        origen=[r["descripcion"] for r in doc["partidas"]]
        preparar_descripciones(doc)
        self.assertEqual(len(origen),417)
        for original,f in zip(origen,doc["partidas"],strict=True):
            actual=f["descripcion"]
            self.assertEqual("".join(original.split()),"".join(actual.split()),f["item"])
            self.assertEqual(actual," ".join(actual.split()),f["item"])
            self.assertEqual(ordenar_descripcion(actual),actual,f["item"])
        self.assertIn("06.01.04, 06.01.05",doc["avisos"][-1])
        self.assertIn("HILTI, ARANDELA",next(r['descripcion'] for r in doc['partidas'] if r['item']=='07.07.02'))

