from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods
from openpyxl import Workbook
from weasyprint import HTML

from .models import Articulo, Categoria, ConciliacionValoracion
from .utils import grupo_requerido
from .valoracion_inventario import TIPOS_AJUSTABLES, autorizar_ajuste, kardex_para_reporte, registrar_decision


class FiltrosConciliacion(forms.Form):
    desde = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    hasta = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    articulo = forms.CharField(required=False, label='Código o nombre del artículo')
    renglon = forms.CharField(required=False, label='Renglón')
    categoria = forms.ModelChoiceField(required=False, queryset=Categoria.objects.order_by('nombre'))
    tipo = forms.ChoiceField(required=False, choices=[('', 'Todos'), *ConciliacionValoracion.TIPOS])
    estado = forms.ChoiceField(required=False, choices=[('', 'Todos'), *ConciliacionValoracion.ESTADOS])


class FormEvidencia(forms.Form):
    justificacion = forms.CharField(label='Justificación técnica', widget=forms.Textarea(attrs={'rows': 3}))
    documento = forms.CharField(label='Documento de respaldo', max_length=150)


class FormAjuste(FormEvidencia):
    valor_documentado = forms.DecimalField(
        label='Valor total documentado de las existencias', max_digits=28, decimal_places=2, required=False,
    )

    def __init__(self, incidencia, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if incidencia.tipo == 'residuo':
            self.fields.pop('valor_documentado')
        else:
            self.fields['valor_documentado'].required = True


def _excel(nombre, encabezados, filas):
    libro = Workbook()
    hoja = libro.active
    hoja.title = nombre
    hoja.append(encabezados)
    for valores in filas:
        hoja.append(valores)
        for celda in hoja[hoja.max_row]:
            if isinstance(celda.value, str):
                celda.data_type = 's'
            elif isinstance(celda.value, int) and not isinstance(celda.value, bool):
                celda.number_format = '#,##0'
            elif celda.value is not None:
                celda.number_format = '"Q"#,##0.00'
    hoja.freeze_panes = 'A2'
    hoja.auto_filter.ref = hoja.dimensions
    respuesta = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    respuesta['Content-Disposition'] = f'attachment; filename="{nombre}.xlsx"'
    libro.save(respuesta)
    return respuesta


@login_required
@grupo_requerido('Administrador')
@require_GET
def conciliaciones(request):
    filtros = FiltrosConciliacion(request.GET)
    filas = ConciliacionValoracion.objects.select_related('articulo__categoria', 'movimiento')
    if filtros.is_valid():
        datos = filtros.cleaned_data
        if datos['desde']:
            filas = filas.filter(fecha__date__gte=datos['desde'])
        if datos['hasta']:
            filas = filas.filter(fecha__date__lte=datos['hasta'])
        if datos['articulo']:
            filas = filas.filter(Q(articulo__codigo__icontains=datos['articulo'])
                                | Q(articulo__nombre__icontains=datos['articulo']))
        for campo, consulta in [('renglon', 'articulo__renglon_presupuestario'),
                                ('categoria', 'articulo__categoria'), ('tipo', 'tipo'), ('estado', 'estado')]:
            if datos[campo]:
                filas = filas.filter(**{consulta: datos[campo]})
    else:
        filas = filas.none()
    formato = request.GET.get('exportar')
    contexto = {'filas': filas, 'filtros': filtros}
    if formato == 'excel':
        return _excel('Conciliacion', [
            'Código', 'Artículo', 'Renglón', 'Categoría', 'Fecha', 'Tipo', 'Estado',
            'Existencia', 'Valor', 'Promedio', 'Diferencia', 'Movimiento',
        ], ([
            f.articulo.codigo, f.articulo.nombre, f.articulo.renglon_presupuestario,
            str(f.articulo.categoria or ''), timezone.localdate(f.fecha).strftime('%d/%m/%Y'),
            f.get_tipo_display(), f.get_estado_display(), f.cantidad, f.valor_calculado,
            f.costo_promedio, f.diferencia, f.movimiento.numero_kardex if f.movimiento_id else '',
        ] for f in filas))
    if formato == 'pdf':
        html = render_to_string('almacen/conciliacion_pdf.html', contexto)
        return HttpResponse(HTML(string=html).write_pdf(), content_type='application/pdf')
    return render(request, 'almacen/conciliaciones.html', contexto)


@login_required
@grupo_requerido('Administrador')
@require_http_methods(['GET', 'POST'])
def detalle_conciliacion(request, pk):
    incidencia = get_object_or_404(ConciliacionValoracion.objects.select_related(
        'articulo', 'movimiento', 'ajustevaloracion__autorizado_por',
    ), pk=pk)
    puede_autorizar = request.user.groups.filter(name='Administrador').exists()
    accion = request.POST.get('accion') if request.method == 'POST' else None
    decidir = accion in ('revision', 'rechazada')
    form = FormAjuste(incidencia, request.POST if request.method == 'POST' and not decidir else None)
    revision = FormEvidencia(request.POST if decidir else None, auto_id='revision_%s')
    if decidir and revision.is_valid():
        try:
            registrar_decision(pk, request.user, accion, **revision.cleaned_data)
        except ValidationError as error:
            revision.add_error(None, error)
        else:
            messages.success(request, 'Decisión registrada.')
            return redirect('almacen:detalle_conciliacion', pk=pk)
    if request.method == 'POST' and not decidir and form.is_valid():
        try:
            autorizar_ajuste(pk, request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, 'Ajuste monetario registrado.')
            return redirect('almacen:detalle_conciliacion', pk=pk)
    return render(request, 'almacen/detalle_conciliacion.html', {
        'incidencia': incidencia, 'form': form, 'form_revision': revision,
        'decisiones': incidencia.decisiones.select_related('usuario'),
        'puede_revisar': puede_autorizar and incidencia.estado in ('detectada', 'rechazada'),
        'puede_rechazar': puede_autorizar and incidencia.estado in ('detectada', 'revision'),
        'puede_autorizar': puede_autorizar and incidencia.tipo in TIPOS_AJUSTABLES
        and incidencia.estado in ('detectada', 'revision'),
    })


@login_required
@grupo_requerido('Administrador', 'Almacen')
@require_GET
def kardex_excel(request, articulo_id):
    articulo = get_object_or_404(Articulo, pk=articulo_id)
    filas, totales = kardex_para_reporte(articulo.pk)
    valores = [
        [timezone.localdate(fila.fecha).strftime('%d/%m/%Y'), fila.numero_kardex,
         'Ajuste de valoración' if fila.es_ajuste else fila.tipo_movimiento,
         'Reversión' if fila.es_reversion else ('Revertido' if fila.esta_revertido else ''),
         fila.entrada_cantidad, fila.entrada_costo_total,
         fila.salida_cantidad, fila.salida_costo_total, fila.importe_ajuste,
         fila.saldo_calculado, fila.saldo_costo_total, fila.precio_unitario_saldo,
         fila.observacion or '']
        for fila in filas
    ]
    valores.append(['', '', 'Totales', '', totales['total_ingresos'], totales['total_costo_ingresos'],
                    totales['total_salidas'], totales['total_costo_salidas'], totales['total_ajustes'],
                    totales['saldo_final_unidades'], totales['saldo_final_costo'], None,
                    'Diferencia de valoración pendiente' if totales['diferencia'] else ''])
    return _excel('Kardex', ['Fecha', 'Referencia', 'Tipo', 'Estado', 'Entrada', 'Valor entrada',
                            'Salida', 'Valor salida', 'Ajuste', 'Saldo físico', 'Saldo monetario',
                            'Costo promedio', 'Documento / observación'], valores)
