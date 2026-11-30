from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.db import connections
from django.test import TransactionTestCase
from django.urls import reverse

from .cierre_historico_675 import ejecutar, estado_esquema, inspeccionar
from .models import (
    Articulo, CompensacionInventario, Departamento, DetalleFactura, DetalleRequerimiento,
    Kardex, Requerimiento, ReversionMovimiento, ValorMovimientoInventario, form1h,
)
from .test_cierre_historico_675 import preparar_caso
from .valoracion_inventario import reconstruir
from .views import generar_datos_libro_mayor


class ValoracionPreventivaTests(TransactionTestCase):
    def setUp(self):
        self.admin = User.objects.create_user(username='valoracion')
        self.admin.groups.add(Group.objects.get_or_create(name='Administrador')[0])
        self.articulo = Articulo.objects.create(codigo='VAL', nombre='Prueba', renglon_presupuestario='315')
        depto = Departamento.objects.create(id_departamento='VAL', nombre='Pruebas')
        self.requerimiento = Requerimiento.objects.create(departamento=depto, creado_por=self.admin)
        self.client.force_login(self.admin)

    def ingreso(self, numero, cantidad, precio, articulo=None):
        documento = form1h.objects.create(estado='confirmado', numero_factura=str(numero), numero_serie=numero)
        detalle = DetalleFactura.objects.create(
            form1h=documento, articulo=articulo or self.articulo, cantidad=cantidad,
            precio_unitario=Decimal(precio), id_linea=1, renglon=315,
        )
        return Kardex.objects.get(fuente_factura=detalle)

    def despacho(self, cantidad, total):
        return DetalleRequerimiento.objects.create(
            requerimiento=self.requerimiento, articulo=self.articulo, cantidad=total,
            cantidad_despachada=cantidad, estado='parcial' if cantidad < total else 'despachado',
        )

    def saldo(self):
        return reconstruir(self.articulo)[1]['saldo_final_costo']

    def test_promedio_parcial_agotamiento_y_reintento(self):
        self.ingreso(1, 1200, '20.80')
        self.ingreso(2, 60, '28.00')
        self.assertEqual(self.saldo(), Decimal('26640.00'))
        detalle = self.despacho(60, 1260)
        primero = ValorMovimientoInventario.objects.get(movimiento__fuente_despacho=detalle)
        self.assertEqual(primero.importe, Decimal('1268.57'))
        detalle.cantidad_despachada = 1260
        detalle.estado = 'despachado'
        detalle.save()
        detalle.save()
        self.assertEqual(list(ValorMovimientoInventario.objects.filter(
            movimiento__fuente_despacho=detalle).order_by('pk').values_list('importe', flat=True)),
            [Decimal('1268.57'), Decimal('25371.43')])
        self.assertEqual(self.saldo(), 0)

    def test_reversion_residual_con_importe_original_y_sin_fila_extra(self):
        ingreso = self.ingreso(1, 1200, '20.80')
        self.ingreso(2, 60, '28.00')
        self.despacho(60, 60)
        url = reverse('almacen:crear_reversion', args=[ingreso.pk])
        datos = {'justificacion': 'Corrección documentada en prueba aislada'}
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.assertEqual(self.client.post(url, datos).status_code, 200)
        reversion = ReversionMovimiento.objects.get(movimiento_original=ingreso)
        self.assertEqual(reversion.movimiento_reversion.valoracion_nueva.importe, Decimal('24960.00'))
        ajuste = CompensacionInventario.objects.get(reversion=reversion)
        self.assertEqual(ajuste.importe, Decimal('-411.43'))
        self.assertEqual(ajuste.usuario, self.admin)
        self.assertEqual(Kardex.objects.filter(articulo=self.articulo).count(), 4)
        self.assertEqual(self.saldo(), 0)
        fila, = generar_datos_libro_mayor(articulo=self.articulo.pk)['filas']
        self.assertEqual(fila['saldo_final_monto'], 0)

    def test_diferencia_previa_impide_escritura(self):
        self.ingreso(1, 10, '2.00')
        Kardex.objects.filter(articulo=self.articulo).update(cantidad=9)
        with self.assertRaisesMessage(ValidationError, 'existencia física difiere'):
            self.despacho(2, 2)
        self.assertFalse(DetalleRequerimiento.objects.exists())
        self.assertEqual(Kardex.objects.filter(articulo=self.articulo).count(), 1)

    def test_despachos_concurrentes_respetan_stock(self):
        self.ingreso(1, 10, '2.00')
        barrera = Barrier(2, timeout=5)

        def intentar():
            try:
                barrera.wait()
                self.despacho(7, 7)
            except ValidationError:
                return False
            finally:
                connections.close_all()
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            tareas = [pool.submit(intentar) for _ in range(2)]
            self.assertEqual(sorted(t.result(timeout=15) for t in tareas), [False, True])
        self.assertEqual(self.saldo(), Decimal('6.00'))

    def test_cierre_675_se_conserva_al_reabrir_existencia(self):
        articulo, administrador = preparar_caso()
        diagnostico = inspeccionar(articulo, estado_esquema()[1])
        self.assertEqual(diagnostico['saldo'], Decimal('411.60'))
        ejecutar(administrador, 'ACTA-675', 'Caso aislado', diagnostico['huella'], True)
        self.ingreso(2026, 3, '4.00', articulo)
        filas, totales = reconstruir(articulo)
        self.assertEqual(filas[4].precio_total, Decimal('1268.40'))
        self.assertEqual(filas[5].saldo_costo_total, 0)
        self.assertEqual(totales['saldo_final_costo'], Decimal('12.00'))
