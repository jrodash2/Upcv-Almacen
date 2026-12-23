from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO, StringIO
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.db import connection, connections
from django.test import TransactionTestCase
from django.urls import reverse
from openpyxl import load_workbook
from pypdf import PdfReader

from .cierre_historico_675 import ejecutar, estado_esquema, inspeccionar
from .models import (
    Articulo, CierreHistorico675, CompensacionInventario, Departamento, DetalleFactura,
    DetalleRequerimiento, Kardex, Requerimiento, ReversionMovimiento, Serie,
    ValorMovimientoInventario, form1h,
)
from .views import _procesar_movimientos_kardex


def preparar_caso():
    usuario = User.objects.create_user(username='admin675', password='prueba-aislada')
    usuario.groups.add(Group.objects.get_or_create(name='Administrador')[0])
    articulo = Articulo.objects.create(codigo='675', nombre='Medalla de prueba')
    departamento = Departamento.objects.create(id_departamento='C675', nombre='Prueba')

    def ingreso(numero, cantidad, precio):
        factura = form1h.objects.create(numero_factura=f'F{numero}', numero_serie=numero, estado='confirmado',
                                        proveedor_nombre='Proveedor de medallas')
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
        observacion='Reversión original',
    )
    Kardex.objects.filter(pk=original.pk).update(estado='revertido')
    ReversionMovimiento.objects.create(
        articulo=articulo, tipo_reversion='INGRESO', cantidad=1200,
        movimiento_original=original, movimiento_reversion=inverso,
        justificacion='Reversión original', realizado_por=usuario,
    )
    return articulo, usuario


def preparar_ingreso_posterior(articulo, *, cantidad=1200, precio='20.80'):
    fechas = [(10, 30), (11, 4), (11, 4), (11, 13), (11, 26), (11, 30)]
    for movimiento, (mes, dia) in zip(Kardex.objects.filter(articulo=articulo), fechas, strict=True):
        Kardex.objects.filter(pk=movimiento.pk).update(
            fecha=datetime(2026, mes, dia, 15, tzinfo=timezone.utc),
        )
    serie = Serie.objects.create(serie='F', numero_inicial=713500, numero_final=713599)
    factura = form1h.objects.create(
        numero_factura='FACT-POSTERIOR', serie=serie, numero_serie=713580, estado='confirmado',
    )
    # Representar los datos ya registrados en IIS antes de la valoración preventiva.
    precio = Decimal(precio)
    detalle, = DetalleFactura.objects.bulk_create([DetalleFactura(
        form1h=factura, articulo=articulo, cantidad=cantidad,
        precio_unitario=precio, precio_total=cantidad * precio, renglon=294, id_linea=1,
    )])
    movimiento = Kardex.objects.create(
        articulo=articulo, tipo_movimiento='INGRESO', cantidad=cantidad, fuente_factura=detalle,
        observacion='Ingreso desde Form 1H F713580',
    )
    fecha = datetime(2026, 12, 3, 15, tzinfo=timezone.utc)
    Kardex.objects.filter(pk=movimiento.pk).update(fecha=fecha)
    ValorMovimientoInventario.objects.create(movimiento=movimiento, importe=detalle.precio_total,
                                            fecha_efectiva=fecha)
    return movimiento


class CierreHistorico675Tests(TransactionTestCase):
    def setUp(self):
        self.articulo, self.usuario = preparar_caso()
        self.huella = inspeccionar(self.articulo, estado_esquema()[1])['huella']

    def aplicar(self, *, conteo_fisico=0):
        return ejecutar(self.usuario, 'ACTA-PRUEBA', 'Cierre monetario aislado', self.huella, True,
                        conteo_fisico=conteo_fisico)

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
        self.assertEqual((hoja.max_row, hoja.max_column, hoja['O12'].value), (13, 17, 0))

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

    def test_ingreso_posterior_simulacion_ejecucion_y_reportes(self):
        posterior = preparar_ingreso_posterior(self.articulo)
        original = list(Kardex.objects.values())
        valores = list(ValorMovimientoInventario.objects.values())
        reversion = ReversionMovimiento.objects.get()
        out = StringIO()

        def inspeccionar_solo_lectura(articulo, tablas):
            with connection.cursor() as cursor:
                cursor.execute('SHOW transaction_read_only')
                self.assertEqual(cursor.fetchone(), ('on',))
            return inspeccionar(articulo, tablas)

        with patch('almacen_app.management.commands.conciliar_historico_675.inspeccionar',
                   side_effect=inspeccionar_solo_lectura):
            call_command('conciliar_historico_675', stdout=out)
        salida = out.getvalue()
        self.assertIn('Q411.60 − Q411.60 = Q0.00. Unidades antes y después: 0.', salida)
        self.assertIn('Q25,371.60 − Q411.60 = Q24,960.00. Unidades antes y después: 1,200.', salida)
        self.assertIn('1H F713580', salida)
        self.assertFalse(CierreHistorico675.objects.exists())
        self.assertEqual(list(Kardex.objects.values()), original)
        self.assertEqual(list(ValorMovimientoInventario.objects.values()), valores)

        huella_anterior = self.huella
        self.huella = salida.split('Huella de evidencia: ')[1].strip()
        self.assertNotEqual(self.huella, huella_anterior)
        with self.assertRaisesMessage(ValidationError, 'debe ser de 1,200 unidades'):
            self.aplicar()
        with patch('almacen_app.management.commands.conciliar_historico_675.getpass',
                   return_value='prueba-aislada'):
            call_command('conciliar_historico_675', ejecutar=True, usuario=self.usuario.username,
                         huella=self.huella, documento='ACTA-PRUEBA', justificacion='Cierre histórico',
                         fisico_verificado=True, conteo_fisico=1200, stdout=out)
        cierre = self.aplicar(conteo_fisico=1200)['existente']
        self.assertEqual(CierreHistorico675.objects.count(), 1)
        self.assertEqual(cierre.reversion_id, reversion.pk)
        self.assertEqual(cierre.importe, Decimal('-411.60'))
        self.assertEqual(list(Kardex.objects.values()), original)
        self.assertEqual(list(ValorMovimientoInventario.objects.values()), valores)
        reversion.refresh_from_db()
        self.assertEqual(reversion.justificacion, 'Reversión original')

        self.client.force_login(self.usuario)
        args = [self.articulo.pk]
        web = self.client.get(reverse('almacen:historial_kardex', args=args))
        self.assertContains(web, 'F713580')
        filas = web.context['movimientos']
        self.assertEqual(len(filas), 7)
        self.assertEqual(filas[5].pk, reversion.movimiento_reversion_id)
        self.assertEqual((filas[5].saldo_calculado, filas[5].saldo_costo_total), (0, 0))
        self.assertEqual(filas[6].pk, posterior.pk)
        self.assertEqual((filas[6].saldo_calculado, filas[6].saldo_costo_total), (1200, 24960))

        inventario = self.client.get(reverse('almacen:reporte_inventario_general'))
        self.assertEqual(inventario.context['filas'][0][-3:], ['1,200', 'Q20.80', 'Q24,960.00'])

        pdf = self.client.get(reverse('almacen:exportar_kardex_pdf', args=args))
        paginas = PdfReader(BytesIO(pdf.content)).pages
        self.assertEqual(len(paginas), 1)
        texto = ' '.join(paginas[0].extract_text().split())
        self.assertRegex(texto, r'6 30/11/2026 Salida Proveedor de medallas F713546 0 Q0\.00 Q0\.00 1,200 Q20\.80 '
                                  r'Q24,960\.0\s?0 0 Q0\.00 Q0\.00 Reversión original')
        self.assertRegex(texto, r'7 03/12/2026 Ingreso FACT-POSTERIOR 1,200 Q20\.80 Q24,960\.0\s?0 '
                                  r'0 Q0\.00 Q0\.00 1,200 Q20\.80 Q24,960\.0\s?0\s*Ingreso desde Form 1H F713580')
        parcial = self.client.post(reverse('almacen:exportar_kardex_pdf', args=args), {'lineas': [posterior.pk]})
        texto_parcial = PdfReader(BytesIO(parcial.content)).pages[0].extract_text()
        self.assertRegex(texto_parcial, r'VIENEN\s+0\s+Q0\.00\s+Q0\.00')
        self.assertNotIn('Reversión original', texto_parcial)

        excel = self.client.get(reverse('almacen:exportar_kardex_excel', args=args))
        hoja = load_workbook(BytesIO(excel.content)).active
        self.assertEqual((hoja.max_row, hoja.max_column), (14, 17))
        self.assertEqual([hoja[c].value for c in ('J12', 'K12', 'L12', 'M12', 'N12', 'O12')],
                         [1200, 20.8, 24960, 0, 0, 0])
        self.assertEqual(hoja['D12'].value, 'Proveedor de medallas')
        self.assertEqual([hoja[c].value for c in ('G13', 'H13', 'I13', 'M13', 'N13', 'O13')],
                         [1200, 20.8, 24960, 1200, 20.8, 24960])
        parcial_excel = self.client.post(reverse('almacen:exportar_kardex_excel', args=args), {'lineas': [posterior.pk]})
        hoja_parcial = load_workbook(BytesIO(parcial_excel.content)).active
        self.assertEqual([hoja_parcial[c].value for c in ('A7', 'M7', 'N7', 'O7')], ['VIENEN', 0, 0, 0])

    def test_cambio_documental_del_ingreso_invalida_huella(self):
        posterior = preparar_ingreso_posterior(self.articulo)
        self.huella = inspeccionar(self.articulo, estado_esquema()[1])['huella']
        form1h.objects.filter(pk=posterior.fuente_factura.form1h_id).update(numero_factura='FACT-CAMBIADA')
        with self.assertRaisesMessage(ValidationError, 'La evidencia cambió'):
            self.aplicar(conteo_fisico=1200)
        self.assertFalse(CierreHistorico675.objects.exists())

    def test_bloquea_salida_posterior_al_ingreso_admitido(self):
        preparar_ingreso_posterior(self.articulo)
        self.huella = inspeccionar(self.articulo, estado_esquema()[1])['huella']
        salida = Kardex.objects.create(articulo=self.articulo, tipo_movimiento='SALIDA', cantidad=1)
        Kardex.objects.filter(pk=salida.pk).update(fecha=datetime(2026, 12, 4, 15, tzinfo=timezone.utc))
        with self.assertRaisesMessage(CommandError, 'Hay movimientos posteriores distintos'):
            call_command('conciliar_historico_675', stdout=StringIO())
        with self.assertRaisesMessage(ValidationError, 'Hay movimientos posteriores distintos'):
            self.aplicar(conteo_fisico=1200)
        self.assertFalse(CierreHistorico675.objects.exists())

    def test_bloquea_ingreso_sin_confirmacion(self):
        posterior = preparar_ingreso_posterior(self.articulo)
        form1h.objects.filter(pk=posterior.fuente_factura.form1h_id).update(estado='borrador')
        with self.assertRaisesMessage(CommandError, 'fuera del Kardex confirmado'):
            call_command('conciliar_historico_675', stdout=StringIO())

    def test_bloquea_ingreso_sin_vinculo_documental(self):
        posterior = preparar_ingreso_posterior(self.articulo)
        Kardex.objects.filter(pk=posterior.pk).update(fuente_factura=None)
        with self.assertRaisesMessage(CommandError, 'Falta evidencia de un ingreso activo'):
            call_command('conciliar_historico_675', stdout=StringIO())

    def test_bloquea_cantidad_distinta_en_ingreso_posterior(self):
        preparar_ingreso_posterior(self.articulo, cantidad=1199)
        with self.assertRaisesMessage(CommandError, 'F713580 debe acreditar 1,200 unidades'):
            call_command('conciliar_historico_675', stdout=StringIO())

    def test_bloquea_existencia_actual_distinta_del_kardex(self):
        posterior = preparar_ingreso_posterior(self.articulo)
        DetalleFactura.objects.filter(pk=posterior.fuente_factura_id).update(cantidad=1199)
        with self.assertRaisesMessage(CommandError, 'La existencia actual del sistema no coincide'):
            call_command('conciliar_historico_675', stdout=StringIO())

    def test_bloquea_compensacion_previa(self):
        CompensacionInventario.objects.create(
            reversion=ReversionMovimiento.objects.get(), usuario=self.usuario, motivo='Ajuste previo',
            saldo_anterior=Decimal('411.60'), importe=Decimal('-411.60'), saldo_posterior=0,
        )
        with self.assertRaisesMessage(CommandError, 'Ya existe una compensación'):
            call_command('conciliar_historico_675', stdout=StringIO())
        with self.assertRaisesMessage(ValidationError, 'Ya existe una compensación'):
            self.aplicar()
        self.assertFalse(CierreHistorico675.objects.exists())
