from datetime import date
from io import BytesIO

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook
from pypdf import PdfReader

from .models import Articulo, DetalleFactura, Kardex, form1h


class KardexExportacionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.articulo = Articulo.objects.create(codigo='PR-707', nombre='Cajas', renglon_presupuestario='268')
        cls.usuario = User.objects.create_user(username='almacen-kardex')
        cls.usuario.groups.add(Group.objects.get_or_create(name='Almacen')[0])
        factura = form1h.objects.create(
            numero_factura='=1+1', fecha_factura=date(2026, 12, 7), numero_serie=70000, estado='confirmado',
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
        self.assertRegex(segunda, r'VIENEN\s+60\s+Q5\.00\s+Q300\.00')
        self.assertNotIn('Totales', primera)
        self.assertRegex(segunda, r'Totales\s+62\s+Q310\.00')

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
        self.assertEqual((hoja['L2'].value, hoja['L3'].value), (4, 31))
        self.assertEqual((hoja['H2'].value, hoja['H3'].value, hoja['I3'].value), (8, 62, 310))
        self.assertEqual((hoja['M2'].value, hoja['M2'].data_type), ('=1+1', 's'))
        self.assertEqual(hoja['N2'].value.date(), date(2026, 12, 7))
        self.assertEqual((hoja['A4'].value, hoja['C4'].value, hoja['H4'].value), ('Totales seleccionados', 4, 62))

    def test_excel_completo_tiene_todas_las_lineas_y_formato_de_impresion(self):
        hoja = load_workbook(BytesIO(self.client.get(self.ruta('excel')).content)).active
        self.assertEqual((hoja.max_row, hoja['L32'].value, hoja['A33'].value), (33, 31, 'Totales'))
        self.assertEqual((hoja.page_setup.paperSize, hoja.page_setup.orientation), (5, 'landscape'))
        self.assertEqual([salto.id for salto in hoja.row_breaks.brk], [31])
        web = self.client.get(reverse('almacen:historial_kardex', args=[self.articulo.pk]))
        self.assertContains(web, 'Documento de factura')
        self.assertContains(web, '<tfoot>')
        self.assertContains(web, 'Descargar Excel de la selección')
        self.assertNotContains(web, 'Correlativo')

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
