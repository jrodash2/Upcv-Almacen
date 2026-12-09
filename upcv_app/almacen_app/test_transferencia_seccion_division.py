from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections
from django.test import TransactionTestCase
from django.urls import reverse

from .disponibilidad import fuentes_departamento, resumen_global_articulo
from .models import (
    Articulo, AsignacionDetalleFactura, Departamento, DetalleFactura, DetalleRequerimiento,
    DetalleSolicitudRequerimiento, DivisionAlmacen, DivisionArticulo, DivisionArticuloUbicacion, DivisionUbicacion,
    HistorialTransferencia, Kardex, LiberacionStockDivision, Requerimiento, SolicitudRequerimiento,
    TransferenciaSeccionDivision, UsuarioDepartamento, ValorMovimientoInventario, form1h,
)
from .transferencia_seccion_division import transferir_seccion_a_division
from .valoracion_inventario import reconstruir


class TransferenciaSeccionDivisionTests(TransactionTestCase):
    def setUp(self):
        self.usuario = User.objects.create_user(username='almacen-transferencias')
        self.usuario.groups.add(Group.objects.get_or_create(name='Almacen')[0])
        self.client.force_login(self.usuario)
        self.articulo = Articulo.objects.create(codigo='TR-01', nombre='Suministro de prueba')
        self.seccion = Departamento.objects.create(id_departamento='TR-S', nombre='Sección de prueba')
        self.division = DivisionAlmacen.objects.create(nombre='División de prueba')
        factura = form1h.objects.create(numero_factura='TR-01', numero_serie=1, estado='confirmado')
        DetalleFactura.objects.create(
            form1h=factura, articulo=self.articulo, cantidad=20, precio_unitario=5, id_linea=1, renglon=300,
        )
        self.asignacion, = AsignacionDetalleFactura.objects.bulk_create([
            AsignacionDetalleFactura(articulo=self.articulo, destino=self.seccion, cantidad_asignada=20),
        ])
        self.url = reverse('almacen:transferir_stock_a_division', args=[self.articulo.pk])

    def datos(self, cantidad, operacion=None, **cambios):
        return {
            'articulo': self.articulo, 'asignacion_id': self.asignacion.pk, 'division_id': self.division.pk,
            'cantidad': cantidad, 'motivo': 'Reasignación de prueba', 'usuario': self.usuario,
            'operacion': operacion or uuid4(), **cambios,
        }

    def fuente(self):
        return next(f for f in fuentes_departamento(self.seccion) if f['fuente'] == f'D:{self.asignacion.pk}')

    def test_parcial_y_total_conservan_kardex_y_valor(self):
        kardex = list(Kardex.objects.values())
        valoraciones = list(ValorMovimientoInventario.objects.values())
        facturas = list(DetalleFactura.objects.values())
        saldo = reconstruir(self.articulo)[1]
        for cantidad, restante in ((8, 12), (12, 0)):
            registro, creado = transferir_seccion_a_division(**self.datos(cantidad))
            self.assertTrue(creado)
            self.assertEqual((registro.articulo, registro.seccion_origen, registro.asignacion_origen,
                              registro.division_destino, registro.usuario, registro.cantidad),
                             (self.articulo, self.seccion, self.asignacion, self.division, self.usuario, cantidad))
            self.assertTrue(registro.motivo)
            self.assertIsNotNone(registro.fecha)
            base = resumen_global_articulo(self.articulo)
            self.assertEqual((base['comprometido_directo'], base['comprometido_divisiones'],
                              base['existencia_fisica'], base['saldo_sin_asignar']), (restante, 20 - restante, 20, 0))
            self.assertEqual(self.fuente()['disponible'], restante)
            self.assertEqual(DivisionArticulo.objects.get().disponible_division, 20 - restante)

        self.asignacion.refresh_from_db()
        self.assertEqual(self.asignacion.cantidad_asignada, 20)
        self.assertEqual(list(Kardex.objects.values()), kardex)
        self.assertEqual(list(ValorMovimientoInventario.objects.values()), valoraciones)
        self.assertEqual(list(DetalleFactura.objects.values()), facturas)
        self.assertEqual(reconstruir(self.articulo)[1], saldo)
        # Verificar que el saldo recibido entra al flujo habitual de distribución.
        division = DivisionArticulo.objects.get()
        ubicacion = Departamento.objects.create(id_departamento='TR-U', nombre='Ubicación de la división')
        DivisionUbicacion.objects.create(division=self.division, ubicacion=ubicacion)
        DivisionArticuloUbicacion.objects.create(
            division_articulo=division, ubicacion=ubicacion, cantidad_asignada=20,
        )
        self.assertEqual(division.disponible_division, 0)

    def test_reserva_y_despacho_protegen_saldo_y_vinculos(self):
        formulario = self.client.get(self.url)
        self.assertContains(formulario, '20 transferibles')
        pendiente = SolicitudRequerimiento.objects.create(usuario_solicitante=self.usuario, departamento=self.seccion)
        DetalleSolicitudRequerimiento.objects.create(
            solicitud=pendiente, articulo=self.articulo, asignacion_directa=self.asignacion, cantidad=4,
        )
        requerimiento = Requerimiento.objects.create(
            departamento=self.seccion, creado_por=self.usuario, estado='despachado',
        )
        detalle = DetalleRequerimiento.objects.create(
            requerimiento=requerimiento, articulo=self.articulo, cantidad=3,
            cantidad_despachada=3, estado='despachado',
        )
        convertida = SolicitudRequerimiento.objects.create(
            usuario_solicitante=self.usuario, departamento=self.seccion,
            estado='convertida', requerimiento=requerimiento,
        )
        enlace = DetalleSolicitudRequerimiento.objects.create(
            solicitud=convertida, articulo=self.articulo, asignacion_directa=self.asignacion,
            detalle_requerimiento=detalle, cantidad=3,
        )
        salida = Kardex.objects.get(fuente_despacho=detalle)
        rechazo = self.client.post(self.url, {
            'asignacion': self.asignacion.pk, 'division': self.division.pk, 'cantidad': 14,
            'motivo': 'Disponibilidad cambió', 'operacion': formulario.context['form'].initial['operacion'],
        })
        self.assertContains(rechazo, 'Quedan 13 unidades transferibles')
        self.assertFalse(TransferenciaSeccionDivision.objects.exists())

        transferir_seccion_a_division(**self.datos(13))
        fuente = self.fuente()
        self.assertEqual((fuente['reservado'], fuente['consumido'], fuente['disponible']), (4, 3, 0))
        enlace.refresh_from_db()
        self.assertEqual((enlace.asignacion_directa_id, enlace.detalle_requerimiento_id),
                         (self.asignacion.pk, detalle.pk))
        self.assertEqual(Kardex.objects.get(fuente_despacho=detalle).pk, salida.pk)
        self.assertEqual(reconstruir(self.articulo)[1]['saldo_final_costo'], 85)

    def test_destino_inactivo_y_origen_de_otro_articulo(self):
        self.division.activa = False
        self.division.save()
        with self.assertRaisesMessage(ValidationError, 'división de destino activa'):
            transferir_seccion_a_division(**self.datos(1))
        otro = Articulo.objects.create(codigo='TR-02', nombre='Otro artículo')
        with self.assertRaisesMessage(ValidationError, 'una asignación directa de este artículo'):
            transferir_seccion_a_division(**self.datos(1, articulo=otro))
        self.assertFalse(TransferenciaSeccionDivision.objects.exists())
        self.assertFalse(DivisionArticulo.objects.exists())

    def test_permisos_en_get_post_y_servicio(self):
        visitante = User.objects.create_user(username='fuera-de-inventario')
        self.client.force_login(visitante)
        denegado = reverse('almacen:acceso_denegado')
        self.assertRedirects(self.client.get(self.url), denegado, fetch_redirect_response=False)
        self.assertRedirects(self.client.post(self.url), denegado, fetch_redirect_response=False)
        with self.assertRaises(PermissionDenied):
            transferir_seccion_a_division(**self.datos(1, usuario=visitante))
        self.assertFalse(TransferenciaSeccionDivision.objects.exists())

    def test_interfaz_conserva_busqueda_pagina_y_reintento(self):
        consulta = '?q=TR-01&pagina=3'
        stock = reverse('almacen:ver_stock_formulario_1h')
        enlace = self.client.get(stock + consulta)
        self.assertContains(enlace, 'Transferir a división')
        formulario = self.client.get(self.url + consulta)
        self.assertContains(formulario, '20 transferibles')
        datos = {'asignacion': self.asignacion.pk, 'division': self.division.pk, 'cantidad': 20,
                 'motivo': 'Traslado total', 'operacion': formulario.context['form'].initial['operacion']}
        for _ in range(2):
            self.assertRedirects(self.client.post(self.url + consulta, datos), stock + consulta,
                                 fetch_redirect_response=False)
        self.assertEqual(TransferenciaSeccionDivision.objects.count(), 1)
        self.assertEqual(DivisionArticulo.objects.get().cantidad_asignada, 20)
        self.assertContains(self.client.get(self.url + consulta), 'Traslado total')
        conflicto = self.client.post(self.url + consulta, {**datos, 'motivo': 'Otro motivo'})
        self.assertContains(conflicto, 'El identificador ya corresponde a otra transferencia.')

    def test_selector_refleja_renombres_del_departamento_y_de_la_division(self):
        Departamento.objects.filter(pk=self.seccion.pk).update(nombre='Administración')
        DivisionAlmacen.objects.filter(pk=self.division.pk).update(nombre='Administración')
        editar_seccion = reverse('almacen:editar_departamento', args=[self.seccion.pk])
        self.assertEqual(self.client.post(editar_seccion, {
            'id_departamento': self.seccion.id_departamento, 'nombre': 'Sección Administrativa',
        }).status_code, 302)

        form = self.client.get(self.url).context['form']
        self.assertIn('Sección Administrativa (TR-S)', dict(form.fields['asignacion'].widget.choices)[self.asignacion.pk])
        self.assertEqual(dict(form.fields['division'].widget.choices)[self.division.pk], 'Administración')

        editar_division = reverse('almacen:division_update', args=[self.division.pk])
        self.assertEqual(self.client.post(editar_division, {
            'nombre': 'División Administrativa', 'activa': 'on',
        }).status_code, 302)
        form = self.client.get(self.url).context['form']
        self.assertEqual(dict(form.fields['division'].widget.choices)[self.division.pk], 'División Administrativa')

    def test_transferencia_entre_departamentos_respeta_lo_ya_transferido(self):
        transferir_seccion_a_division(**self.datos(13))
        destino = Departamento.objects.create(id_departamento='TR-D', nombre='Otra sección')
        url = reverse('almacen:transferir_articulos')
        datos = {'departamento_origen': self.seccion.pk, 'articulo': self.articulo.pk,
                 'departamento_destino': destino.pk, 'cantidad_transferir': 8}
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.assertFalse(HistorialTransferencia.objects.exists())
        datos['cantidad_transferir'] = 7
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.assertEqual(HistorialTransferencia.objects.get().cantidad, 7)
        self.assertEqual(self.fuente()['disponible'], 0)
        self.assertEqual(DivisionArticulo.objects.get().cantidad_asignada, 13)

    def test_detalle_division_muestra_transferencias_y_conserva_liberaciones_previas(self):
        asignacion, = DivisionArticulo.objects.bulk_create([
            DivisionArticulo(division=self.division, articulo=self.articulo, cantidad_asignada=200),
        ])
        LiberacionStockDivision.objects.create(
            asignacion=asignacion, division=self.division, articulo=self.articulo, cantidad=200,
            justificacion='Liberación anterior', usuario=self.usuario, tipo='total',
            disponible_antes=200, disponible_despues=0,
        )
        registro, _ = transferir_seccion_a_division(**self.datos(10))
        ruta = reverse('almacen:division_detail', args=[self.division.pk])
        respuesta = self.client.get(ruta)
        self.assertContains(respuesta, 'Transferencias recibidas de secciones')
        self.assertContains(respuesta, registro.motivo)
        self.assertContains(respuesta, 'Liberación anterior')
        self.assertEqual(list(respuesta.context['transferencias_recibidas']), [registro])
        fila, = respuesta.context['articulos_division']
        self.assertEqual((fila.cantidad_asignada, fila.total_liberado, fila.disponible_division), (210, 200, 10))

    def test_gestor_ve_y_puede_distribuir_el_saldo_recibido_en_su_division(self):
        asignacion, = DivisionArticulo.objects.bulk_create([
            DivisionArticulo(division=self.division, articulo=self.articulo, cantidad_asignada=200),
        ])
        LiberacionStockDivision.objects.create(
            asignacion=asignacion, division=self.division, articulo=self.articulo,
            cantidad=200, justificacion='Liberación anterior', usuario=self.usuario,
            tipo='total', disponible_antes=200, disponible_despues=0,
        )
        seccion_destino = Departamento.objects.create(id_departamento='TR-DIV', nombre=self.division.nombre)
        DivisionUbicacion.objects.create(division=self.division, ubicacion=seccion_destino)
        gestor = User.objects.create_user(username='gestor-transferencias')
        gestor.groups.add(Group.objects.get_or_create(name='Gestor')[0])
        UsuarioDepartamento.objects.create(usuario=gestor, departamento=seccion_destino)

        ruta_entre_departamentos = reverse('almacen:transferir_articulos')
        self.assertEqual(self.client.post(ruta_entre_departamentos, {
            'departamento_origen': self.seccion.pk,
            'departamento_destino': seccion_destino.pk,
            'articulo': self.articulo.pk, 'cantidad_transferir': 10,
        }).status_code, 302)
        self.assertEqual(HistorialTransferencia.objects.get().cantidad, 10)
        gestor_web = self.client_class()
        gestor_web.force_login(gestor)
        ruta = reverse('almacen:mis_divisiones')
        antes = gestor_web.get(ruta)
        self.assertEqual(antes.status_code, 200)
        self.assertEqual(antes.context['articulos'].get().disponible_division, 0)

        origen = AsignacionDetalleFactura.objects.get(articulo=self.articulo, destino=seccion_destino)
        transferir_seccion_a_division(**self.datos(10, asignacion_id=origen.pk))
        despues = gestor_web.get(ruta)
        self.assertEqual(despues.status_code, 200)
        fila = despues.context['articulos'].get()
        self.assertEqual((fila.total_liberado, fila.disponible_division), (200, 10))
        self.assertContains(despues, 'max="10')
        autoasignar = reverse('almacen:autoasignar_division_articulo', args=[asignacion.pk])
        self.assertRedirects(gestor_web.post(autoasignar, {'cantidad': 10}), ruta,
                             fetch_redirect_response=False)
        ubicacion = DivisionArticuloUbicacion.objects.get(division_articulo=asignacion, ubicacion=seccion_destino)
        self.assertEqual(ubicacion.cantidad_asignada, 10)

    def competir(self, datos):
        if connections['default'].vendor != 'postgresql':
            self.skipTest('La concurrencia se verifica con bloqueos PostgreSQL.')
        barrera = Barrier(2, timeout=8)

        def intentar(datos):
            try:
                barrera.wait()
                _, creado = transferir_seccion_a_division(**datos)
                return 'creado' if creado else 'existente'
            except ValidationError as exc:
                return exc.messages[0]
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            tareas = [pool.submit(intentar, intento) for intento in datos]
            return [tarea.result(timeout=15) for tarea in tareas]

    def test_concurrencia_no_sobreasigna(self):
        resultados = self.competir([self.datos(15), self.datos(15)])
        self.assertCountEqual(resultados, [
            'creado', 'Quedan 5 unidades transferibles. Las reservas y los consumos se conservan.',
        ])
        self.assertEqual(TransferenciaSeccionDivision.objects.count(), 1)
        self.assertEqual(DivisionArticulo.objects.get().cantidad_asignada, 15)

    def test_concurrencia_mismo_uuid_registra_solo_una_vez(self):
        datos = self.datos(20)
        self.assertCountEqual(self.competir([datos, datos]), ['creado', 'existente'])
        self.assertEqual(TransferenciaSeccionDivision.objects.count(), 1)
        self.assertEqual(DivisionArticulo.objects.get().cantidad_asignada, 20)
