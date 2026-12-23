"""Pruebas sin red del historial de Inicio."""
from datetime import date
import unittest
from unittest.mock import Mock, patch

import importes_erp
from envio_directo import ejecutar
from conexion_erp import Conexion


def fila(indice, cliente="EMPRESA", numero="01234"):
    return dict(Id=indice, Codigo=f"CS-001-{indice:06d}", FechaRegistro=date.today().strftime("%d/%m/%Y 11:34 a.m."),
                Cliente=dict(Nombre=cliente, NroDocumento=numero), Estado="EMITIDO", Descripcion=None)


class HistorialInicioTest(unittest.TestCase):
    def setUp(self):
        self.sesion = object.__new__(Conexion)
        self.sesion._pagina = Mock()
        self.sesion.guardar = Mock(side_effect=AssertionError("Solo lectura"))
        sin_fichas = patch("envio_directo.completar_importes",
                           side_effect=lambda s, filas: [dict(amount=None, amountPending=True)] * len(filas))
        sin_fichas.start()
        self.addCleanup(sin_fichas.stop)

    def test_paginas_completas_y_datos_minimos(self):
        self.sesion._pagina.side_effect = [
            dict(totalRows=1001, lista=[fila(i) for i in range(1000)]),
            dict(totalRows=1001, lista=[fila(1000, "SEGUNDO", "9678")]),
        ]
        data = ejecutar(dict(action="history", scope="dashboard"), self.sesion)
        self.assertEqual(len(data), 1001)
        self.assertEqual(data[0]["clientKey"], data[999]["clientKey"])
        self.assertNotEqual(data[0]["clientKey"], data[-1]["clientKey"])
        self.assertEqual(set(data[0]), {"code", "clientKey", "state", "date", "client", "subject",
                                        "amount", "amountPending"})
        self.assertEqual(self.sesion._pagina.call_args.kwargs["pagina"], 2)
        self.sesion.guardar.assert_not_called()

    def test_historial_reciente_no_cambia_y_clave_estable(self):
        self.sesion.listado = Mock(return_value=[fila(10)])
        reciente = ejecutar(dict(action="history", scope="recent"), self.sesion)
        self.sesion.listado.assert_called_once_with(limite=50)
        self.sesion._pagina.return_value = dict(totalRows=2, lista=[fila(11, "OTRO", "5010"), fila(10)])
        todos = ejecutar(dict(action="history", scope="dashboard"), self.sesion)
        self.assertEqual(reciente[0], {k: todos[1][k] for k in reciente[0]})
        self.assertEqual(set(reciente[0]), {"code", "clientKey", "state", "date", "client", "subject"})

    def test_vacio_duplicados_y_corte(self):
        self.sesion._pagina.return_value = dict(totalRows=0, lista=None)
        self.assertEqual(self.sesion.historial_inicio(), [])
        for values in ([fila(1)], [fila(1), fila(1)]):
            self.sesion._pagina.return_value = dict(totalRows=2, lista=values)
            with self.assertRaisesRegex(ValueError, "incompleto"):
                self.sesion.historial_inicio()

    def test_no_acepta_registros_fuera_de_periodo(self):
        self.sesion._pagina.return_value = dict(totalRows=1, lista=[dict(fila(1),FechaRegistro="01/01/1999")])
        with self.assertRaisesRegex(ValueError, "período"):
            self.sesion.historial_inicio()


FICHA = """<html><body><form>
<input id="Id" value="{id}"><input id="Codigo" value="{codigo}">
<select id="TipoCambio"><option value="">SOLES</option><option value="1" {usd}>DOLARES_AMERICANOS</option></select>
<input id="Area" value="Servicios Industriales"><input id="Solicitante" value="  ANA   PEREZ ">
<select id="CondicionPago"><option value="3" selected>CREDITO_30_DIAS</option></select>
<input id="Total" value="{total}"><div id="TotalAfectoCambio">1,234.50</div>
</form></body></html>"""


class ImportesInicioTest(unittest.TestCase):
    def test_lee_total_y_cabecera(self):
        datos = importes_erp.leer_ficha(FICHA.format(id=7, codigo="CS-001-000007", usd="selected", total="4,296.06"), fila(7))
        self.assertEqual(datos, dict(amount=4296.06, currency="USD", area="Servicios Industriales",
                                     requester="ANA PEREZ", payment="Crédito 30 días", amountUsd=1234.5))
        with self.assertRaisesRegex(ValueError, "no coincide"):
            importes_erp.leer_ficha(FICHA.format(id=8, codigo="CS-001-000007", usd="", total="1"), fila(7))

    def test_cache_vigencia_y_plazo(self):
        hoy = date.today()
        self.assertTrue(importes_erp.vigente(dict(estado="APROBADO", leido=0), dict(fila(1), Estado="APROBADO"), 1e10))
        self.assertFalse(importes_erp.vigente(dict(estado="EMITIDO", leido=0), dict(fila(1), Estado="APROBADO"), 1e10))
        self.assertFalse(importes_erp.vigente(dict(estado="EMITIDO", leido=0), fila(1), 601, hoy))
        self.assertTrue(importes_erp.vigente(dict(estado="EMITIDO", leido=0), fila(1), 599, hoy))

    def test_completa_y_guarda_sin_escribir_en_erp(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as carpeta, \
                patch.object(importes_erp, "CARPETA", Path(carpeta)), \
                patch.object(importes_erp, "ARCHIVO", Path(carpeta)/"importes.json"):
            sesion = Mock()
            paginas = {f"/Venta/CotizacionServicio/Editar/{i}": FICHA.format(id=i, codigo=f"CS-001-{i:06d}", usd="", total=str(i*100))
                       for i in (1, 2)}
            sesion._consulta.side_effect = lambda ruta: paginas[ruta]
            filas = [fila(1), fila(2)]
            datos = importes_erp.completar_importes(sesion, filas)
            self.assertEqual([d["amount"] for d in datos], [100.0, 200.0])
            self.assertEqual({d["amountPending"] for d in datos}, {False})
            sesion.guardar.assert_not_called()
            sesion._consulta.reset_mock()
            importes_erp.completar_importes(sesion, filas)
            sesion._consulta.assert_not_called()
