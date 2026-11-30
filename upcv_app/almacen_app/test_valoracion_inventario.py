from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from io import BytesIO, StringIO
from threading import Barrier
from uuid import uuid4

from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import close_old_connections, connection, connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from pypdf import PdfReader

from .confirmacion_1h import confirmar_ingreso_form1h
from .disponibilidad import resumen_global_articulo
from .liberacion_division import liberar_stock_division
from .models import (
    AjusteValoracion, Articulo, AsignacionDetalleFactura, ConciliacionValoracion,
    Departamento, DetalleFactura, DetalleRequerimiento, DivisionAlmacen,
    DivisionArticulo, Kardex, Requerimiento, ReversionMovimiento, Serie,
    existencia_general_articulo, form1h,
)
from .valoracion_inventario import autorizar_ajuste, reconstruir, registrar_diferencia
from .views import generar_datos_libro_mayor


def ingreso(articulo, cantidad, precio, documento='F-VAL'):
    Serie.objects.get_or_create(serie='VAL', defaults={'numero_inicial': 1, 'numero_final': 100, 'activo': True})
    factura = form1h.objects.create(numero_factura=documento, estado='confirmado')
    detalle = DetalleFactura.objects.create(form1h=factura, articulo=articulo, cantidad=cantidad,
        precio_unitario=Decimal(precio), id_linea=1, renglon=int(articulo.renglon_presupuestario))
    return Kardex.objects.get(fuente_factura=detalle)


def salida(articulo, cantidad):
    return Kardex.objects.create(articulo=articulo, tipo_movimiento='SALIDA', cantidad=cantidad)


def admin():
    usuario = User.objects.create_user(username='admin_valoracion')
    grupo, _ = Group.objects.get_or_create(name='Administrador')
    usuario.groups.add(grupo)
    return usuario


def historico_675(articulo, usuario):
    primero = ingreso(articulo, 620, '30.00', 'F713539')
    primera_salida = salida(articulo, 620)
    original = ingreso(articulo, 1200, '20.80', 'F713546')
    segundo = ingreso(articulo, 60, '28.00', 'F713559')
    segunda_salida = salida(articulo, 60)
    inverso, = Kardex.objects.bulk_create([Kardex(
        articulo=articulo, tipo_movimiento='SALIDA', cantidad=1200, estado='reversion',
        movimiento_revertido=original, numero_kardex='KDX-000006',
        saldo_anterior=1200, saldo_actual=0,
    )])
    ids = [m.pk for m in [primero, primera_salida, original, segundo, segunda_salida, inverso]]
    fecha = timezone.now() - timedelta(days=7)
    for indice, pk in enumerate(ids):
        Kardex.objects.filter(pk=pk).update(valor_movimiento=None, fecha=fecha + timedelta(days=indice))
    Kardex.objects.filter(pk=original.pk).update(estado='revertido')
    return ReversionMovimiento.objects.create(
        movimiento_original=original, movimiento_reversion=inverso, tipo_reversion='INGRESO',
        articulo=articulo, cantidad=1200, realizado_por=usuario,
        justificacion='Anulación histórica documentada', documento_referencia='F713546',
    )


class ValoracionTests(TestCase):
    def setUp(self):
        self.articulo = Articulo.objects.create(codigo='675', nombre='Medalla 2.5" Dorada',
                                                renglon_presupuestario='294')
        self.usuario = admin()
        self.client.force_login(self.usuario)

    def revertir(self, mov):
        return self.client.post(reverse('almacen:crear_reversion', args=[mov.pk]),
                                {'justificacion': 'Corrección con respaldo documental'})

    def test_promedio_sin_redondear_unitario_y_cierre_al_agotar(self):
        primero = ingreso(self.articulo, 1200, '20.80')
        self.assertEqual(primero.valor_movimiento, Decimal('24960.00'))
        ingreso(self.articulo, 60, '28.00', 'F-2')
        mov = salida(self.articulo, 60)
        self.assertEqual(mov.valor_movimiento, Decimal('1268.57'))
        filas, _ = reconstruir(self.articulo.pk)
        self.assertEqual(filas[-1].precio_unitario, Decimal('21.14'))
        self.assertEqual(salida(self.articulo, 1200).valor_movimiento, Decimal('25371.43'))
        _, totales = reconstruir(self.articulo.pk)
        self.assertEqual(totales['saldo_final_unidades'], 0)
        self.assertEqual(totales['saldo_final_costo'], 0)
        self.assertFalse(ConciliacionValoracion.objects.exists())

    def test_confirmacion_asignacion_y_liberacion_no_duplican_valor(self):
        Serie.objects.create(serie='VAL', numero_inicial=1, numero_final=100, activo=True)
        documento = form1h.objects.create(numero_factura='F-BORRADOR')
        detalle = DetalleFactura.objects.create(
            form1h=documento, articulo=self.articulo, cantidad=12,
            precio_unitario=Decimal('0.00'), id_linea=1, renglon=294,
        )
        division = DivisionAlmacen.objects.create(nombre='División de prueba')
        self.assertEqual(reconstruir(self.articulo.pk)[1]['saldo_final_unidades'], 0)
        confirmar_ingreso_form1h(documento.pk, [(detalle.pk, division.pk, 12)], self.usuario)
        asignacion = DivisionArticulo.objects.get(articulo=self.articulo, division=division)
        liberar_stock_division(asignacion.pk, 4, 'Liberación administrativa', self.usuario, uuid4())
        departamento = Departamento.objects.create(nombre='Destino', id_departamento='VAL-D')
        AsignacionDetalleFactura.objects.create(articulo=self.articulo, destino=departamento, cantidad_asignada=2)
        anterior = resumen_global_articulo(self.articulo)
        self.assertEqual(anterior['comprometido'], 10)
        incidencia = ConciliacionValoracion.objects.get(tipo='sin_valor')
        autorizar_ajuste(incidencia.pk, self.usuario, 'Factura original', 'ACTA-D',
                         valor_documentado=Decimal('24.36'))
        self.assertEqual(resumen_global_articulo(self.articulo), anterior)
        self.assertEqual(Kardex.objects.count(), 1)
        self.assertEqual(reconstruir(self.articulo.pk)[1]['saldo_final_costo'], Decimal('24.36'))

    def test_reversion_de_ingreso_despues_de_otro_ingreso(self):
        primero = ingreso(self.articulo, 1200, '20.80')
        ingreso(self.articulo, 60, '28.00', 'F-2')
        self.assertEqual(self.revertir(primero).status_code, 302)
        ajuste_fisico = ReversionMovimiento.objects.get().movimiento_reversion
        self.assertEqual(ajuste_fisico.valor_movimiento, Decimal('24960.00'))
        _, totales = reconstruir(self.articulo.pk)
        self.assertEqual((totales['saldo_final_unidades'], totales['saldo_final_costo']), (60, 1680))

    def test_reversion_de_ingreso_con_despacho_previo_y_residuo_rechazada(self):
        original = ingreso(self.articulo, 1200, '20.80')
        ingreso(self.articulo, 60, '28.00', 'F-2')
        salida(self.articulo, 60)
        respuesta = self.revertir(original)
        self.assertContains(respuesta, 'requiere revisión documental')
        self.assertFalse(ReversionMovimiento.objects.exists())
        self.assertEqual(existencia_general_articulo(self.articulo), 1200)

    def test_reversion_de_salida_restituye_importe_exacto_y_es_idempotente(self):
        ingreso(self.articulo, 1200, '20.80')
        ingreso(self.articulo, 60, '28.00', 'F-2')
        despacho = salida(self.articulo, 60)
        self.assertEqual(self.revertir(despacho).status_code, 302)
        inverso = ReversionMovimiento.objects.get().movimiento_reversion
        self.assertEqual(inverso.valor_movimiento, Decimal('1268.57'))
        self.assertContains(self.revertir(despacho), 'Este movimiento ya fue revertido')
        self.assertEqual(existencia_general_articulo(self.articulo), 1260)

    def test_parciales_registran_deltas_inmutables(self):
        ingreso(self.articulo, 10, '1.00')
        departamento = Departamento.objects.create(nombre='Valorización', id_departamento='VAL')
        req = Requerimiento.objects.create(departamento=departamento, creado_por=self.usuario)
        detalle = DetalleRequerimiento.objects.create(requerimiento=req, articulo=self.articulo,
            cantidad=3, cantidad_despachada=1, estado='parcial')
        primero = Kardex.objects.get(fuente_despacho=detalle)
        ingreso(self.articulo, 3, '4.00', 'F-2')
        detalle.cantidad_despachada = 3
        detalle.estado = 'despachado'
        detalle.save()
        detalle.save()
        primero.refresh_from_db()
        self.assertEqual((primero.cantidad, primero.valor_movimiento), (1, Decimal('1.00')))
        ultimo = Kardex.objects.get(fuente_despacho=detalle, despacho_acumulado=3)
        self.assertEqual((ultimo.cantidad, ultimo.valor_movimiento), (2, Decimal('3.50')))
        self.assertEqual(existencia_general_articulo(self.articulo), 10)

    def test_caso_675_reportes_auditoria_y_ajuste_autorizado(self):
        reversion = historico_675(self.articulo, self.usuario)
        _, saldo = reconstruir(self.articulo.pk)
        self.assertEqual((saldo['saldo_final_unidades'], saldo['saldo_final_costo']), (0, Decimal('411.60')))
        self.assertEqual(saldo['total_costo_ingresos'], Decimal('45240.00'))
        self.assertEqual(saldo['total_costo_salidas'], Decimal('44828.40'))
        salida_comando = StringIO()
        call_command('auditar_valoracion_inventario', codigo='675', stdout=salida_comando)
        self.assertIn('Q411.60', salida_comando.getvalue())
        self.assertFalse(ConciliacionValoracion.objects.exists())
        call_command('auditar_valoracion_inventario', codigo='675', registrar=True, stdout=StringIO())
        incidencia = registrar_diferencia(self.articulo.pk)
        self.assertEqual(incidencia.diferencia, Decimal('411.60'))
        self.assertEqual(ConciliacionValoracion.objects.count(), 1)
        with self.assertRaises(ValidationError):
            ingreso(self.articulo, 1, '20.00', 'F-NUEVO')
        self.assertEqual(existencia_general_articulo(self.articulo), 0)
        lista = reverse('almacen:conciliaciones')
        detalle = reverse('almacen:detalle_conciliacion', args=[incidencia.pk])
        self.assertContains(self.client.get(lista, {'articulo': '675'}), 'Q411.60')
        self.assertContains(self.client.get(detalle), 'Autorizar ajuste')
        conciliacion_pdf = self.client.get(lista, {'exportar': 'pdf'})
        self.assertIn('411.60', PdfReader(BytesIO(conciliacion_pdf.content)).pages[0].extract_text())
        conciliacion_excel = self.client.get(lista, {'exportar': 'excel'})
        self.assertEqual(load_workbook(BytesIO(conciliacion_excel.content)).active['K2'].value, 411.60)

        visitante = User.objects.create_user(username='no_autoriza')
        with self.assertRaises(PermissionDenied):
            autorizar_ajuste(incidencia.pk, visitante, 'Respaldo', 'ACTA-1')
        self.client.force_login(visitante)
        self.assertEqual(self.client.post(detalle, {'justificacion': 'Respaldo', 'documento': 'ACTA-1'}).status_code, 302)
        self.assertFalse(AjusteValoracion.objects.exists())
        con_csrf = Client(enforce_csrf_checks=True)
        con_csrf.force_login(self.usuario)
        self.assertEqual(con_csrf.post(detalle, {}).status_code, 403)
        self.client.force_login(self.usuario)

        self.assertFalse(generar_datos_libro_mayor(articulo=self.articulo.pk)['filas'])
        self.assertEqual(self.client.post(detalle, {'justificacion': 'Respaldo aprobado',
                                                     'documento': 'ACTA-1'}).status_code, 302)
        ajuste = AjusteValoracion.objects.get()
        self.assertEqual((ajuste.anterior, ajuste.importe, ajuste.posterior),
                         (Decimal('411.60'), Decimal('-411.60'), Decimal('0.00')))
        with self.assertRaises(ValidationError):
            autorizar_ajuste(incidencia.pk, self.usuario, 'Respaldo', 'ACTA-1')
        self.assertEqual(Kardex.objects.filter(articulo=self.articulo).count(), 6)
        self.assertEqual(existencia_general_articulo(self.articulo), 0)
        reversion.refresh_from_db()
        self.assertEqual(reversion.justificacion, 'Anulación histórica documentada')

        web = self.client.get(reverse('almacen:historial_kardex', args=[self.articulo.pk]))
        self.assertContains(web, 'ACTA-1')
        pdf = self.client.get(reverse('almacen:exportar_kardex_pdf', args=[self.articulo.pk]))
        texto_pdf = '\n'.join(p.extract_text() for p in PdfReader(BytesIO(pdf.content)).pages)
        self.assertIn('ACTA-1', texto_pdf)
        excel = self.client.get(reverse('almacen:kardex_excel', args=[self.articulo.pk]))
        hoja = load_workbook(BytesIO(excel.content)).active
        self.assertEqual((hoja['I8'].value, hoja['J8'].value, hoja['K8'].value), (-411.60, 0, 0))

    def test_decisiones_auditadas_no_modifican_valor_ni_existencias(self):
        historico_675(self.articulo, self.usuario)
        incidencia = registrar_diferencia(self.articulo.pk)
        url = reverse('almacen:detalle_conciliacion', args=[incidencia.pk])
        for estado in ('revision', 'rechazada', 'revision'):
            self.assertEqual(self.client.post(url, {
                'accion': estado, 'documento': 'ACTA-R', 'justificacion': 'Validación administrativa',
            }).status_code, 302)
        self.assertEqual(list(incidencia.decisiones.values_list('estado', flat=True)),
                         ['revision', 'rechazada', 'revision'])
        self.assertEqual(reconstruir(self.articulo.pk)[1]['saldo_final_costo'], Decimal('411.60'))
        self.assertEqual(existencia_general_articulo(self.articulo), 0)
        self.assertFalse(AjusteValoracion.objects.exists())

    def test_ajuste_de_existencia_positiva_requiere_valor_documentado(self):
        ingreso(self.articulo, 12, '0.00')
        incidencia = ConciliacionValoracion.objects.get(tipo='sin_valor')
        with self.assertRaises(ValidationError):
            autorizar_ajuste(incidencia.pk, self.usuario, 'Factura original', 'ACTA-P')
        ajuste = autorizar_ajuste(incidencia.pk, self.usuario, 'Factura original', 'ACTA-P',
                                  valor_documentado=Decimal('24.36'))
        self.assertEqual(ajuste.posterior, Decimal('24.36'))
        self.assertEqual(existencia_general_articulo(self.articulo), 12)
        self.assertEqual(Kardex.objects.count(), 1)

    def test_libro_mayor_incluye_ajuste_en_renglon_admitido(self):
        self.articulo.renglon_presupuestario = '315'
        self.articulo.save(update_fields=['renglon_presupuestario'])
        historico_675(self.articulo, self.usuario)
        incidencia = registrar_diferencia(self.articulo.pk)
        autorizar_ajuste(incidencia.pk, self.usuario, 'Respaldo aprobado', 'ACTA-2')
        fila, = generar_datos_libro_mayor(articulo=self.articulo.pk)['filas']
        self.assertEqual(fila['ajustes_monto'], Decimal('-411.60'))
        self.assertEqual((fila['saldo_final_cantidad'], fila['saldo_final_monto']), (0, 0))
        pdf = self.client.get(reverse('almacen:libro_mayor_pdf'))
        self.assertIn('411.60', PdfReader(BytesIO(pdf.content)).pages[0].extract_text())
        excel = self.client.get(reverse('almacen:libro_mayor_excel'))
        self.assertEqual(load_workbook(BytesIO(excel.content)).active['N8'].value, -411.60)


class ConcurrenciaValoracionTests(TransactionTestCase):
    def ejecutar_juntos(self, accion):
        if connection.vendor != 'postgresql':
            self.skipTest('Esta prueba necesita bloqueos PostgreSQL.')
        barrera = Barrier(2, timeout=10)

        def worker():
            close_old_connections()
            try:
                barrera.wait()
                try:
                    accion()
                except ValidationError:
                    return False
                return True
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futuros = [pool.submit(worker) for _ in range(2)]
            return sorted(f.result(timeout=20) for f in futuros)

    def test_doble_ajuste_concurrente(self):
        articulo = Articulo.objects.create(codigo='675', nombre='Medalla', renglon_presupuestario='294')
        usuario = admin()
        historico_675(articulo, usuario)
        incidencia = registrar_diferencia(articulo.pk)
        resultado = self.ejecutar_juntos(lambda: autorizar_ajuste(
            incidencia.pk, usuario, 'Validación concurrente', 'ACTA-C'))
        self.assertEqual(resultado, [False, True])
        self.assertEqual(AjusteValoracion.objects.count(), 1)

    def test_despachos_concurrentes_no_sobrevenden(self):
        articulo = Articulo.objects.create(codigo='CON-2', nombre='Prueba', renglon_presupuestario='300')
        ingreso(articulo, 10, '2.00')
        resultado = self.ejecutar_juntos(lambda: salida(articulo, 7))
        self.assertEqual(resultado, [False, True])
        self.assertEqual(existencia_general_articulo(articulo), 3)
