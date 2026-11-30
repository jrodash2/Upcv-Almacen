from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO, StringIO
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connections
from django.test import TransactionTestCase
from django.urls import reverse
from openpyxl import load_workbook
from pypdf import PdfReader

from .cierre_historico_675 import ejecutar, estado_esquema, inspeccionar
from .models import (
    Articulo, CierreHistorico675, Departamento, DetalleFactura, DetalleRequerimiento,
    Kardex, Requerimiento, ReversionMovimiento, ValorMovimientoInventario, form1h,
)
from .views import _procesar_movimientos_kardex


def preparar_caso():
    usuario = User.objects.create_user(username='admin675', password='prueba-aislada')
    usuario.groups.add(Group.objects.get_or_create(name='Administrador')[0])
    articulo = Articulo.objects.create(codigo='675', nombre='Medalla de prueba')
    departamento = Departamento.objects.create(id_departamento='C675', nombre='Prueba')

    def ingreso(numero, cantidad, precio):
        factura = form1h.objects.create(numero_factura=f'F{numero}', numero_serie=numero, estado='confirmado')
        detalle = DetalleFactura.objects.create(
            form1h=factura, articulo=articulo, cantidad=cantidad,
            precio_unitario=Decimal(precio), renglon=294, id_linea=1,
        )
        movimiento = Kardex.objects.get(fuente_factura=detalle)
        ValorMovimientoInventario.objects.filter(movimiento=movimiento).delete()
        return movimiento

    def despacho(pk, cantidad):
        req = Requerimiento.objects.create(pk=pk, departamento=departamento, creado_por=usuario)
        detalle = DetalleRequerimiento.objects.create(
            requerimiento=req, articulo=articulo, cantidad=cantidad,
            cantidad_despachada=cantidad, estado='despachado',
        )
        ValorMovimientoInventario.objects.filter(movimiento__fuente_despacho=detalle).delete()

    ingreso(713539, 620, '30.00')
    despacho(867, 620)
    original = ingreso(713546, 1200, '20.80')
    ingreso(713559, 60, '28.00')
    despacho(884, 60)
    inverso = Kardex.objects.create(
        articulo=articulo, tipo_movimiento='SALIDA', cantidad=1200,
        estado='reversion', movimiento_revertido=original,
    )
    Kardex.objects.filter(pk=original.pk).update(estado='revertido')
    ReversionMovimiento.objects.create(
        articulo=articulo, tipo_reversion='INGRESO', cantidad=1200,
        movimiento_original=original, movimiento_reversion=inverso,
        justificacion='Reversión original', realizado_por=usuario,
    )
    return articulo, usuario


class CierreHistorico675Tests(TransactionTestCase):
    def setUp(self):
        self.articulo, self.usuario = preparar_caso()
        self.huella = inspeccionar(self.articulo, estado_esquema()[1])['huella']

    def aplicar(self):
        return ejecutar(self.usuario, 'ACTA-PRUEBA', 'Cierre monetario aislado', self.huella, True)

    def test_simulacion_comando_y_reportes(self):
        out = StringIO()
        call_command('conciliar_historico_675', stdout=out)
        self.assertIn('Q411.60 − Q411.60 = Q0.00', out.getvalue())
        self.assertFalse(CierreHistorico675.objects.exists())
        original = list(Kardex.objects.values())
        with patch('almacen_app.management.commands.conciliar_historico_675.getpass',
                   return_value='prueba-aislada'):
            call_command('conciliar_historico_675', ejecutar=True, usuario=self.usuario.username,
                         huella=self.huella, documento='ACTA-PRUEBA', justificacion='Cierre histórico',
                         fisico_verificado=True, stdout=out)
        self.assertIn('existente', self.aplicar())
        self.assertEqual(Kardex.objects.count(), 6)
        self.assertEqual(list(Kardex.objects.values()), original)
        filas, totales = _procesar_movimientos_kardex(self.articulo)
        self.assertEqual(filas[-1].precio_total, Decimal('24960.00'))
        self.assertEqual(totales['saldo_final_costo'], 0)
        self.assertEqual(ReversionMovimiento.objects.get().justificacion, 'Reversión original')
        self.client.force_login(self.usuario)
        args = [self.articulo.pk]
        web = self.client.get(reverse('almacen:historial_kardex', args=args))
        self.assertContains(web, 'Q0.00')
        self.assertEqual(len(web.context['movimientos']), 6)
        pdf = self.client.get(reverse('almacen:exportar_kardex_pdf', args=args))
        texto = ''.join(pagina.extract_text() for pagina in PdfReader(BytesIO(pdf.content)).pages)
        self.assertIn('Q0.00', texto)
        excel = self.client.get(reverse('almacen:exportar_kardex_excel', args=args))
        hoja = load_workbook(BytesIO(excel.content)).active
        self.assertEqual((hoja.max_row, hoja.max_column, hoja['I7'].value), (7, 11, 0))

    def test_cambio_de_evidencia_bloquea_y_rol_requerido(self):
        otro = User.objects.create_user(username='sin_rol')
        with self.assertRaises(ValidationError):
            ejecutar(otro, 'ACTA', 'Cierre', self.huella, True)
        ReversionMovimiento.objects.update(justificacion='Justificación cambiada')
        with self.assertRaisesMessage(ValidationError, 'La evidencia cambió'):
            self.aplicar()
        self.assertFalse(CierreHistorico675.objects.exists())

    def test_reintentos_concurrentes(self):
        barrera = Barrier(2, timeout=5)

        def intento():
            try:
                barrera.wait()
                return next(iter(self.aplicar()))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            tareas = [pool.submit(intento) for _ in range(2)]
            self.assertEqual(sorted(tarea.result(timeout=15) for tarea in tareas), ['creado', 'existente'])
        self.assertEqual(CierreHistorico675.objects.count(), 1)
