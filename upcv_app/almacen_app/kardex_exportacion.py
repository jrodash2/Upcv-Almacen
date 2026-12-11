"""Datos de presentación del Kardex y cortes de hoja, sin cambiar la valoración."""
from datetime import date
from decimal import Decimal
from textwrap import wrap

from django.utils.timezone import localdate
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.worksheet.page import PageMargins
from openpyxl.worksheet.pagebreak import Break

from .models import DetalleFactura, ReversionMovimiento

LINEAS_POR_HOJA = 30
MARGEN_MEMBRETE_CM = 4.5
MARGEN_LATERAL_PT = 19
MARGEN_INFERIOR_PT = 13
CERO = Decimal('0.00')


def preparar_lineas(movimientos):
    originales = {
        pk: (factura_id, departamento or destino)
        for pk, factura_id, departamento, destino in ReversionMovimiento.objects.filter(
            movimiento_reversion_id__in=[mov.pk for mov in movimientos if mov.es_reversion],
        ).values_list(
            'movimiento_reversion_id', 'movimiento_original__fuente_factura_id',
            'movimiento_original__fuente_despacho__requerimiento__departamento__nombre',
            'movimiento_original__fuente_asignacion__destino__nombre',
        )
    }
    fuentes = {mov.fuente_factura_id for mov in movimientos if mov.fuente_factura_id}
    fuentes.update(factura_id for factura_id, _ in originales.values() if factura_id)
    documentos = {
        pk: (numero, fecha, (nombre or '').strip() or proveedor or dependencia or '')
        for pk, numero, fecha, nombre, proveedor, dependencia in DetalleFactura.objects.filter(
            pk__in=fuentes,
        ).values_list(
            'pk', 'form1h__numero_factura', 'form1h__fecha_factura',
            'form1h__proveedor_nombre', 'form1h__proveedor__nombre', 'form1h__dependencia__nombre',
        )
    }
    for numero_linea, mov in enumerate(movimientos, 1):
        mov.linea_kardex = numero_linea
        factura_original, dependencia = originales.get(mov.pk, (None, None))
        mov.numero_documento, mov.fecha_documento, proveedor = documentos.get(
            mov.fuente_factura_id or factura_original, ('', None, ''),
        )
        if mov.fuente_despacho_id:
            dependencia = mov.fuente_despacho.requerimiento.departamento.nombre
        elif mov.fuente_asignacion_id:
            dependencia = mov.fuente_asignacion.destino.nombre
        mov.proveedor_dependencia = dependencia or proveedor
        mov.estado_kardex = (
            'Revertido' if mov.esta_revertido else 'Reversión' if mov.es_reversion
            else 'Revisar costo' if mov.sin_costo else 'Activo'
        )
        marcas = [mov.estado_kardex] if mov.esta_revertido or mov.es_reversion else []
        if mov.sin_costo:
            marcas.append('Revisar costo')
        mov.marcas_kardex = marcas
        mov.costo_unitario_entrada = mov.precio_unitario if mov.es_entrada else CERO
        mov.costo_unitario_salida = mov.precio_unitario if mov.es_salida else CERO


def totales_seleccion(movimientos):
    ultima = movimientos[-1]
    return {
        'total_ingresos': sum(mov.entrada_cantidad for mov in movimientos),
        'total_costo_ingresos': sum(mov.entrada_costo_total for mov in movimientos),
        'total_salidas': sum(mov.salida_cantidad for mov in movimientos),
        'total_costo_salidas': sum(mov.salida_costo_total for mov in movimientos),
        'saldo_final_unidades': ultima.saldo_calculado,
        'saldo_final_costo': ultima.saldo_costo_total,
    }


def hojas_kardex(movimientos, seleccion):
    hojas = []
    for inicio in range(0, len(seleccion), LINEAS_POR_HOJA):
        lineas = seleccion[inicio:inicio + LINEAS_POR_HOJA]
        anterior = movimientos[lineas[0].linea_kardex - 2] if lineas[0].linea_kardex > 1 else None
        hojas.append({
            'numero_kardex': lineas[0].numero_kardex,
            'referencia_anterior': hojas[-1]['numero_kardex'] if hojas else None,
            'saldo_unidades': anterior.saldo_calculado if anterior else 0,
            'saldo_costo_unitario': anterior.precio_unitario_saldo if anterior else CERO,
            'saldo_costo_total': anterior.saldo_costo_total if anterior else CERO,
            'lineas': lineas,
        })
    return hojas or [{'lineas': []}]


def _agregar_fila_excel(hoja, valores, *, destacada=False):
    hoja.append(valores)
    fuente = Font(name='Calibri', size=8, bold=destacada, color='FF000000')
    for celda in hoja[hoja.max_row]:
        celda.font = fuente
        if isinstance(celda.value, str):
            celda.data_type = 's'
        elif isinstance(celda.value, date):
            celda.number_format = 'dd/mm/yyyy'
        elif celda.column in (8, 9, 11, 12, 14, 15):
            celda.number_format = '"Q"#,##0.00'
        elif celda.column in (7, 10, 13):
            celda.number_format = '#,##0'
        celda.alignment = Alignment(vertical='center', wrap_text=celda.column in (4, 5, 16, 17))


def libro_kardex(articulo, hojas, totales, *, seleccion):
    libro = Workbook()
    hoja = libro.active
    hoja.title = 'Kardex'
    ficha = (
        f'Código {articulo.codigo} · Renglón {articulo.renglon_presupuestario or "—"} · '
        f'Unidad de medida {articulo.unidad_medida or "—"} · Categoría {articulo.categoria or "S/C"}'
    )
    for texto, fuente, ancho_estimado in ((f'Kardex · {articulo.nombre}', 14, 110), (ficha, 11, 150)):
        hoja.append([texto])
        fila = hoja.max_row
        hoja.merge_cells(start_row=fila, start_column=1, end_row=fila, end_column=17)
        celda = hoja.cell(fila, 1)
        celda.font = Font(name='Calibri', size=fuente, color='FF000000', bold=fila == 1)
        celda.alignment = Alignment(wrap_text=True, vertical='center')
        hoja.row_dimensions[fila].height = (fuente + 4) * len(wrap(texto, width=ancho_estimado)) + 4
    filas_articulo = hoja.max_row

    for indice, bloque in enumerate(hojas):
        if indice:
            hoja.row_breaks.append(Break(id=hoja.max_row))
        if bloque['lineas']:
            referencia = f'KARDEX N° {bloque["numero_kardex"]}'
            if bloque['referencia_anterior']:
                referencia += f' · Viene de Kardex N° {bloque["referencia_anterior"]}'
            _agregar_fila_excel(hoja, [referencia], destacada=True)
        if seleccion:
            _agregar_fila_excel(hoja, [
                'Selección de líneas. Los saldos conservan el historial completo, incluidas las líneas omitidas.',
            ])
            hoja.row_dimensions[hoja.max_row].height = 16
        _agregar_fila_excel(hoja, [None] * 4 + ['Documento', None, 'Entradas', None, None,
                                               'Salidas', None, None, 'Saldo'], destacada=True)
        # Centrar por grupo sin combinar celdas dentro del rango del filtro.
        for columna in range(5, 16):
            hoja.cell(hoja.max_row, columna).alignment = Alignment(horizontal='centerContinuous', vertical='center')
        _agregar_fila_excel(hoja, [
            'No.', 'Fecha', 'Descripción', 'Proveedor/Dependencia', 'No. de factura', 'Fecha de factura',
            'Unidades', 'Costo U.', 'Costo T.', 'Unidades', 'Costo U.', 'Costo T.', 'Unidades', 'Costo U.', 'Costo T.',
            'Observación', 'Estado',
        ], destacada=True)
        hoja.row_dimensions[hoja.max_row].height = 18
        if indice == 0:
            fila_columnas = hoja.max_row
        if not bloque['lineas']:
            _agregar_fila_excel(hoja, ['No hay movimientos para este artículo.'])
            continue
        _agregar_fila_excel(hoja, ['VIENEN', *([None] * 11), bloque['saldo_unidades'],
                                  bloque['saldo_costo_unitario'], bloque['saldo_costo_total']], destacada=True)
        for mov in bloque['lineas']:
            _agregar_fila_excel(hoja, [
                mov.linea_kardex, localdate(mov.fecha), mov.get_tipo_movimiento_display(), mov.proveedor_dependencia,
                mov.numero_documento or None, mov.fecha_documento,
                mov.entrada_cantidad, mov.costo_unitario_entrada, mov.entrada_costo_total,
                mov.salida_cantidad, mov.costo_unitario_salida, mov.salida_costo_total,
                mov.saldo_calculado, mov.precio_unitario_saldo, mov.saldo_costo_total,
                mov.observacion or '', ' · '.join(mov.marcas_kardex) or mov.estado_kardex,
            ])

    ultima_fila_datos = hoja.max_row
    _agregar_fila_excel(hoja, [
        'Totales seleccionados' if seleccion else 'Totales', *([None] * 5),
        totales['total_ingresos'], None, totales['total_costo_ingresos'],
        totales['total_salidas'], None, totales['total_costo_salidas'],
        totales['saldo_final_unidades'], None, totales['saldo_final_costo'],
        'Saldo de la última línea seleccionada' if seleccion else None,
    ], destacada=True)
    hoja.merge_cells(start_row=hoja.max_row, start_column=1, end_row=hoja.max_row, end_column=6)
    for columna, ancho in zip('ABCDEFGHIJKLMNOPQ', (5, 12, 11, 33, 18, 13, 9, 11, 13, 9, 11, 13, 9, 11, 13, 54, 14)):
        hoja.column_dimensions[columna].width = ancho
    hoja.freeze_panes = f'C{filas_articulo + 1}'
    hoja.auto_filter.ref = f'A{fila_columnas}:Q{ultima_fila_datos}'
    hoja.print_title_rows = f'1:{filas_articulo}'
    margen_lateral = MARGEN_LATERAL_PT / 72
    hoja.page_margins = PageMargins(
        left=margen_lateral, right=margen_lateral, top=MARGEN_MEMBRETE_CM / 2.54,
        bottom=MARGEN_INFERIOR_PT / 72, header=0, footer=3 / 72,
    )
    hoja.oddFooter.right.text = 'Página &P de &N'
    hoja.oddFooter.right.size = 7
    hoja.page_setup.paperSize = hoja.PAPERSIZE_LEGAL
    hoja.page_setup.orientation = hoja.ORIENTATION_LANDSCAPE
    hoja.page_setup.fitToWidth = 1
    hoja.page_setup.fitToHeight = 0
    hoja.sheet_properties.pageSetUpPr.fitToPage = True
    return libro
