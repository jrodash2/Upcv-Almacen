"""Consultas de inventario actual y exportación para toma física y oficios."""
from decimal import Decimal

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .consumo_historico_division import lectura_consumos
from .disponibilidad import fuentes_departamento
from .formatos_cantidades import cantidad_formato, formato_excel_cantidad
from .models import Articulo, Departamento, DivisionAlmacen, DivisionArticulo, existencias_generales_articulos
from .orden_articulos import clave_codigo, orden_codigo
from .templatetags.moneda_filters import quetzales
from .utils import grupo_requerido
from .valoracion_inventario import CERO, costos_existencias, moneda, saldos_valorados

TITULOS = {
    'general': 'Inventario general',
    'renglon': 'Inventario por renglón presupuestario',
    'division': 'Inventario por división',
    'departamento': 'Inventario por departamento',
}
COLUMNAS_ARTICULO = ('Código', 'Artículo', 'Categoría', 'Renglón presupuestario', 'Unidad de medida')
COLUMNAS_COSTO = ('Costo unitario', 'Costo total')
SIN_RENGLON = Q(renglon_presupuestario__isnull=True) | Q(renglon_presupuestario='')
DESCRIPCIONES = {
    'general': (
        'Existencia física según el sistema y costos según la valoración del Kardex. '
        'Incluye todos los artículos del catálogo, incluso con saldo cero.'
    ),
    'renglon': 'Existencia física y valoración del Kardex, con filtro por renglón presupuestario.',
    'departamento': (
        'Saldos bajo resguardo por origen de asignación. Disponible excluye reservas y consumos. '
        'Las filas de división corresponden a ubicaciones activas de este departamento. '
        'El costo total corresponde a las unidades bajo resguardo, incluidas las reservadas.'
    ),
    'division': (
        'Saldos bajo resguardo de la división, después de liberaciones y consumos. '
        'Sin distribuir indica lo que todavía puede asignarse a ubicaciones. '
        'El costo total corresponde al compromiso vigente, incluidas las unidades reservadas.'
    ),
}


def datos_articulo(articulo):
    return (
        articulo.codigo, articulo.nombre, articulo.categoria.nombre if articulo.categoria_id else 'Sin categoría',
        articulo.renglon_presupuestario or 'Sin renglón',
        str(articulo.unidad_medida) if articulo.unidad_medida_id else 'Sin unidad',
    )


def filas_existencia(articulos):
    articulos = list(articulos)
    saldos = existencias_generales_articulos([a.pk for a in articulos])
    costos = costos_existencias(articulos)
    return [
        (*datos_articulo(a), a.ubicacion.nombre if a.ubicacion_id else 'Sin ubicación',
         'Activo' if a.activo else 'Inactivo', saldos[a.pk], *costos[a.pk])
        for a in articulos
    ]


def costos_bajo_resguardo(saldo, cantidad):
    unidades, importe = saldo
    if unidades <= 0:
        return CERO, CERO
    return moneda(importe / unidades), moneda(importe * max(0, cantidad) / unidades)


def filas_departamento(fuentes):
    fuentes = list(fuentes)
    saldos = saldos_valorados(fuente['articulo'].pk for fuente in fuentes)
    filas = []
    for fuente in fuentes:
        articulo = fuente['articulo']
        bajo_resguardo = max(0, fuente['cantidad_asignada'] - fuente['consumido'])
        filas.append((
            *datos_articulo(articulo), fuente['division'] or 'Asignación directa', fuente['fuente'],
            bajo_resguardo, fuente['reservado'], fuente['consumido'], fuente['disponible'],
            'Requiere revisión' if fuente['requiere_revision'] else '',
            *costos_bajo_resguardo(saldos[articulo.pk], bajo_resguardo),
        ))
    return filas


@lectura_consumos
def filas_division(asignaciones):
    asignaciones = list(asignaciones)
    saldos = saldos_valorados(asignacion.articulo_id for asignacion in asignaciones)
    filas = []
    for asignacion in asignaciones:
        consumido = asignacion.total_consumido
        reservado = asignacion.total_reservado
        vigente = asignacion.cantidad_vigente
        compromiso = vigente - consumido
        distribuido = asignacion.total_asignado_ubicaciones
        revisar = vigente < distribuido or distribuido < consumido + reservado
        activo = asignacion.activo and asignacion.division.activa
        estado = ', '.join(texto for texto, mostrar in (
            ('Asignación o división inactiva', not activo), ('Requiere revisión', revisar),
        ) if mostrar)
        filas.append((
            *datos_articulo(asignacion.articulo), compromiso, reservado, consumido,
            max(0, vigente - distribuido) if activo and not revisar else 0, estado,
            *costos_bajo_resguardo(saldos[asignacion.articulo_id], compromiso),
        ))
    return filas


def formatear_celda(columna, valor):
    if columna in COLUMNAS_COSTO:
        return quetzales(valor)
    if isinstance(valor, (int, Decimal)):
        return cantidad_formato(valor)
    return valor


def excel_inventario(reporte, subtitulo, fecha, columnas, filas):
    libro = Workbook()
    hoja = libro.active
    hoja.title = 'Inventario'
    for texto in (TITULOS[reporte], subtitulo, f'Generado el {fecha:%d/%m/%Y %H:%M}', DESCRIPCIONES[reporte]):
        hoja.append([texto])
        hoja.cell(hoja.max_row, 1).data_type = 's'
    columnas = list(columnas)
    toma_fisica = reporte in ('general', 'renglon')
    if toma_fisica:
        columnas.extend(('Conteo físico', 'Observaciones'))
    columnas_monetarias = {indice for indice, columna in enumerate(columnas, 1) if columna in COLUMNAS_COSTO}
    hoja.append(columnas)
    for fila in filas:
        hoja.append(fila)
        for celda in hoja[hoja.max_row]:
            if isinstance(celda.value, str):
                celda.data_type = 's'
            elif isinstance(celda.value, (int, Decimal)):
                celda.number_format = (
                    '"Q"#,##0.00' if celda.column in columnas_monetarias else formato_excel_cantidad(celda.value)
                )
    ultimo = get_column_letter(len(columnas))
    for indice in range(1, 5):
        hoja.merge_cells(start_row=indice, start_column=1, end_row=indice, end_column=len(columnas))
    hoja['A1'].font = Font(bold=True, size=16, color='173351')
    for celda in hoja[5]:
        celda.font = Font(color='FFFFFF', bold=True)
        celda.fill = PatternFill('solid', fgColor='254866')
        celda.alignment = Alignment(wrap_text=True, vertical='center')
        hoja.column_dimensions[celda.column_letter].width = 45 if celda.value == 'Artículo' else 22
    for celdas in hoja.iter_rows(min_row=6):
        for celda in celdas:
            celda.alignment = Alignment(vertical='top', wrap_text=True)
    hoja.row_dimensions[5].height = 32
    hoja.freeze_panes = 'C6'
    hoja.auto_filter.ref = f'A5:{ultimo}{hoja.max_row}'
    hoja.print_title_rows = '1:5'
    hoja.page_setup.orientation = hoja.ORIENTATION_LANDSCAPE
    hoja.page_setup.fitToWidth = 1
    hoja.page_setup.fitToHeight = 0
    hoja.sheet_properties.pageSetUpPr.fitToPage = True
    respuesta = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    respuesta['Content-Disposition'] = f'attachment; filename="inventario-{reporte}-{fecha:%Y-%m-%d}.xlsx"'
    libro.save(respuesta)
    return respuesta


@login_required
@grupo_requerido('Administrador', 'Almacen')
@require_GET
def reporte_inventario(request, reporte='general'):
    if reporte not in TITULOS:
        raise Http404
    descarga = request.GET.get('formato') == 'xlsx'
    fecha = timezone.localtime()
    subtitulo = 'Catálogo completo'
    campo = None
    articulos = Articulo.objects.select_related('categoria', 'unidad_medida', 'ubicacion').order_by(*orden_codigo(), 'pk')
    columnas = (*COLUMNAS_ARTICULO, 'Ubicación registrada', 'Estado del artículo', 'Existencia según sistema')
    consulta = articulos
    preparar_filas = filas_existencia

    if reporte == 'renglon':
        renglon = request.GET.get('renglon', '')
        renglones = Articulo.objects.exclude(SIN_RENGLON).order_by('renglon_presupuestario').values_list(
            'renglon_presupuestario', flat=True,
        ).distinct()
        campo = forms.Form()
        campo.fields['renglon'] = forms.ChoiceField(
            label='Renglón presupuestario', required=False, initial=renglon,
            choices=[('', 'Todos los renglones'), ('sin-renglon', 'Sin renglón')]
                    + [(f'codigo:{r}', r) for r in renglones],
            widget=forms.Select(attrs={'class': 'form-select'}),
        )
        if renglon == 'sin-renglon':
            consulta = consulta.filter(SIN_RENGLON)
            subtitulo = 'Artículos sin renglón registrado'
        elif renglon.startswith('codigo:') and renglon[7:] in renglones:
            consulta = consulta.filter(renglon_presupuestario=renglon[7:])
            subtitulo = f'Renglón {renglon[7:]}'
        elif renglon:
            raise Http404
        else:
            subtitulo = 'Todos los renglones'
    elif reporte in ('division', 'departamento'):
        modelo = DivisionAlmacen if reporte == 'division' else Departamento
        campo = forms.Form(request.GET if 'unidad' in request.GET else None)
        campo.fields['unidad'] = forms.ModelChoiceField(
            label='División' if reporte == 'division' else 'Departamento',
            queryset=modelo.objects.order_by('nombre', 'pk'), empty_label='Seleccione una unidad',
            widget=forms.Select(attrs={'class': 'form-select'}),
        )
        unidad = campo.cleaned_data['unidad'] if campo.is_valid() else None
        consulta = None
        if unidad is not None:
            subtitulo = unidad.nombre
            if reporte == 'division':
                consulta = DivisionArticulo.objects.filter(division=unidad).select_related(
                    'articulo__categoria', 'articulo__unidad_medida', 'division',
                ).order_by(*orden_codigo('articulo__codigo'), 'pk')
                preparar_filas = filas_division
                columnas = (*COLUMNAS_ARTICULO, 'Compromiso vigente', 'Reservado', 'Consumido',
                            'Sin distribuir a ubicaciones', 'Estado del saldo')
            else:
                consulta = sorted(
                    fuentes_departamento(unidad), key=lambda fila: (clave_codigo(fila['articulo'].codigo), fila['fuente']),
                )
                preparar_filas = filas_departamento
                columnas = (*COLUMNAS_ARTICULO, 'Origen', 'Referencia', 'Bajo resguardo',
                            'Reservado', 'Consumido', 'Disponible', 'Estado del saldo')

    columnas += COLUMNAS_COSTO
    pagina = None
    filas = []
    if consulta is not None:
        if descarga:
            return excel_inventario(reporte, subtitulo, fecha, columnas, preparar_filas(consulta))
        pagina = Paginator(consulta, 25).get_page(request.GET.get('pagina'))
        filas = preparar_filas(pagina.object_list)
    filas_visibles = [
        [formatear_celda(columna, valor) for columna, valor in zip(columnas, fila)]
        for fila in filas
    ]
    return render(request, 'almacen/reportes_inventario.html', {
        'reportes': TITULOS, 'reporte': reporte, 'titulo': TITULOS[reporte], 'subtitulo': subtitulo,
        'descripcion': DESCRIPCIONES[reporte], 'fecha': fecha, 'form': campo, 'columnas': columnas,
        'filas': filas_visibles,
        'pagina': pagina,
    }, status=400 if descarga else 200)
