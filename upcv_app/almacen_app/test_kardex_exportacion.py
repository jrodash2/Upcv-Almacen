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
        self.assertEqual(hoja['A3'].value, 'KARDEX N° KDX-PR-04')
        self.assertIn('incluidas las líneas omitidas', hoja['A4'].value)
        self.assertEqual(hoja['A6'].value, 'No.')
        self.assertEqual([hoja[c].value for c in ('A7', 'M7', 'N7', 'O7')], ['VIENEN', 6, 5, 30])
        self.assertEqual((hoja['A8'].value, hoja['A9'].value), (4, 31))
        self.assertEqual([hoja[c].value for c in ('M8', 'M9', 'N9', 'O9')], [8, 62, 5, 310])
        self.assertEqual((hoja['E8'].value, hoja['E8'].data_type), ('=1+1', 's'))
        self.assertEqual(hoja['F8'].value.date(), date(2026, 12, 7))
        self.assertEqual(hoja['D8'].value, 'Suministros de Oficina de Guatemala, Sociedad Anónima')
        self.assertEqual([hoja[c].value for c in ('A10', 'G10', 'M10', 'O10')], ['Totales seleccionados', 4, 62, 310])

    def test_excel_completo_tiene_todas_las_lineas_y_formato_de_impresion(self):
        hoja = load_workbook(BytesIO(self.client.get(self.ruta('excel')).content)).active
        self.assertEqual((hoja.max_row, hoja['A41'].value, hoja['A42'].value), (42, 31, 'Totales'))
        self.assertEqual(hoja['A1'].value, 'Kardex · Cajas')
        self.assertEqual(hoja['A2'].value,
                         'Código PR-707 · Renglón 268 · Unidad de medida Unidad (Unid) · Categoría Suministro')
        self.assertIn('A1:Q1', hoja.merged_cells)
        self.assertIn('A2:Q2', hoja.merged_cells)
        self.assertEqual(hoja.print_title_rows, '$1:$2')
        self.assertEqual(hoja.freeze_panes, 'C3')
        self.assertEqual(hoja.auto_filter.ref, 'A5:Q41')
        self.assertEqual((hoja.page_setup.paperSize, hoja.page_setup.orientation), (5, 'landscape'))
        self.assertAlmostEqual(hoja.page_margins.top * 2.54, 4.5)
        self.assertAlmostEqual(hoja.page_margins.left * 72, 19)
        self.assertAlmostEqual(hoja.page_margins.right * 72, 19)
        self.assertAlmostEqual(hoja.page_margins.bottom * 72, 13)
        self.assertEqual([salto.id for salto in hoja.row_breaks.brk], [36])
        for fila in (4, 38):
            self.assertEqual([hoja[f'{c}{fila}'].value for c in ('G', 'J', 'M')], ['Entradas', 'Salidas', 'Saldo'])
            self.assertEqual(hoja[f'A{fila + 1}'].value, 'No.')
        self.assertEqual(hoja['A3'].value, 'KARDEX N° KDX-PR-01')
        self.assertEqual([hoja[c].value for c in ('A6', 'M6', 'N6', 'O6')], ['VIENEN', 0, 0, 0])
        self.assertEqual(hoja['A36'].value, 30)
        self.assertEqual(hoja['A37'].value, 'KARDEX N° KDX-PR-31 · Viene de Kardex N° KDX-PR-01')
        self.assertEqual([hoja[c].value for c in ('A40', 'M40', 'N40', 'O40')], ['VIENEN', 60, 5, 300])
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
        self.assertEqual([hoja[f'D{i}'].value for i in (8, 9, 10)], ['Unidad de Compras', 'PREVETEN', 'PREVETEN'])
        self.assertEqual([hoja[c].value for c in ('G9', 'H9', 'I9', 'J9', 'K9', 'L9', 'M9', 'N9', 'O9')],
                         [0, 0, 0, 1, 5, 5, 61, 5, 305])
        self.assertEqual(hoja['Q10'].value, 'Reversión')
        pdf = self.client.post(self.ruta('pdf'), seleccion)
        texto = PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
        self.assertRegex(texto, r'Proveedor/Dependencia')
        self.assertIn('Unidad de Compras', texto)
        self.assertEqual(texto.count('PREVETEN'), 2)
        self.assertIn('Reversión', texto)

    def test_excel_sin_movimientos(self):
        articulo = Articulo.objects.create(codigo='PR-VACIO', nombre='Sin movimientos')
        respuesta = self.client.get(reverse('almacen:exportar_kardex_excel', args=[articulo.pk]))
        hoja = load_workbook(BytesIO(respuesta.content)).active
        self.assertEqual(hoja['A5'].value, 'No hay movimientos para este artículo.')
        self.assertEqual([hoja[c].value for c in ('A6', 'M6', 'O6')], ['Totales', 0, 0])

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
