from datetime import date
from io import BytesIO

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook
from pypdf import PdfReader

from .models import (
    Articulo, Categoria, Dependencia, Departamento, DetalleFactura, DetalleRequerimiento, Kardex, Proveedor,
    Requerimiento, ReversionMovimiento, UnidadDeMedida, form1h,
)


class KardexExportacionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.articulo = Articulo.objects.create(
            codigo='PR-707', nombre='Cajas', renglon_presupuestario='268',
            unidad_medida=UnidadDeMedida.objects.create(nombre='Unidad', simbolo='Unid'),
            categoria=Categoria.objects.create(nombre='Suministro'),
        )
        cls.usuario = User.objects.create_user(username='almacen-kardex')
        cls.usuario.groups.add(Group.objects.get_or_create(name='Almacen')[0])
        factura = form1h.objects.create(
            numero_factura='=1+1', fecha_factura=date(2026, 12, 7), numero_serie=70000, estado='confirmado',
            proveedor_nombre='Suministros de Oficina de Guatemala, Sociedad Anónima',
            proveedor=Proveedor.objects.create(nombre='Nombre vigente en el catálogo'),
        )
        detalles = DetalleFactura.objects.bulk_create([
            DetalleFactura(form1h=factura, articulo=cls.articulo, cantidad=2, precio_unitario=5,
                           precio_total=10, id_linea=i, renglon=268)
            for i in range(1, 32)
        ])
        cls.movimientos = Kardex.objects.bulk_create([
            Kardex(articulo=cls.articulo, tipo_movimiento='INGRESO', cantidad=2,
                   numero_kardex=f'KDX-PR-{i:02}', fuente_factura=detalle,
                   observacion=f'OBS-LÍNEA-{i:02} Ingreso de prueba con documentación registrada en el formulario de almacén.')
            for i, detalle in enumerate(detalles, 1)
        ])

    def setUp(self):
        self.client.force_login(self.usuario)

    def ruta(self, formato):
        return reverse(f'almacen:exportar_kardex_{formato}', args=[self.articulo.pk])

    def test_pdf_oficio_con_treinta_movimientos_y_totales_en_ultima_pagina(self):
        respuesta = self.client.get(self.ruta('pdf'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.headers['Content-Disposition'].startswith('inline'))
        paginas = PdfReader(BytesIO(respuesta.content)).pages
        self.assertEqual(len(paginas), 2)
        self.assertEqual((float(paginas[0].mediabox.width), float(paginas[0].mediabox.height)), (1008, 612))
        primera, segunda = [p.extract_text() for p in paginas]
        self.assertEqual(primera.count('OBS-LÍNEA-'), 30)
        self.assertEqual(segunda.count('OBS-LÍNEA-'), 1)
        self.assertIn('OBS-LÍNEA-30', primera)
        self.assertIn('OBS-LÍNEA-31', segunda)
        self.assertIn('=1+1 · 07/12/2026', primera)
        for pagina in paginas:
            posiciones_titulo = []

            def ubicar_titulo(texto, cm, tm, *_):
                if texto.startswith('Kardex · Cajas'):
                    posiciones_titulo.append(cm[1] * tm[4] + cm[3] * tm[5] + cm[5])

            pagina.extract_text(visitor_text=ubicar_titulo)
            self.assertEqual(len(posiciones_titulo), 1)
            distancia_superior = (float(pagina.mediabox.height) - posiciones_titulo[0]) * 2.54 / 72
            self.assertGreaterEqual(distancia_superior, 4.5)
            self.assertLess(distancia_superior, 5.2)
        self.assertRegex(segunda, r'VIENEN\s+60\s+Q5\.00\s+Q300\.00')
        self.assertNotIn('Totales', primera)
        self.assertRegex(segunda, r'Totales\s+62\s+Q310\.00')

        seleccion = {'lineas': [mov.pk for mov in self.movimientos[:30]]}
        pdf_seleccion = self.client.post(self.ruta('pdf'), seleccion)
        paginas_seleccion = PdfReader(BytesIO(pdf_seleccion.content)).pages
        self.assertEqual(len(paginas_seleccion), 1)
        texto_seleccion = paginas_seleccion[0].extract_text()
        self.assertEqual(texto_seleccion.count('OBS-LÍNEA-'), 30)
        self.assertRegex(texto_seleccion, r'Totales seleccionados\s+60\s+Q300\.00')

    def test_exportaciones_seleccionadas_conservan_el_saldo_y_numero_originales(self):
        datos = {'lineas': [self.movimientos[30].pk, self.movimientos[3].pk, self.movimientos[3].pk]}
        pdf = self.client.post(self.ruta('pdf'), datos)
        self.assertTrue(pdf.headers['Content-Disposition'].startswith('attachment'))
        texto = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
        self.assertRegex(texto, r'VIENEN\s+6\s+Q5\.00\s+Q30\.00')
        self.assertIn('OBS-LÍNEA-04', texto)
        self.assertIn('OBS-LÍNEA-31', texto)
        self.assertNotIn('OBS-LÍNEA-05', texto)
        self.assertIn('Totales seleccionados', texto)
        excel = self.client.post(self.ruta('excel'), datos)
        hoja = load_workbook(BytesIO(excel.content)).active
        self.assertEqual(hoja['A1'].value, 'Kardex · Cajas')
        self.assertEqual((hoja['L4'].value, hoja['L5'].value), (4, 31))
        self.assertEqual((hoja['H4'].value, hoja['H5'].value, hoja['I5'].value), (8, 62, 310))
        self.assertEqual((hoja['M4'].value, hoja['M4'].data_type), ('=1+1', 's'))
        self.assertEqual(hoja['N4'].value.date(), date(2026, 12, 7))
        self.assertEqual(hoja['O4'].value, 'Suministros de Oficina de Guatemala, Sociedad Anónima')
        self.assertEqual((hoja['A6'].value, hoja['C6'].value, hoja['H6'].value), ('Totales seleccionados', 4, 62))

    def test_excel_completo_tiene_todas_las_lineas_y_formato_de_impresion(self):
        hoja = load_workbook(BytesIO(self.client.get(self.ruta('excel')).content)).active
        self.assertEqual((hoja.max_row, hoja['L34'].value, hoja['A35'].value), (35, 31, 'Totales'))
        self.assertEqual(hoja['A1'].value, 'Kardex · Cajas')
        self.assertEqual(hoja['A2'].value,
                         'Código PR-707 · Renglón 268 · Unidad de medida Unidad (Unid) · Categoría Suministro')
        self.assertIn('A1:O1', hoja.merged_cells)
        self.assertIn('A2:O2', hoja.merged_cells)
        self.assertEqual(hoja.print_title_rows, '$1:$3')
        self.assertEqual(hoja.freeze_panes, 'C4')
        self.assertEqual(hoja.auto_filter.ref, 'A3:O34')
        self.assertEqual((hoja.page_setup.paperSize, hoja.page_setup.orientation), (5, 'landscape'))
        self.assertAlmostEqual(hoja.page_margins.top * 2.54, 4.5)
        self.assertAlmostEqual(hoja.page_margins.left * 72, 19)
        self.assertAlmostEqual(hoja.page_margins.right * 72, 19)
        self.assertAlmostEqual(hoja.page_margins.bottom * 72, 13)
        self.assertEqual([salto.id for salto in hoja.row_breaks.brk], [33])
        web = self.client.get(reverse('almacen:historial_kardex', args=[self.articulo.pk]))
        self.assertContains(web, 'Documento de factura')
        self.assertContains(web, 'Proveedor/Dependencia')
        self.assertContains(web, 'Suministros de Oficina de Guatemala, Sociedad Anónima')
        self.assertContains(web, '<tfoot>')
        self.assertContains(web, 'Descargar Excel de la selección')
        self.assertNotContains(web, 'Correlativo')

    def test_proveedor_dependencia_segun_documento_despacho_y_reversion(self):
        factura = self.movimientos[0].fuente_factura.form1h
        departamento = Departamento.objects.create(id_departamento='PREV', nombre='PREVETEN')
        requerimiento = Requerimiento.objects.create(departamento=departamento, creado_por=self.usuario)
        detalle = DetalleRequerimiento.objects.create(requerimiento=requerimiento, articulo=self.articulo, cantidad=1)
        salida, = Kardex.objects.bulk_create([Kardex(
            articulo=self.articulo, tipo_movimiento='SALIDA', cantidad=1,
            numero_kardex='KDX-PR-SALIDA', fuente_despacho=detalle, observacion='Despacho de prueba',
        )])
        reversa = Kardex.objects.create(
            articulo=self.articulo, tipo_movimiento='INGRESO', cantidad=1, estado='reversion',
        )
        ReversionMovimiento.objects.create(
            articulo=self.articulo, movimiento_original=salida, movimiento_reversion=reversa,
            tipo_reversion='SALIDA', cantidad=1, justificacion='Reversión de prueba', realizado_por=self.usuario,
        )
        form1h.objects.filter(pk=factura.pk).update(proveedor_nombre=' ')
        web = self.client.get(reverse('almacen:historial_kardex', args=[self.articulo.pk]))
        self.assertEqual(web.context['movimientos'][0].proveedor_dependencia, 'Nombre vigente en el catálogo')
        dependencia = Dependencia.objects.create(nombre='Unidad de Compras')
        form1h.objects.filter(pk=factura.pk).update(proveedor=None, dependencia=dependencia)
        seleccion = {'lineas': [self.movimientos[0].pk, salida.pk, reversa.pk]}
        hoja = load_workbook(BytesIO(self.client.post(self.ruta('excel'), seleccion).content)).active
        self.assertEqual([hoja[f'O{i}'].value for i in (4, 5, 6)], ['Unidad de Compras', 'PREVETEN', 'PREVETEN'])
        pdf = self.client.post(self.ruta('pdf'), seleccion)
        texto = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
        self.assertRegex(texto, r'Proveedor/Dependencia')
        self.assertIn('Unidad de Compras', texto)
        self.assertEqual(texto.count('PREVETEN'), 2)

    def test_rechaza_seleccion_vacia_y_lineas_de_otro_articulo(self):
        otro = Articulo.objects.create(codigo='PR-OTRO', nombre='Otro artículo')
        ajena = Kardex.objects.create(articulo=otro, tipo_movimiento='INGRESO', cantidad=1)
        for formato in ('pdf', 'excel'):
            self.assertContains(self.client.post(self.ruta(formato), {}), 'Seleccione al menos una línea', status_code=400)
            self.assertContains(self.client.post(self.ruta(formato), {'lineas': [ajena.pk]}),
                                'no pertenecen al Kardex', status_code=400)

    def test_las_dos_exportaciones_requieren_permiso(self):
        self.client.force_login(User.objects.create_user(username='sin-acceso-kardex'))
        for formato in ('pdf', 'excel'):
            self.assertRedirects(self.client.get(self.ruta(formato)), reverse('almacen:acceso_denegado'),
                                 fetch_redirect_response=False)
