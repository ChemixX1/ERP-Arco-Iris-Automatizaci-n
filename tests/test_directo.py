"""Pruebas de escritura con sustitutos en memoria. Nunca usan el servidor."""
import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from envio_directo import ejecutar, enviar
from cotiza.erp import Sesion
from modelo_erp import preparar, otros_guardados, RevisionPendiente


class DirectoTest(unittest.TestCase):
    def setUp(self):
        self.doc = dict(cabecera=dict(cliente="Cliente - Planta",descripcion="Reparación de equipo",
            gastos="10",utilidad="10",moneda="SOLES"),totales={},avisos=[],partidas=[
                dict(item="1.1",agrupador="Inicio",descripcion="Movilización",codigo="",cantidad="1",um="GLB",precio="800",subtotal="800"),
                dict(item="1.2",agrupador="Inicio",descripcion="Nuevo",codigo="",cantidad="2",um="GLB",precio="50",subtotal="100")])
        self.reg = dict(Cliente=dict(Nombre="Cliente S.A.", NroDocumento="20123456789"))
        self.actual = dict(id="42",descripcion="REPARACIÓN DE EQUIPO",tipoCambio="",condicionPago="3",
            areaId="9",clienteId="12",costoIndirecto="0",utilidad="0",descuento="0",observacion="Se conserva",
            detalles=[dict(orden=0,agrupador="INICIO",descripcion="MOVILIZACIÓN",cantidad="1.00",unidadMedida="GLB",codigo="OBRAS CIVILES")],
            otros=[dict(orden=0,item=0,descripcion="Origen",precio="800.00")])
        self.s = Mock()
        self.s.ficha.return_value = (self.reg,"HTML simulado")
        self.s._datos.side_effect = {6: [dict(Nombre="OBRAS CIVILES", Codigo="OBCI")],
                                     7: [dict(Codigo="GLB"), dict(Codigo="UND.")]}.__getitem__
        self.op = dict(mode="completar",erpCode="000042")
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.parche=patch("modelo_erp.leer_actual",side_effect=lambda *args:deepcopy(self.actual))
        self.parche.start()
        self.addCleanup(self.parche.stop)

    def test_completar_sin_reemplazar_y_no_duplicar(self):
        plan=preparar(self.s,self.doc,self.op)
        vista,m,archivo,_=plan
        self.assertEqual((vista["previous"],vista["count"],vista["erpTotal"],vista["fileTotal"]),(1,2,"900.00","1080.00"))
        self.assertEqual(m["otros"][0],self.actual["otros"][0])
        self.s.guardar.assert_not_called()
        opciones=dict(token=vista["token"], rates="file")
        with patch("envio_directo.leer_actual",return_value=self.actual),patch("envio_directo.verificar",return_value=True):
            self.assertTrue(enviar(self.s,plan,opciones,self.path)["verified"])
            with self.assertRaisesRegex(ValueError,"pendiente"):
                enviar(self.s,plan,opciones,self.path)
        self.s.guardar.assert_called_once()
        modelo,cuerpo=self.s.guardar.call_args.args
        self.assertEqual(modelo["observacion"],"Se conserva")
        self.assertEqual(modelo["costoIndirecto"],"10")
        self.assertEqual(parse_qs(cuerpo)["detalles[1][codigo]"],["OBRAS CIVILES"])

    def test_cambio_o_destino_diferente(self):
        plan=preparar(self.s,self.doc,self.op)
        with self.assertRaisesRegex(ValueError,"cambió"):
            enviar(self.s,plan,dict(token="otro",rates="erp"),self.path)
        self.actual["utilidad"]="5"
        with patch("envio_directo.leer_actual",return_value=self.actual),self.assertRaisesRegex(ValueError,"cambió"):
            enviar(self.s,plan,dict(token=plan[0]["token"],rates="erp"),self.path)
        self.doc["partidas"][0]["descripcion"]="Otra"
        with self.assertRaises(RevisionPendiente) as diferencia:
            preparar(self.s,self.doc,self.op)
        self.assertEqual(diferencia.exception.datos["conflicts"][0]["source"]["descripcion"],"OTRA")
        self.s.guardar.assert_not_called()

    def test_destino_elegido_y_solo_texto_nuevo_en_mayusculas(self):
        self.doc["cabecera"].update(codigo="CS-001-123456", cliente="Otro cliente", ruc="20000000000",
                                     descripcion="Otra obra")
        self.doc["partidas"][1].update(descripcion="Instalación de cañerías", agrupador="Área de conexión", um="und.")
        fuente = deepcopy(self.doc)
        vista, m, _, ruc = preparar(self.s, self.doc, self.op)
        self.s.ficha.assert_called_once_with("CS-001-000042")
        self.assertEqual(vista["client"], self.reg["Cliente"]["Nombre"])
        self.assertEqual(ruc, self.reg["Cliente"]["NroDocumento"])
        self.assertEqual(m["descripcion"], self.actual["descripcion"])
        self.assertEqual(m["otros"][0], self.actual["otros"][0])
        self.assertEqual(m["detalles"][1]["descripcion"], "INSTALACIÓN DE CAÑERÍAS")
        self.assertEqual(m["otros"][1]["descripcion"], "INSTALACIÓN DE CAÑERÍAS")
        self.assertEqual(m["detalles"][1]["agrupador"], "ÁREA DE CONEXIÓN")
        self.assertEqual(m["detalles"][1]["unidadMedida"], "UND.")
        self.assertEqual(self.doc, fuente)
        self.s.guardar.assert_not_called()

    def test_crear_con_ruc_manual_y_codigo_en_archivo(self):
        self.doc["cabecera"].update(codigo="CS-001-000777", ruc="20000000000",
                                    solicitante="José", observacion="Revisión", area="Servicios")
        opciones = dict(mode="crear", ruc="20123456789", service="OBCI")
        self.s._cliente.return_value = dict(id=2,nombre="Cliente ERP",nrodocumento=opciones["ruc"])
        self.s._area.return_value = dict(id=3)
        blanco = dict(detalles=[],otros=[],descuento="0",condicionPago="3")
        with patch("modelo_erp.cabecera", return_value=(None,blanco)):
            vista,m,_,_ = preparar(self.s,self.doc,opciones)
        self.assertEqual(self.s._cliente.call_args.args[0]["ruc"], opciones["ruc"])
        self.assertEqual(vista["code"], "")
        self.assertEqual(m["descripcion"], "REPARACIÓN DE EQUIPO")
        self.assertEqual(m["solicitante"], "JOSÉ")
        self.assertEqual(m["observacion"], "REVISIÓN")
        self.s.ficha.assert_not_called()
        self.s.guardar.assert_not_called()

    def preparar_empresa(self, empresa):
        self.s._area.return_value = dict(id=3)
        blanco = dict(detalles=[], otros=[], descuento="0", condicionPago="3")
        with patch("modelo_erp.cabecera", return_value=(None, blanco)):
            return preparar(self.s, self.doc, dict(mode="crear", company=empresa, ruc="", service="OBCI"))

    def test_crear_busca_por_empresa_o_ruc_sin_alterar_el_archivo(self):
        self.doc["cabecera"].pop("cliente")
        original = deepcopy(self.doc)
        self.s._cliente.return_value = dict(id=2, nombre="Taller Perú", nrodocumento="20123456789")
        for empresa, filtro in ((" Taller Perú ", {"cliente": "Taller Perú"}),
                                ("20123456789", {"ruc": "20123456789"})):
            with self.subTest(empresa=empresa):
                vista, modelo, _, ruc = self.preparar_empresa(empresa)
                self.s._cliente.assert_called_with(filtro)
                self.assertEqual((vista["client"], modelo["clienteId"], ruc), ("Taller Perú", "2", "20123456789"))
                self.assertEqual(self.doc, original)
        self.s.guardar.assert_not_called()

    def test_crear_detecta_cliente_distinto_y_ruc_incompleto(self):
        self.s._cliente.return_value = dict(id=2, nombre="Taller Perú", nrodocumento="20123456789")
        with self.assertRaisesRegex(ValueError, "11 dígitos"):
            self.preparar_empresa("201234")
        self.s._cliente.assert_not_called()
        with self.assertRaisesRegex(ValueError, "no coincide"):
            self.preparar_empresa("20123456789")
        self.doc["cabecera"].update(cliente="TALLER PERU", ruc="20000000000")
        with self.assertRaisesRegex(ValueError, "no coincide"):
            self.preparar_empresa("Taller Perú")
        self.doc["cabecera"]["ruc"] = "20123456789"
        self.assertEqual(self.preparar_empresa("Taller Perú")[0]["client"], "Taller Perú")
        self.s.guardar.assert_not_called()

    def test_crear_rechaza_homonimos_en_paginas_distintas(self):
        sesion = Sesion.__new__(Sesion)
        sesion._consulta = Mock(side_effect=[
            json.dumps({"lista": [dict(Id=i, Nombre="Taller Perú", NroDocumento=str(20000000000 + i))],
                        "totalRows": 2}) for i in (1, 2)
        ])
        self.s._cliente = sesion._cliente
        self.doc["cabecera"].pop("cliente")
        with self.assertRaisesRegex(ValueError, "coincidencia única"):
            self.preparar_empresa("Taller Perú")
        self.assertEqual(sesion._consulta.call_count, 2)
        self.s.guardar.assert_not_called()

    def test_dolares_con_tipo_de_cambio_de_la_ficha(self):
        self.doc["cabecera"].update(moneda="DOLARES_AMERICANOS", moneda_origen="USD")
        self.actual.update(detalles=[], otros=[], tipoCambio="1", valorCambio="3.50")
        op = dict(self.op, service="OBCI")
        vista,m,_,_ = preparar(self.s,self.doc,op)
        self.assertEqual(vista["conversionRate"], "3.50")
        self.assertEqual(vista["erpTotal"], "3150.00")
        self.assertEqual(m["otros"][0]["precio"], "2800")
        self.actual.update(tipoCambio="", valorCambio="")
        with self.assertRaisesRegex(ValueError,"tipo de cambio"):
            preparar(self.s,self.doc,op)
        self.doc["cabecera"]["valor_cambio"]="3.50"
        self.assertEqual(preparar(self.s,self.doc,op)[0]["erpTotal"], "3150.00")

    def test_vista_previa_pide_datos_faltantes_sin_enviar(self):
        self.actual.update(detalles=[],otros=[])
        self.doc["cabecera"].update(moneda="DOLARES_AMERICANOS",moneda_origen="USD")
        datos=dict(action="preview",source="prueba.xls",options=self.op)
        with patch("envio_directo.leer",return_value=self.doc):
            vista=ejecutar(datos,self.s)
            self.assertEqual(vista, {"required":{"needsRate":True,"services":["OBRAS CIVILES"]}})
            self.op.update(service="OBRAS CIVILES",rate="3.50")
            vista=ejecutar(datos,self.s)
            self.assertEqual(vista["erpTotal"],"3150.00")
            self.assertEqual(vista["count"],2)
            self.s.guardar.assert_not_called()

    def test_resolver_partidas_distintas_y_agregar_el_resto(self):
        self.doc["partidas"][0].update(descripcion="Conexión nueva",precio="700",subtotal="700")
        with self.assertRaises(RevisionPendiente) as err:
            preparar(self.s,self.doc,self.op)
        revision=err.exception.datos
        self.assertEqual((revision["matched"],revision["newCount"]),(0,1))
        for accion,cuenta,parciales,primera in (
            ("keep",2,"900.00","MOVILIZACIÓN"),
            ("replace",2,"800.00","CONEXIÓN NUEVA"),
            ("append",3,"1600.00","MOVILIZACIÓN"),
        ):
            op=dict(self.op,resolution=dict(key=revision["key"],choices=[accion]))
            vista,m,_,_=preparar(self.s,self.doc,op)
            self.assertEqual(vista["count"],cuenta)
            self.assertEqual(vista["erpTotal"],parciales)
            self.assertEqual(m["detalles"][0]["descripcion"],primera)
            self.assertEqual(m["detalles"][-1]["descripcion"],"NUEVO")
            self.assertEqual([f["orden"] for f in m["otros"]],list(range(cuenta)))
            self.assertEqual(vista["kept"],int(accion=="keep"))
            self.assertEqual(vista["updated"],int(accion=="replace"))
        self.s.guardar.assert_not_called()

    def test_reemplazo_sin_nuevas_y_cambio_durante_revision(self):
        self.doc["partidas"]=self.doc["partidas"][1:]
        with self.assertRaises(RevisionPendiente) as err:
            preparar(self.s,self.doc,self.op)
        op=dict(self.op,resolution=dict(key=err.exception.datos["key"],choices=["replace"]))
        plan=preparar(self.s,self.doc,op)
        self.assertEqual((plan[0]["count"],plan[0]["updated"],plan[0]["erpTotal"]),(1,1,"100.00"))
        with patch("envio_directo.leer_actual",return_value=self.actual),patch("envio_directo.verificar",return_value=True):
            envio=enviar(self.s,plan,dict(token=plan[0]["token"],rates="erp"),self.path)
            self.assertTrue(envio["verified"])
        self.s.guardar.assert_called_once()
        self.actual["observacion"]="Cambió la ficha"
        with self.assertRaises(RevisionPendiente):
            preparar(self.s,self.doc,op)

    def test_mismo_contenido_en_otro_orden_y_partidas_repetidas(self):
        original=deepcopy(self.doc["partidas"][0])
        self.doc["partidas"].reverse()
        vista,m,_,_=preparar(self.s,self.doc,self.op)
        self.assertEqual([f["descripcion"] for f in m["detalles"]],["MOVILIZACIÓN","NUEVO"])
        self.actual=m
        vista,_,_,_=preparar(self.s,self.doc,self.op)
        self.assertEqual(vista["previous"],vista["count"])
        self.doc["partidas"].append(original)
        vista,m,_,_=preparar(self.s,self.doc,self.op)
        self.assertEqual((vista["previous"],vista["count"]),(2,3))
        self.assertEqual(m["detalles"][-1]["descripcion"],"MOVILIZACIÓN")
        self.doc["partidas"]=[original]
        vista,m,_,_=preparar(self.s,self.doc,self.op)
        self.assertEqual((vista["previous"],vista["count"]),(2,2))
        self.assertEqual(m,self.actual)

    def test_red_incierta_no_reintenta(self):
        plan=preparar(self.s,self.doc,self.op)
        self.s.guardar.side_effect=TimeoutError()
        with patch("envio_directo.leer_actual",return_value=self.actual):
            for error in ("sin confirmar","pendiente"):
                with self.assertRaisesRegex(ValueError,error):
                    enviar(self.s,plan,dict(token=plan[0]["token"],rates="erp"),self.path)
        self.s.guardar.assert_called_once()

    def test_desgloses(self):
        with self.assertRaisesRegex(ValueError,"desgloses"):
            otros_guardados("Detalles: [{id: '1', cargos:[{precio:900}]}], ObtenerModelo: function(){}",1)

    def test_unidad_retirada_no_se_reenvia_ni_se_modifica_sin_elegir(self):
        self.actual["detalles"][0]["unidadMedida"] = "HH"
        self.doc["partidas"][0].update(um="HH", cantidad="8", precio="100")
        with self.assertRaises(RevisionPendiente) as err:
            preparar(self.s, self.doc, self.op)
        resolution = dict(key=err.exception.datos["key"], choices=["keep"])
        with self.assertRaisesRegex(ValueError, "unidad HH"):
            preparar(self.s, self.doc, dict(self.op, resolution=resolution))
        resolution.update(choices=["replace"])
        vista, modelo, _, _ = preparar(self.s, self.doc, dict(self.op, resolution=resolution))
        self.assertEqual(vista["erpTotal"], "900.00")
        self.assertEqual(modelo["detalles"][0]["unidadMedida"], "GLB")
        self.assertEqual(self.actual["detalles"][0]["unidadMedida"], "HH")
        self.s.guardar.assert_not_called()
