from io import BytesIO

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from .models import (
    Articulo, AsignacionDetalleFactura, Categoria, Departamento, DetalleFactura, DetalleRequerimiento,
    DetalleSolicitudRequerimiento, DivisionAlmacen, DivisionArticulo, DivisionArticuloUbicacion,
    DivisionUbicacion, Kardex, Requerimiento, SolicitudRequerimiento, form1h,
)


class ReportesInventarioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user(username='reportes-almacen')
        cls.usuario.groups.add(Group.objects.create(name='Almacen'))
        cls.seccion = Departamento.objects.create(nombre='Administración', id_departamento='REP')
        cls.division = DivisionAlmacen.objects.create(nombre='DIV-Administración')
        cls.articulo = Articulo.objects.create(
            codigo='REP-707', nombre='Cajas', renglon_presupuestario='268',
            categoria=Categoria.objects.create(nombre='Suministro'),
        )
        cls.sin_movimientos = Articulo.objects.create(codigo='=1+1', nombre='Sin movimientos', activo=False)
        documento = form1h.objects.create(numero_factura='REP', numero_serie=1, estado='confirmado')
        DetalleFactura.objects.create(
            form1h=documento, articulo=cls.articulo, cantidad=20, precio_unitario=2, renglon=268, id_linea=1,
        )

    def setUp(self):
        self.client.force_login(self.usuario)

    def url(self, reporte):
        return reverse('almacen:reporte_inventario', args=[reporte])

    def hojas(self, reporte, **filtros):
        respuesta = self.client.get(self.url(reporte), {'formato': 'xlsx', **filtros})
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn(f'inventario-{reporte}', respuesta.headers['Content-Disposition'])
        return load_workbook(BytesIO(respuesta.content)).active

    def test_inventario_general_exporta_todo_y_respeta_salidas_y_reversiones(self):
        requerimiento = Requerimiento.objects.create(departamento=self.seccion, creado_por=self.usuario)
        detalle = DetalleRequerimiento.objects.create(
            requerimiento=requerimiento, articulo=self.articulo, cantidad=6, cantidad_despachada=4, estado='parcial',
        )
        # Caso heredado: dos unidades del despacho aún no figuran en Kardex.
        Kardex.objects.filter(fuente_despacho=detalle).update(cantidad=2)
        Kardex.objects.create(articulo=self.articulo, tipo_movimiento='INGRESO', estado='reversion', cantidad=1)
        Articulo.objects.bulk_create([Articulo(codigo=f'REP-{i:03}', nombre='Otro') for i in range(25)])
        vista = self.client.get(self.url('general'))
        self.assertEqual(vista.context['pagina'].paginator.count, 27)
        self.assertEqual(len(vista.context['filas']), 25)
        hoja = self.hojas('general', pagina=2)
        self.assertEqual(hoja.max_row, 32)
        self.assertEqual((hoja['A6'].value, hoja['A6'].data_type, hoja['H6'].value), ('=1+1', 's', 0))
        self.assertEqual((hoja['A32'].value, hoja['H32'].value), ('REP-707', 17))
        self.assertEqual((hoja['K5'].value, hoja['L5'].value), ('Conteo físico', 'Observaciones'))
        self.assertIsNone(hoja['K32'].value)

    def test_inventario_general_muestra_y_exporta_la_valoracion_vigente(self):
        documento = form1h.objects.create(numero_factura='INGRESO-COSTOS', numero_serie=2, estado='confirmado')
        DetalleFactura.objects.create(
            form1h=documento, articulo=self.articulo, cantidad=10, precio_unitario=4, renglon=268, id_linea=1,
        )
        requerimiento = Requerimiento.objects.create(departamento=self.seccion, creado_por=self.usuario)
        DetalleRequerimiento.objects.create(
            requerimiento=requerimiento, articulo=self.articulo, cantidad=5, cantidad_despachada=5, estado='despachado',
        )

        vista = self.client.get(self.url('general'))
        self.assertEqual(vista.context['columnas'][-2:], ('Costo unitario', 'Costo total'))
        self.assertEqual(vista.context['filas'][0][-3:], ['0', 'Q0.00', 'Q0.00'])
        self.assertEqual(vista.context['filas'][1][-3:], ['25', 'Q2.67', 'Q66.67'])
        self.assertContains(vista, 'Q66.67')

        hoja = self.hojas('general')
        self.assertEqual((hoja['I5'].value, hoja['J5'].value), ('Costo unitario', 'Costo total'))
        self.assertEqual((hoja['I6'].value, hoja['J6'].value), (0, 0))
        self.assertEqual((hoja['I7'].value, hoja['J7'].value), (2.67, 66.67))
        for celda in (hoja['I7'], hoja['J7']):
            self.assertEqual(celda.data_type, 'n')
            self.assertEqual(celda.number_format, '"Q"#,##0.00')

    def test_renglon_filtra_consulta_y_descarga_e_incluye_sin_renglon(self):
        vista = self.client.get(self.url('renglon'), {'renglon': 'codigo:268'})
        self.assertContains(vista, 'Renglón 268')
        self.assertEqual(vista.context['pagina'].paginator.count, 1)
        self.assertEqual(vista.context['filas'][0][-2:], ['Q2.00', 'Q40.00'])
        hoja = self.hojas('renglon', renglon='codigo:268')
        self.assertEqual((hoja['A6'].value, hoja['D6'].value, hoja.max_row), ('REP-707', '268', 6))
        self.assertEqual([celda.value for celda in hoja[5][8:12]],
                         ['Costo unitario', 'Costo total', 'Conteo físico', 'Observaciones'])
        self.assertEqual((hoja['I6'].value, hoja['J6'].value), (2, 40))
        self.assertEqual(hoja['J6'].number_format, '"Q"#,##0.00')
        sin_renglon = self.hojas('renglon', renglon='sin-renglon')
        self.assertEqual(sin_renglon['A6'].value, '=1+1')
        self.assertEqual((sin_renglon['I6'].value, sin_renglon['J6'].value), (0, 0))
        todos = self.hojas('renglon')
        self.assertEqual(todos.max_row, 7)

    def test_reportes_y_excel_ordenan_por_codigo_numerico(self):
        codigo_largo = str(10**49)
        otro_codigo_largo = str(10**49 + 1)
        codigos = ['1', '02', '2', '3', '10', codigo_largo, otro_codigo_largo, 'A-1']
        articulos = Articulo.objects.bulk_create([
            Articulo(codigo=codigo, nombre=f'Artículo {codigo}', renglon_presupuestario='243' if codigo == '1' else '268')
            for codigo in reversed(codigos)
        ])
        AsignacionDetalleFactura.objects.bulk_create([
            AsignacionDetalleFactura(articulo=articulo, destino=self.seccion, cantidad_asignada=1)
            for articulo in articulos
        ])
        DivisionArticulo.objects.bulk_create([
            DivisionArticulo(articulo=articulo, division=self.division, cantidad_asignada=1)
            for articulo in articulos
        ])

        for reporte, filtros, esperados in (
            ('general', {}, codigos[:-1] + ['=1+1', 'A-1', 'REP-707']),
            ('renglon', {}, codigos[:-1] + ['=1+1', 'A-1', 'REP-707']),
            ('renglon', {'renglon': 'codigo:268'}, codigos[1:] + ['REP-707']),
            ('division', {'unidad': self.division.pk}, codigos),
            ('departamento', {'unidad': self.seccion.pk}, codigos),
        ):
            with self.subTest(reporte=reporte, filtros=filtros):
                respuesta = self.client.get(self.url(reporte), filtros)
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual([fila[0] for fila in respuesta.context['filas']], esperados)
                hoja = self.hojas(reporte, **filtros)
                self.assertEqual([celda.value for celda in hoja['A'][5:]], esperados)

    def test_reportes_por_unidad_distinguen_origenes_y_saldos(self):
        documento = form1h.objects.create(numero_factura='INGRESO-COSTOS', numero_serie=2, estado='confirmado')
        DetalleFactura.objects.create(
            form1h=documento, articulo=self.articulo, cantidad=10, precio_unitario=4, renglon=268, id_linea=1,
        )
        directa = AsignacionDetalleFactura.objects.create(articulo=self.articulo, destino=self.seccion, cantidad_asignada=5)
        solicitud = SolicitudRequerimiento.objects.create(usuario_solicitante=self.usuario, departamento=self.seccion)
        DetalleSolicitudRequerimiento.objects.create(
            solicitud=solicitud, articulo=self.articulo, cantidad=2, asignacion_directa=directa,
        )
        DivisionUbicacion.objects.create(division=self.division, ubicacion=self.seccion)
        asignacion = DivisionArticulo.objects.create(division=self.division, articulo=self.articulo, cantidad_asignada=9)
        ubicacion = DivisionArticuloUbicacion.objects.create(
            division_articulo=asignacion, ubicacion=self.seccion, cantidad_asignada=3, cantidad_reservada=1,
        )
        hoja = self.hojas('departamento', unidad=self.seccion.pk)
        filas = {r[6]: r for r in hoja.iter_rows(min_row=6, values_only=True)}
        self.assertEqual(filas[f'D:{directa.pk}'][7:11], (5, 2, 0, 3))
        self.assertEqual(filas[f'V:{ubicacion.pk}'][7:11], (3, 1, 0, 2))
        self.assertEqual(filas[f'D:{directa.pk}'][-2:], (2.67, 13.33))
        self.assertEqual(filas[f'V:{ubicacion.pk}'][-2:], (2.67, 8))
        self.assertEqual(hoja['N6'].number_format, '"Q"#,##0.00')
        vista_departamento = self.client.get(self.url('departamento'), {'unidad': self.seccion.pk})
        self.assertContains(vista_departamento, 'Q13.33')
        self.assertContains(vista_departamento, 'Q8.00')

        division = self.hojas('division', unidad=self.division.pk)
        self.assertEqual(tuple(c.value for c in division[6][5:9]), (9, 1, 0, 6))
        self.assertEqual((division['K6'].value, division['L6'].value), (2.67, 24))
        self.assertEqual(division['L6'].number_format, '"Q"#,##0.00')
        vista_division = self.client.get(self.url('division'), {'unidad': self.division.pk})
        self.assertContains(vista_division, 'Sin distribuir a ubicaciones')
        self.assertContains(vista_division, 'Q24.00')
        DivisionArticulo.objects.filter(pk=asignacion.pk).update(activo=False)
        inactiva = self.hojas('division', unidad=self.division.pk)
        self.assertEqual(tuple(c.value for c in inactiva[6][5:10]), (9, 1, 0, 0, 'Asignación o división inactiva'))

    def test_descarga_exige_unidad_valida_y_autorizacion(self):
        self.assertEqual(self.client.get(self.url('division'), {'formato': 'xlsx', 'unidad': '0'}).status_code, 400)
        self.client.force_login(User.objects.create_user(username='sin-permiso-reportes'))
        for reporte in ('general', 'renglon', 'departamento', 'division'):
            respuesta = self.client.get(self.url(reporte), {'formato': 'xlsx'})
            self.assertRedirects(respuesta, reverse('almacen:acceso_denegado'), fetch_redirect_response=False)
