from . import kardex_exportacion, valoracion_inventario as valoracion
import uuid

from .consumo_historico_division import contexto_lectura, lectura_consumos

from .formatos_cantidades import cantidad_formato, formato_excel_cantidad
from .categorias_solicitud import filtrar_por_tipos, tipo_categoria
from .disponibilidad import (fuentes_departamento, totales_departamento, bloquear_departamento, validar_y_reservar, liberar_reservas_division, resumen_global_articulo)
from datetime import datetime, timezone
from venv import logger
from django import forms
from django.forms import IntegerField
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login as auth_login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import Group, User
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.urls import reverse
from .form import DependenciaForm, DetalleFacturaForm, DetalleRequerimientoForm, DetalleRequerimientoFormSet, Form1hForm, PerfilForm, ProgramaForm, RequerimientoForm, ReversionMovimientoForm, UserCreateForm, UserEditForm, UserCreateForm, UbicacionForm, UnidadDeMedidaForm, CategoriaForm, ProveedorForm, ArticuloForm, DepartamentoForm, SerieForm, AsignacionDetalleFacturaForm, UsuarioDepartamentoForm, InstitucionForm, SolicitudRequerimientoForm, DetalleSolicitudRequerimientoFormSet, DivisionAlmacenForm, DivisionUbicacionForm, DivisionArticuloForm
from .models import existencia_general_articulo, ContadorDetalleFactura, DetalleFactura, DetalleFacturaDivision, DetalleRequerimiento, HistorialTransferencia, InventarioDetalle, LineaLibre, Perfil, Requerimiento, ReversionMovimiento, Ubicacion, UnidadDeMedida, Categoria, Proveedor, Articulo, Departamento, Kardex, AsignacionDetalleFactura, Movimiento, FraseMotivacional, Serie, form1h, Dependencia, Programa, LineaReservada, UsuarioDepartamento, Institucion, SolicitudRequerimiento, DetalleSolicitudRequerimiento, DivisionAlmacen, DivisionUbicacion, DivisionArticulo, DivisionArticuloUbicacion
from django.views.generic import CreateView
from django.views.generic import ListView
from django.urls import reverse_lazy
from django.http import Http404, HttpResponseNotAllowed, JsonResponse
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.contrib import messages
from .utils import reservar_lineas
from .models import LineaLibre, ContadorDetalleFactura, LineaReservada
from django.views.decorators.http import require_POST
from django.views.generic import ListView, CreateView, UpdateView, DeleteView
from .models import Serie
from django.db import models
from django.db.models.deletion import ProtectedError
from django.db.models import Sum, Max, F, Value, Count, Q, Case, When, Exists, OuterRef, Subquery, IntegerField
from django.contrib.auth.decorators import login_required, user_passes_test
from collections import defaultdict
from django.shortcuts import get_object_or_404, redirect
from django.contrib import messages
import json
from django.contrib.auth.models import Group
from .utils import grupo_requerido
from django.views.decorators.http import require_GET
from django.db.models.functions import Coalesce
from django.db import transaction, IntegrityError
from django.db.models import Sum
from django.shortcuts import render
from .models import DetalleFactura, AsignacionDetalleFactura, Articulo
from django.template.loader import render_to_string
from django.template.loader import get_template
from django.http import HttpResponse
from xhtml2pdf import pisa
from weasyprint import HTML
from django.db.models.functions import Cast, TruncWeek
from django.utils import timezone
from datetime import timedelta
from reportlab.lib.pagesizes import landscape, letter
from reportlab.pdfgen import canvas
from reportlab.lib.units import inch
import datetime
from django.core.mail import send_mail
from django.conf import settings
from django.utils.html import strip_tags
from decimal import Decimal, InvalidOperation
from datetime import datetime  
from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from openpyxl.styles import Alignment, Font
import re
import base64
import io
import os

from django.core.mail import BadHeaderError
from smtplib import SMTPException
from django.core.files.base import ContentFile
from django.views.decorators.http import require_http_methods
from .carga_inicial import analizar_excel, carga_ya_procesada, hash_archivo
from .models import CargaInicialInventario, CargaInicialInventarioDetalle


def _contexto_carga_inicial(**extra):
    contexto = {
        'historial': CargaInicialInventario.objects.select_related('usuario').all()[:50],
    }
    contexto.update(extra)
    return contexto


@login_required
@grupo_requerido('Administrador')
@require_http_methods(['GET', 'POST'])
def carga_inicial(request):
    if request.method == 'GET':
        request.session.pop('carga_inicial_pendiente', None)
        return render(request, 'almacen/carga_inicial.html', _contexto_carga_inicial())

    archivo = request.FILES.get('archivo')
    if not archivo or os.path.splitext(archivo.name)[1].lower() != '.xlsx':
        messages.error(request, 'Debe cargar un archivo Excel en formato .xlsx.')
        return render(request, 'almacen/carga_inicial.html', _contexto_carga_inicial())
    contenido = archivo.read()
    try:
        if carga_ya_procesada(contenido):
            messages.error(request, 'Este archivo ya fue procesado. No se duplicará el stock inicial.')
            return render(request, 'almacen/carga_inicial.html', _contexto_carga_inicial())
        filas = analizar_excel(contenido)
    except Exception:
        messages.error(request, 'No fue posible leer el archivo Excel.')
        return render(request, 'almacen/carga_inicial.html', _contexto_carga_inicial())
    if not filas:
        messages.error(request, 'La carga contiene errores. Corrija el archivo antes de confirmar.')
        return render(request, 'almacen/carga_inicial.html', _contexto_carga_inicial())

    hay_errores = any(fila['errores'] for fila in filas)
    hay_existentes = any(fila['estado'] == 'actualizar' for fila in filas)
    hay_stock_previo = any(fila['tiene_movimientos'] for fila in filas)
    request.session['carga_inicial_pendiente'] = {
        'nombre': os.path.basename(archivo.name),
        'contenido': base64.b64encode(contenido).decode('ascii'),
        'hash': hash_archivo(contenido),
    }
    if hay_errores:
        messages.error(request, 'La carga contiene errores. Corrija el archivo antes de confirmar.')
    elif hay_existentes:
        messages.warning(request, 'Algunos códigos ya existen y serán actualizados.')
    return render(request, 'almacen/carga_inicial.html', _contexto_carga_inicial(
        filas=filas, nombre_archivo=archivo.name, hay_errores=hay_errores,
        hay_stock_previo=hay_stock_previo,
    ))


@login_required
@grupo_requerido('Administrador')
@require_POST
def confirmar_carga_inicial(request):
    pendiente = request.session.get('carga_inicial_pendiente')
    if not pendiente:
        messages.error(request, 'Debe previsualizar un archivo antes de confirmar.')
        return redirect('almacen:carga_inicial')
    try:
        contenido = base64.b64decode(pendiente['contenido'])
        filas = analizar_excel(contenido)
    except Exception:
        messages.error(request, 'No fue posible leer el archivo Excel.')
        return redirect('almacen:carga_inicial')
    if hash_archivo(contenido) != pendiente['hash'] or any(fila['errores'] for fila in filas):
        messages.error(request, 'La carga contiene errores. Corrija el archivo antes de confirmar.')
        return redirect('almacen:carga_inicial')
    if carga_ya_procesada(contenido):
        messages.error(request, 'Este archivo ya fue procesado. No se duplicará el stock inicial.')
        return redirect('almacen:carga_inicial')
    if any(fila['tiene_movimientos'] for fila in filas) and request.POST.get('confirmar_stock_existente') != '1':
        messages.error(request, 'Debe confirmar expresamente la carga sobre artículos con movimientos existentes.')
        return redirect('almacen:carga_inicial')

    try:
        with transaction.atomic():
            carga = CargaInicialInventario.objects.create(
                archivo=ContentFile(contenido, name=pendiente['nombre']),
                nombre_archivo=pendiente['nombre'], hash_archivo=pendiente['hash'],
                usuario=request.user, total_filas=len(filas), filas_validas=len(filas), filas_error=0,
            )
            formulario = form1h.objects.create(
                estado='confirmado', proveedor_nombre='CARGA INICIAL', nit_proveedor='CARGA-INICIAL',
                numero_factura=f'CARGA-INICIAL-{carga.pk}-{timezone.localdate():%Y%m%d}',
                fecha_factura=timezone.localdate(),
            )
            contador, _ = ContadorDetalleFactura.objects.select_for_update().get_or_create(id=1)
            from django.db.models.functions import Lower

            list(Articulo.objects.select_for_update().alias(codigo_normalizado=Lower('codigo')).filter(
                codigo_normalizado__in=[fila['codigo'].lower() for fila in filas]).order_by('pk'))
            for fila in filas:
                categoria = None
                if fila['categoria']:
                    categoria = Categoria.objects.filter(nombre__iexact=fila['categoria']).first()
                    if not categoria:
                        categoria = Categoria.objects.create(nombre=fila['categoria'])
                unidad = UnidadDeMedida.objects.filter(nombre__iexact=fila['unidad']).first()
                if not unidad:
                    simbolo = ''.join(palabra[0] for palabra in fila['unidad'].split())[:10] or 'U'
                    unidad = UnidadDeMedida.objects.create(nombre=fila['unidad'], simbolo=simbolo.upper())
                articulo = Articulo.objects.filter(codigo__iexact=fila['codigo']).first()
                if articulo:
                    articulo.nombre = fila['nombre']
                    articulo.renglon_presupuestario = fila['renglon'] or None
                    articulo.categoria = categoria
                    articulo.unidad_medida = unidad
                    articulo.save(update_fields=['nombre', 'renglon_presupuestario', 'categoria', 'unidad_medida'])
                else:
                    articulo = Articulo.objects.create(
                        codigo=fila['codigo'], nombre=fila['nombre'],
                        renglon_presupuestario=fila['renglon'] or None,
                        categoria=categoria, unidad_medida=unidad,
                    )
                renglon_numerico = int(''.join(re.findall(r'\d+', fila['renglon'])) or 0)
                detalle = DetalleFactura.objects.create(
                    form1h=formulario, articulo=articulo, cantidad=fila['cantidad'],
                    precio_unitario=Decimal(fila['costo_unitario']), precio_total=Decimal(fila['total']),
                    id_linea=contador.contador, renglon=renglon_numerico,
                )
                contador.contador += 1
                CargaInicialInventarioDetalle.objects.create(
                    carga=carga, codigo=fila['codigo'], articulo=articulo, nombre=fila['nombre'],
                    renglon=fila['renglon'], categoria=fila['categoria'], unidad=fila['unidad'],
                    cantidad=fila['cantidad'], costo_unitario=fila['costo_unitario'], total=fila['total'],
                    estado=fila['estado'], mensaje='; '.join(fila['advertencias']),
                )
            contador.save(update_fields=['contador'])
    except Exception as error:
        messages.error(request, f'No fue posible procesar la carga inicial: {error}')
        return redirect('almacen:carga_inicial')
    request.session.pop('carga_inicial_pendiente', None)
    messages.success(request, 'Carga inicial procesada correctamente.')
    return redirect('almacen:carga_inicial')


@login_required
@grupo_requerido('Administrador')
def carga_inicial_historial(request):
    return render(request, 'almacen/carga_inicial_historial.html', _contexto_carga_inicial())


@login_required
@grupo_requerido('Administrador')
def carga_inicial_plantilla(request):
    libro = Workbook()
    hoja = libro.active
    hoja.title = 'Carga Inicial'
    encabezados = ['Código', 'Renglón', 'Artículo', 'Categoría', 'Unidad de medida', 'Cantidad inicial', 'Costo unitario']
    hoja.append(encabezados)
    for celda in hoja[1]:
        celda.font = Font(bold=True)
    hoja.freeze_panes = 'A2'
    salida = io.BytesIO()
    libro.save(salida)
    respuesta = HttpResponse(
        salida.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    respuesta['Content-Disposition'] = 'attachment; filename="plantilla_carga_inicial.xlsx"'
    return respuesta

@login_required
@grupo_requerido('Administrador', 'Almacen')
def exportar_detalle_factura_excel(request, form1h_id):
    form1h_instance = get_object_or_404(form1h, id=form1h_id)
    detalles = DetalleFactura.objects.filter(form1h=form1h_instance)

    # Crear archivo Excel
    wb = Workbook()
    ws = wb.active
    ws.title = "Detalle Factura"

    # Información superior
    ws["A1"] = "Dependencia:"
    ws["B1"] = str(form1h_instance.dependencia)
    ws["D1"] = "Factura:"
    ws["E1"] = form1h_instance.numero_factura

    ws["A2"] = "Programa:"
    ws["B2"] = str(form1h_instance.programa)
    ws["D2"] = "Fecha:"
    ws["E2"] = form1h_instance.fecha_factura
    ws["E2"].number_format = "DD/MM/YYYY"

    ws["A3"] = "Proveedor:"
    ws["B3"] = str(form1h_instance.proveedor)
    ws["D3"] = "Orden Compra:"
    ws["E3"] = form1h_instance.orden_compra

    # Encabezados
    headers = [
        "Cantidad", "Detalle", "Renglón", "Folio Almacén",
        "Precio Unidad", "Valor Total", "Folio Inventario", "Nomenclatura"
    ]
    ws.append([])
    ws.append(headers)

    # Filas de datos
    for d in detalles:
        inventarios = d.inventarios.all()
        if inventarios.exists():
            for i, inv in enumerate(inventarios):
                if i == 0:
                    ws.append([
                        d.cantidad,
                        d.articulo.nombre,
                        d.renglon,
                        getattr(d, 'numero_linea', ''),
                        d.precio_unitario,
                        d.precio_total,
                        inv.folio_inventario,
                        inv.nomenclatura
                    ])
                else:
                    ws.append([
                        "", "", "", "", "", "",
                        inv.folio_inventario,
                        inv.nomenclatura
                    ])
        else:
            ws.append([
                d.cantidad,
                d.articulo.nombre,
                d.renglon,
                getattr(d, 'numero_linea', ''),
                d.precio_unitario,
                d.precio_total,
                "-", "-"
            ])

    for row in ws.iter_rows(min_row=6, min_col=1, max_col=1):
        for cell in row:
            cell.number_format = formato_excel_cantidad(cell.value)

    for row in ws.iter_rows(min_row=5, min_col=5, max_col=6):
        for cell in row:
            cell.number_format = '"Q"#,##0.00'

    # Alinear texto en celdas
    for row in ws.iter_rows():
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    # Ajustar ancho de columnas automáticamente (opcional)
    for col in ws.columns:
        max_length = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            if cell.value:
                max_length = max(max_length, len(str(cell.value)))
        ws.column_dimensions[col_letter].width = max_length + 2

    # Nombre archivo usando los campos correctos
    serie_texto = str(form1h_instance.serie.serie) if form1h_instance.serie else ''
    numero = str(form1h_instance.numero_serie) if form1h_instance.numero_serie else ''
    nombre_archivo = f"formulario_1h_{serie_texto} {numero}".strip()

    # Crear respuesta HTTP
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="{nombre_archivo}.xlsx"'
    wb.save(response)
    return response



def enviar_correo_asignacion(articulo, departamento, usuario):
    asunto = f"Asignación de artículo: {articulo.nombre}"
    mensaje = f"Se ha asignado el artículo {articulo.nombre} a {departamento.nombre}. para ver mas detalles ingrese con sus credenciales a la Aplicación de Gestión de Almacen"
    destinatario = usuario.email

    try:
        send_mail(
            asunto,
            mensaje,
            'informatica@upcv.gob.gt',
            [destinatario],
            fail_silently=False,
        )
        logger.info(f"Correo enviado correctamente a {destinatario}")
    except BadHeaderError:
        logger.error("Header del correo es incorrecto")
    except SMTPException as e:
        logger.error(f"Error al enviar el correo: {e}")


@login_required
@grupo_requerido('Administrador', 'Almacen')
def exportar_detalle_factura_pdf(request, form1h_id):
    form1h_instance = get_object_or_404(form1h, id=form1h_id)
    detalles = DetalleFactura.objects.filter(form1h=form1h_instance)
    institucion = Institucion.objects.first()  # Opcional, si ya lo usas en otros PDF

    total_factura = form1h_instance.calcular_total_factura()

    html_string = render_to_string('almacen/pdf_detalle_factura.html', {
        'form1h_instance': form1h_instance,
        'detalles': detalles,
        'institucion': institucion,
        'total_factura': total_factura,
    })

    pdf_file = HTML(string=html_string, base_url=request.build_absolute_uri('/')).write_pdf()

    response = HttpResponse(pdf_file, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="detalle_factura_{form1h_instance.id}.pdf"'
    return response

def libro_ingresos_pdf(request):
    # Filtros para fecha (si es que se aplican)
    fecha_inicio = request.GET.get('fecha_inicio', '2025-01-01')
    fecha_fin = request.GET.get('fecha_fin', '2025-12-31')

    # Convertir las fechas usando strptime (aquí corregimos la importación)
    fecha_inicio = datetime.strptime(fecha_inicio, '%Y-%m-%d').date()
    fecha_fin = datetime.strptime(fecha_fin, '%Y-%m-%d').date()

    # Filtrar facturas dentro del rango de fechas
    facturas = form1h.objects.filter(fecha_ingreso__range=(fecha_inicio, fecha_fin), estado='confirmado')

    # Consultar todos los detalles de factura
    detalles_factura = DetalleFactura.objects.filter(form1h__in=facturas).select_related('articulo')

    # Agrupar detalles de factura por artículo
    ingresos_por_articulo = detalles_factura.values('articulo__nombre').annotate(
        total_ingresos=Sum('precio_total'), total_cantidad=Sum('cantidad')
    ).order_by('articulo__nombre')

    # Crear PDF con orientación horizontal y tamaño oficio
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'inline; filename="libro_ingresos.pdf"'

    # Tamaño de página Oficio (8.5 x 14 pulgadas) en orientación horizontal
    p = canvas.Canvas(response, pagesize=(14*inch, 8.5*inch))  # 14x8.5 pulgadas

    width, height = 14*inch, 8.5*inch  # Dimensiones de la página

    # Título
    p.setFont("Helvetica-Bold", 16)
    p.drawString(1*inch, height - 1*inch, "Libro de Ingresos")

    p.setFont("Helvetica", 10)
    p.drawString(1*inch, height - 1.3*inch, f"Fecha inicio: {fecha_inicio} - Fecha fin: {fecha_fin}")

    # Tabla encabezados
    p.drawString(1*inch, height - 1.8*inch, "Artículo")
    p.drawString(4*inch, height - 1.8*inch, "Cantidad Total")
    p.drawString(7*inch, height - 1.8*inch, "Monto Total")

    # Dibujar los datos
    y = height - 2*inch
    for ingreso in ingresos_por_articulo:
        p.drawString(1*inch, y, ingreso['articulo__nombre'])
        p.drawString(4*inch, y, str(cantidad_formato(ingreso['total_cantidad'])))
        p.drawString(7*inch, y, f"{ingreso['total_ingresos']:.2f}")
        y -= 0.3*inch  # Ajustar la distancia entre filas
        if y < 1*inch:
            p.showPage()
            y = height - 1*inch

    p.showPage()
    p.save()

    return response








def historial_transferencias(request):
    # Obtén todos los registros del historial de transferencias
    transferencias = HistorialTransferencia.objects.all().order_by('-fecha_transferencia')
    
    return render(request, 'almacen/historial_transferencias.html', {'transferencias': transferencias})

def fuente_json(fila):
    return {'key': fila['fuente'], 'articulo_id': fila['articulo'].pk,
            'origen': fila['origen'], 'division': fila['division'] or '',
            'asignacion_id': fila['asignacion'].pk,
            'departamento_id': fila['departamento'].pk,
            'division_id': fila['asignacion'].division_articulo.division_id if fila['origen'] == 'División' else None,
            'cantidad_asignada': str(fila['cantidad_asignada']),
            'cantidad_reservada': str(fila['reservado']), 'cantidad_consumida': str(fila['consumido']),
            'cantidad_disponible': str(fila['disponible'])}


def obtener_stock_disponible_por_departamento(departamento):
    return totales_departamento(departamento)

@login_required
@grupo_requerido('Gestor', 'Departamento', 'Administrador', 'Almacen')
def articulos_asignados(request, departamento_id):
    try:
        departamento = Departamento.objects.get(
            id=departamento_id,
            usuariodepartamento__usuario=request.user
        )
        stock_disponible = obtener_stock_disponible_por_departamento(departamento)
        articulos = Articulo.objects.filter(id__in=stock_disponible.keys(), activo=True)
        tipos_solicitud = request.GET.getlist('tipos_solicitud') or request.GET.getlist('tipos_solicitud[]')
        # The shared endpoint also serves transfers without category parameters.
        # Request creation opts into the stricter empty-selection contract.
        if tipos_solicitud or request.GET.get('contexto') == 'solicitud':
            articulos = filtrar_por_tipos(articulos, tipos_solicitud)
        if request.GET.get('contexto') == 'solicitud' and request.GET.get('incluir_agotados') != '1':
            articulos = articulos.filter(pk__in=[pk for pk, cantidad in stock_disponible.items() if cantidad > 0])
        articulos = articulos.order_by('nombre')

        fuentes = fuentes_departamento(departamento)
        data = {'articulos': [
            {'id': articulo.pk, 'codigo': articulo.codigo, 'nombre': articulo.nombre,
             'categoria': articulo.categoria.nombre if articulo.categoria else 'S/C',
             'tipo_solicitud': tipo_categoria(articulo.categoria.nombre if articulo.categoria else ''),
             'cantidad_disponible': str(stock_disponible.get(articulo.pk, 0)),
             'cantidad_asignada': str(sum((fila['cantidad_asignada']-fila.get('consumo_historico_compartido',Decimal('0')) for fila in fuentes if fila['articulo'].pk == articulo.pk), Decimal('0'))),
             'renglon_presupuestario': articulo.renglon_presupuestario or 'S/R',
             'fuentes': [fuente_json(fila) for fila in fuentes if fila['articulo'].pk == articulo.pk]}
            for articulo in articulos
        ]}
        return JsonResponse(data)
    except Departamento.DoesNotExist:
        return JsonResponse({'error': 'Departamento no encontrado'}, status=404)
    
    
@login_required
@grupo_requerido('Administrador')
def editar_institucion(request):
    institucion = Institucion.objects.first()  # Solo debería haber una

    if request.method == 'POST':
        form = InstitucionForm(request.POST, request.FILES, instance=institucion)
        if form.is_valid():
            form.save()
            messages.success(request, "Datos institucionales actualizados correctamente.")
            return redirect('almacen:editar_institucion')  # Reemplaza con la URL real
    else:
        form = InstitucionForm(instance=institucion)

    return render(request, 'almacen/editar_institucion.html', {'form': form})


from django.db.models import F

@login_required
# @grupo_requerido('Administrador', 'Almacen') # Descomenta si usas este decorador
@transaction.atomic
def despachar_requerimiento(request, requerimiento_id):
    if not request.user.groups.filter(name__in=['Administrador', 'Almacen']).exists():
        messages.error(request, "No tienes permiso para despachar requerimientos.")
        return redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento_id)
    requerimiento = get_object_or_404(Requerimiento, id=requerimiento_id)
    destino = lambda: redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento.pk)
    if request.method != 'POST':
        messages.error(request, 'Método no permitido.')
        return destino()
    try:
        # Mismo orden que liberar/autoasignar: artículo antes de departamento.
        list(Articulo.objects.select_for_update().filter(
            pk__in=requerimiento.detalles.values_list('articulo_id',flat=True)).order_by('pk'))
        bloquear_departamento(requerimiento.departamento)
        requerimiento = Requerimiento.objects.select_for_update().get(pk=requerimiento.pk)
        if requerimiento.estado not in ('enviado', 'parcial'):
            raise ValidationError('Solo se pueden despachar requerimientos enviados o parciales.')
        detalles = list(requerimiento.detalles.order_by('pk'))
        if not detalles:
            raise ValidationError('El requerimiento no tiene detalles para despachar.')
        origen = requerimiento.solicitudes_origen.first()
        plan = []
        por_articulo = defaultdict(int)
        for detalle in detalles:
            try:
                cantidad = int(request.POST.get(f'cantidades[{detalle.pk}]', detalle.cantidad_despachada))
            except (TypeError, ValueError):
                raise ValidationError('Las cantidades de despacho deben ser enteros válidos.')
            if cantidad < detalle.cantidad_despachada or cantidad > detalle.cantidad:
                raise ValidationError(f'Cantidad inválida para {detalle.articulo.codigo} - {detalle.articulo.nombre}.')
            delta = cantidad - detalle.cantidad_despachada
            ds = DetalleSolicitudRequerimiento.objects.filter(detalle_requerimiento=detalle).first()
            if not ds and origen:
                candidatos = origen.detalles.filter(articulo=detalle.articulo)
                if candidatos.count() != 1 or requerimiento.detalles.filter(articulo=detalle.articulo).count() != 1:
                    raise ValidationError('El requerimiento histórico tiene fuentes ambiguas. Requiere revisión antes de despachar.')
                ds = candidatos.first()
                ds.detalle_requerimiento = detalle
                ds.save(update_fields=['detalle_requerimiento'])
            if delta and not (ds and ds.division_articulo_ubicacion_id):
                directas = [f for f in fuentes_departamento(requerimiento.departamento)
                            if f['origen'] == 'Directo' and f['articulo'].pk == detalle.articulo_id]
                if ds and ds.asignacion_directa_id:
                    directas = [f for f in directas if f['asignacion'].pk == ds.asignacion_directa_id]
                if not directas or any(f['requiere_revision'] for f in directas):
                    raise ValidationError('La asignación directa del despacho requiere revisión.')
            if ds and ds.division_articulo_ubicacion_id and delta:
                source = DivisionArticuloUbicacion.objects.get(pk=ds.division_articulo_ubicacion_id)
                if source.ubicacion_id != requerimiento.departamento_id or source.division_articulo.articulo_id != detalle.articulo_id:
                    raise ValidationError('La fuente de división no corresponde al requerimiento.')
                if source.cantidad_reservada < delta:
                    raise ValidationError('La reserva de división requiere revisión; no se modificaron saldos.')
            plan.append((detalle, cantidad, delta, ds))
            por_articulo[detalle.articulo_id] += delta
        # Validar todo antes de escribir. Bloquear artículos base, sin joins opcionales.
        list(Articulo.objects.select_for_update().filter(pk__in=por_articulo).order_by('pk'))
        for articulo_id, cantidad in por_articulo.items():
            if cantidad:
                _, unidades, _ = valoracion.saldo_verificado(Articulo.objects.get(pk=articulo_id))
                if cantidad > unidades:
                    raise ValidationError('No hay suficiente stock físico disponible para despachar el requerimiento.')
        for detalle, cantidad, delta, ds in plan:
            if not delta:
                continue
            if ds and ds.division_articulo_ubicacion_id:
                source = DivisionArticuloUbicacion.objects.get(pk=ds.division_articulo_ubicacion_id)
                source.cantidad_reservada -= Decimal(delta)
                source.cantidad_consumida += Decimal(delta)
                source.save(update_fields=['cantidad_reservada', 'cantidad_consumida', 'fecha_actualizacion'])
            detalle.cantidad_despachada = cantidad
            detalle.estado = 'despachado' if cantidad == detalle.cantidad else 'parcial'
            detalle.save()  # Mantiene las señales existentes de Kardex.
        requerimiento.estado = 'despachado' if all(cantidad == detalle.cantidad for detalle, cantidad, _, _ in plan) else 'parcial'
        if requerimiento.estado == 'despachado':
            requerimiento.fecha_despachado = timezone.now()
            requerimiento.despachado_por = request.user
        requerimiento.save()
    except ValidationError as e:
        transaction.set_rollback(True)
        messages.error(request, '; '.join(e.messages))
        return destino()
    messages.success(request, 'Requerimiento despachado exitosamente.')
    return destino()
    
from django.db.models import Q

@login_required
def crear_requerimiento(request):
    es_admin = request.user.is_superuser or request.user.groups.filter(name='Administrador').exists()
    es_almacen = request.user.groups.filter(name='Almacen').exists()
    es_departamento = request.user.groups.filter(name='Departamento').exists()
    es_gestor = request.user.groups.filter(name='Gestor').exists()

    if not (es_admin or es_almacen or es_departamento or es_gestor):
        messages.error(request, "No tiene permiso para consultar requerimientos.")
        return redirect('almacen:acceso_denegado')

    puede_crear_requerimiento = es_admin or es_departamento

    if request.method == "POST" and not puede_crear_requerimiento:
        messages.error(request, "No tiene permiso para crear requerimientos directos.")
        return redirect('almacen:seguimiento_requerimientos' if es_gestor else 'almacen:crear_requerimiento')

    form = RequerimientoForm(request.POST or None, usuario=request.user)

    if es_admin or es_almacen:
        requerimientos = Requerimiento.objects.filter(
            estado__in=['enviado', 'despachado', 'rechazado', 'parcial', 'pendiente']
        ).order_by('-fecha_creacion')
    else:
        departamentos_usuario = UsuarioDepartamento.objects.filter(usuario=request.user).values_list('departamento', flat=True)
        filtros = Q(departamento__in=departamentos_usuario)
        if es_departamento:
            filtros |= Q(creado_por=request.user, solicitudes_origen__isnull=True)

        requerimientos = Requerimiento.objects.filter(filtros).distinct().order_by('-fecha_creacion')

    resumen_requerimientos = {
        'total': requerimientos.count(),
        'pendientes': requerimientos.filter(estado='pendiente').count(),
        'enviados': requerimientos.filter(estado='enviado').count(),
        'despachados': requerimientos.filter(estado='despachado').count(),
        'rechazados': requerimientos.filter(estado='rechazado').count(),
    }

    if request.method == "POST":
        if form.is_valid():
            nuevo = form.save(commit=False)
            nuevo.creado_por = request.user
            if not nuevo.departamento_id:
                asignacion = UsuarioDepartamento.objects.filter(usuario=request.user).first()
                if asignacion:
                    nuevo.departamento = asignacion.departamento
            nuevo.save()
            messages.success(request, "Requerimiento creado exitosamente.")
            return redirect('almacen:detalle_requerimiento', requerimiento_id=nuevo.id)
        messages.error(request, "Por favor revisa el formulario.")

    return render(request, 'almacen/crear_requerimiento.html', {
        'form': form,
        'requerimientos': requerimientos,
        'mostrar_modal': request.method == "POST" and not form.is_valid(),
        'es_admin': es_admin,
        'es_almacen': es_almacen,
        'es_departamento': es_departamento,
        'es_gestor': es_gestor,
        'puede_crear_requerimiento': puede_crear_requerimiento,
        'resumen_requerimientos': resumen_requerimientos,
    })


@login_required
@grupo_requerido('Gestor')
def crear_solicitud_requerimiento(request):
    datos = request.POST if request.method == 'POST' else None
    respuesta_json = request.headers.get('Accept') == 'application/json'
    form = SolicitudRequerimientoForm(datos, usuario=request.user)
    departamentos_qs = form.fields['departamento'].queryset
    departamento = departamentos_qs.first() if request.method == 'GET' else None
    if request.method == 'POST':
        departamento_id = request.POST.get('departamento')
        if departamento_id:
            departamento = departamentos_qs.filter(id=departamento_id).first()

    stock_disponible = obtener_stock_disponible_por_departamento(departamento) if departamento else {}
    tipos_solicitud = request.POST.getlist('tipos_solicitud') if request.method == 'POST' else []

    formset = DetalleSolicitudRequerimientoFormSet(
        datos,
        queryset=DetalleSolicitudRequerimiento.objects.none(),
        prefix='detalles',
        departamento=departamento,
        stock_disponible=stock_disponible,
        tipos_solicitud=tipos_solicitud
    )

    errores_guardado = []
    # Validate both: a header error must not hide errors in the active details.
    valido = False
    if request.method == 'POST':
        formulario_valido = form.is_valid()
        detalles_validos = formset.is_valid()
        valido = formulario_valido and detalles_validos

    if valido:
        try:
            with transaction.atomic():
                bloquear_departamento(departamento)
                detalles = validar_y_reservar(departamento, formset)
                solicitud = form.save(commit=False)
                solicitud.usuario_solicitante = request.user
                solicitud.save()
                for detalle in detalles:
                    detalle.solicitud = solicitud
                    detalle.save()
        except ValidationError as e:
            form.add_error(None, ValidationError(e.messages))
        else:
            destino = reverse('almacen:listado_solicitudes_gestor')
            if respuesta_json:
                return JsonResponse({'ok': True, 'redirect_url': destino}, status=201)
            messages.success(request, "Solicitud creada correctamente.")
            return redirect(destino)
    if request.method == 'POST':
        for campo, errores in form.errors.items():
            etiqueta = form.fields[campo].label or campo if campo in form.fields else 'Solicitud'
            errores_guardado.extend(f"{etiqueta}: {error}" for error in errores)
        errores_guardado.extend(str(error) for error in formset.non_form_errors())
        for indice, detalle_form in enumerate(formset.forms, 1):
            if detalle_form.cleaned_data.get('DELETE'):
                continue
            for campo, errores in detalle_form.errors.items():
                etiqueta = detalle_form.fields[campo].label or campo if campo in detalle_form.fields else 'Detalle'
                errores_guardado.extend(f"Fila {indice}, {etiqueta}: {error}" for error in errores)
        if respuesta_json:
            return JsonResponse({'ok': False, 'errors': errores_guardado}, status=400)

    fuentes = fuentes_departamento(departamento)
    catalogo = {fila['articulo'].pk: fila['articulo'] for fila in fuentes}
    articulos_data = [
        {'id': articulo.pk, 'codigo': articulo.codigo, 'nombre': articulo.nombre,
         'categoria': articulo.categoria.nombre if articulo.categoria else 'S/C',
         'tipo_solicitud': tipo_categoria(articulo.categoria.nombre if articulo.categoria else '')}
        for articulo in catalogo.values()
        if articulo.activo and stock_disponible.get(articulo.pk, 0) > 0
        and tipo_categoria(articulo.categoria.nombre if articulo.categoria else '') in tipos_solicitud
    ]
    return render(request, 'almacen/crear_solicitud_requerimiento.html', {
        'articulos_data': articulos_data,
        'fuentes_data': [fuente_json(fila) for fila in fuentes],
        'errores_guardado': errores_guardado,
        'form': form,
        'formset': formset,
        'stock_disponible': {str(k): str(v) for k, v in stock_disponible.items()},
        'stock_dict': {str(k): str(v) for k, v in stock_disponible.items()},
        'sin_stock_disponible': not any(cantidad > 0 for cantidad in stock_disponible.values()),
        'selected_tipos': tipos_solicitud,
    })


def permisos_consulta_solicitudes(usuario):
    grupos = set(usuario.groups.values_list('name', flat=True))
    if usuario.is_superuser or grupos.intersection(('Administrador', 'Almacen')):
        return Departamento.objects.all(), True
    if grupos.intersection(('Gestor', 'Departamento')):
        return Departamento.objects.filter(usuariodepartamento__usuario=usuario), 'Departamento' in grupos
    return Departamento.objects.none(), False


@login_required
@grupo_requerido('Gestor', 'Departamento', 'Administrador', 'Almacen')
def listado_solicitudes_gestor(request):
    departamentos, _ = permisos_consulta_solicitudes(request.user)
    filtro = forms.Form(request.GET if 'departamento' in request.GET else None)
    filtro.fields['departamento'] = forms.ModelChoiceField(
        queryset=departamentos.order_by('nombre', 'pk'), required=False,
        empty_label='Todos los departamentos autorizados',
        widget=forms.Select(attrs={'class': 'form-select w-auto'}),
    )
    if filtro.is_bound:
        if filtro.is_valid():
            departamento = filtro.cleaned_data['departamento']
            if departamento is not None:
                departamentos = departamentos.filter(pk=departamento.pk)
        else:
            departamentos = departamentos.none()
    solicitudes = SolicitudRequerimiento.objects.filter(departamento__in=departamentos).select_related(
        'departamento', 'usuario_solicitante', 'requerimiento',
    ).order_by('-creado_en', '-pk')
    return render(request, 'almacen/listado_solicitudes_gestor.html', {
        'solicitudes': solicitudes, 'filtro': filtro,
        'puede_crear_solicitud': request.user.is_superuser or request.user.groups.filter(name='Gestor').exists(),
    })


@login_required
@grupo_requerido('Administrador', 'Almacen', 'Departamento')
def bandeja_solicitudes_requerimiento(request):
    departamentos, _ = permisos_consulta_solicitudes(request.user)
    solicitudes = SolicitudRequerimiento.objects.filter(departamento__in=departamentos).select_related(
        'departamento', 'usuario_solicitante', 'requerimiento',
    ).order_by('-creado_en', '-pk')
    return render(request, 'almacen/bandeja_solicitudes_requerimiento.html', {'solicitudes': solicitudes})


@login_required
def detalle_solicitud_requerimiento(request, solicitud_id):
    solicitud = get_object_or_404(
        SolicitudRequerimiento.objects.select_related('departamento', 'usuario_solicitante', 'requerimiento'),
        id=solicitud_id,
    )
    departamentos, puede_procesar = permisos_consulta_solicitudes(request.user)
    if not departamentos.filter(pk=solicitud.departamento_id).exists():
        messages.error(request, "No tiene permiso para consultar esta solicitud.")
        return redirect('almacen:acceso_denegado')

    return render(request, 'almacen/detalle_solicitud_requerimiento.html', {
        'solicitud': solicitud,
        'puede_procesar_solicitud': puede_procesar,
    })


@login_required
def solicitud_requerimiento_pdf(request, solicitud_id):
    solicitud = get_object_or_404(
        SolicitudRequerimiento.objects.select_related('departamento', 'usuario_solicitante'),
        id=solicitud_id
    )

    departamentos, _ = permisos_consulta_solicitudes(request.user)
    if not departamentos.filter(pk=solicitud.departamento_id).exists():
        messages.error(request, "No tiene permiso para imprimir esta solicitud.")
        return redirect('almacen:acceso_denegado')

    detalles = list(solicitud.detalles.select_related('articulo', 'articulo__unidad_medida').all())
    min_filas = 10
    filas_vacias = range(max(0, min_filas - len(detalles)))

    html_string = render_to_string(
        'almacen/solicitudes/solicitud_requerimiento_pdf.html',
        {
            'solicitud': solicitud,
            'detalles': detalles,
            'filas_vacias': filas_vacias,
            'cargo_solicitante': '',
            'institucion': Institucion.objects.first(),
        },
        request=request
    )

    pdf_file = HTML(string=html_string, base_url=request.build_absolute_uri('/')).write_pdf()
    response = HttpResponse(pdf_file, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="solicitud_{solicitud.id}.pdf"'
    return response


@login_required
@grupo_requerido('Administrador', 'Almacen', 'Departamento')
@require_POST
def convertir_solicitud_en_requerimiento(request, solicitud_id):
    solicitud = get_object_or_404(SolicitudRequerimiento.objects.select_related('requerimiento', 'departamento'), id=solicitud_id)
    es_admin = request.user.is_superuser or request.user.groups.filter(name='Administrador').exists()
    es_almacen = request.user.groups.filter(name='Almacen').exists()
    tiene_departamento_asignado = UsuarioDepartamento.objects.filter(usuario=request.user, departamento=solicitud.departamento).exists()
    if not (es_admin or es_almacen or tiene_departamento_asignado):
        messages.error(request, "No tiene permiso para convertir esta solicitud.")
        return redirect('almacen:acceso_denegado')
    if solicitud.requerimiento_id:
        messages.warning(request, "Esta solicitud ya fue convertida.")
        return redirect('almacen:detalle_requerimiento', requerimiento_id=solicitud.requerimiento_id)
    if solicitud.estado != 'pendiente':
        messages.warning(request, "La solicitud ya fue procesada.")
        return redirect('almacen:detalle_solicitud_requerimiento', solicitud_id=solicitud.id)
    try:
        with transaction.atomic():
            bloquear_departamento(solicitud.departamento)
            solicitud = SolicitudRequerimiento.objects.select_for_update().get(pk=solicitud.pk)
            if solicitud.estado != 'pendiente' or solicitud.requerimiento_id:
                raise ValidationError('La solicitud ya fue procesada.')
            detalles = list(solicitud.detalles.select_related('articulo', 'division_articulo_ubicacion').all())
            if not detalles:
                raise ValidationError("La solicitud no tiene detalles para convertir.")
            requerimiento = Requerimiento.objects.create(
                departamento=solicitud.departamento,
                motivo=solicitud.justificacion or solicitud.observaciones,
                creado_por=solicitud.usuario_solicitante,
                estado='pendiente'
            )
            fuentes = {fila['fuente']: fila for fila in fuentes_departamento(solicitud.departamento)}
            for detalle in detalles:
                key = f'V:{detalle.division_articulo_ubicacion_id}' if detalle.division_articulo_ubicacion_id else f'D:{detalle.asignacion_directa_id}'
                if detalle.asignacion_directa_id or detalle.division_articulo_ubicacion_id:
                    if key not in fuentes or fuentes[key]['requiere_revision'] or fuentes[key]['articulo'].pk != detalle.articulo_id:
                        raise ValidationError(f'La asignación de {detalle.articulo.codigo} - {detalle.articulo.nombre} requiere revisión.')
                elif not any(f['articulo'].pk == detalle.articulo_id and f['origen'] == 'Directo' and not f['requiere_revision'] for f in fuentes.values()):
                    raise ValidationError('La asignación directa histórica requiere revisión antes de convertir.')
                creado = DetalleRequerimiento.objects.create(
                    requerimiento=requerimiento, articulo=detalle.articulo,
                    cantidad=detalle.cantidad, observacion=detalle.observacion,
                )
                detalle.detalle_requerimiento = creado
                detalle.save(update_fields=['detalle_requerimiento'])
            solicitud.estado = 'convertida'
            solicitud.requerimiento = requerimiento
            solicitud.convertido_por = request.user
            solicitud.convertido_en = timezone.now()
            solicitud.save(update_fields=['estado', 'requerimiento', 'convertido_por', 'convertido_en', 'actualizado_en'])
    except ValidationError as e:
        messages.error(request, e.message_dict if hasattr(e, 'message_dict') else e.messages)
        return redirect('almacen:detalle_solicitud_requerimiento', solicitud_id=solicitud.id)
    messages.success(request, "Solicitud convertida en requerimiento correctamente.")
    return redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento.id)


@login_required
@grupo_requerido('Administrador', 'Almacen', 'Departamento')
@transaction.atomic
def rechazar_solicitud_requerimiento(request, solicitud_id):
    solicitud = get_object_or_404(SolicitudRequerimiento, id=solicitud_id)
    es_admin = request.user.is_superuser or request.user.groups.filter(name='Administrador').exists()
    es_almacen = request.user.groups.filter(name='Almacen').exists()
    tiene_departamento_asignado = UsuarioDepartamento.objects.filter(usuario=request.user, departamento=solicitud.departamento).exists()
    if not (es_admin or es_almacen or tiene_departamento_asignado):
        messages.error(request, "No tiene permiso para rechazar esta solicitud.")
        return redirect('almacen:acceso_denegado')
    if solicitud.estado != 'pendiente':
        messages.warning(request, "La solicitud ya fue procesada.")
        return redirect('almacen:bandeja_solicitudes_requerimiento')
    motivo = request.POST.get('motivo_rechazo', '').strip()
    if request.method == 'POST' and motivo:
        bloquear_departamento(solicitud.departamento)
        solicitud = SolicitudRequerimiento.objects.select_for_update().get(pk=solicitud.pk)
        if solicitud.estado != 'pendiente':
            return redirect('almacen:bandeja_solicitudes_requerimiento')
        try:
            liberar_reservas_division(solicitud)
        except ValidationError as e:
            transaction.set_rollback(True)
            messages.error(request, '; '.join(e.messages))
            return redirect('almacen:detalle_solicitud_requerimiento', solicitud_id=solicitud.pk)
        solicitud.estado = 'rechazada'
        solicitud.motivo_rechazo = motivo
        solicitud.rechazado_por = request.user
        solicitud.rechazado_en = timezone.now()
        solicitud.save()
        messages.success(request, "Solicitud rechazada correctamente.")
        return redirect('almacen:bandeja_solicitudes_requerimiento')
    return render(request, 'almacen/rechazar_solicitud_requerimiento.html', {'solicitud': solicitud})

@login_required
def enviar_requerimiento(request, requerimiento_id):
    if not request.user.groups.filter(name__in=['Administrador', 'Almacen', 'Departamento']).exists():
        messages.error(request, "No tiene permiso para realizar esta acción.")
        return redirect('almacen:acceso_denegado')

    requerimiento = get_object_or_404(Requerimiento, id=requerimiento_id)

    if requerimiento.estado != 'confirmado':  # Evita cambiar si ya fue confirmado
        requerimiento.estado = 'enviado'
        requerimiento.save()
        messages.success(request, "Requerimiento enviado correctamente.")
    else:
        messages.warning(request, "El requerimiento ya está confirmado y no puede ser enviado.")

    return redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento.id)

@login_required
@transaction.atomic
def detalle_requerimiento(request, requerimiento_id):
    requerimiento = get_object_or_404(Requerimiento, id=requerimiento_id)
    es_admin = request.user.is_superuser or request.user.groups.filter(name='Administrador').exists()
    es_almacen = request.user.groups.filter(name='Almacen').exists()
    es_departamento = request.user.groups.filter(name='Departamento').exists()
    es_gestor = request.user.groups.filter(name='Gestor').exists()
    tiene_departamento_asignado = UsuarioDepartamento.objects.filter(
        usuario=request.user,
        departamento=requerimiento.departamento
    ).exists()
    solicitud_relacionada = SolicitudRequerimiento.objects.filter(requerimiento=requerimiento).select_related('usuario_solicitante').first()
    if not (es_admin or es_almacen or tiene_departamento_asignado):
        messages.error(request, "No tiene permiso para realizar esta acción.")
        return redirect('almacen:acceso_denegado')

    puede_gestionar_requerimiento = (not es_gestor) and (es_admin or (es_departamento and tiene_departamento_asignado))
    puede_despachar_requerimiento = (es_admin or es_almacen) and requerimiento.estado in ('enviado', 'parcial')
    puede_anular_requerimiento = (es_admin or es_almacen) and requerimiento.estado in ('pendiente', 'enviado')

    bloquear_departamento(requerimiento.departamento)
    requerimiento = Requerimiento.objects.select_for_update().get(pk=requerimiento.pk)

    # Este formulario administrativo conserva origen directo. Las divisiones se
    # solicitan con selección explícita de fuente en Crear Solicitud.
    stock_disponible = defaultdict(Decimal)
    for fila in fuentes_departamento(requerimiento.departamento):
        if fila['origen'] == 'Directo':
            stock_disponible[fila['articulo'].pk] += fila['disponible']

    # 🔁 Convertir claves del stock a str para compatibilidad con Django template
    stock_disponible = {
        str(articulo_id): disponible
        for articulo_id, disponible in stock_disponible.items()
    }

    # Filtrar artículos que tienen stock disponible
    articulos = Articulo.objects.filter(id__in=stock_disponible.keys())

    # Lista de detalles ya agregados al requerimiento
    detalles_requerimiento = DetalleRequerimiento.objects.filter(requerimiento=requerimiento).select_related('detalle_solicitud_origen__division_articulo_ubicacion__division_articulo__division')

    asignaciones_ubicacion = []
    if es_admin or es_almacen or tiene_departamento_asignado:
        for asignacion in (
            AsignacionDetalleFactura.objects
            .filter(destino=requerimiento.departamento)
            .select_related('articulo', 'destino')
            .order_by('-fecha_asignacion')
        ):
            asignaciones_ubicacion.append({
                'articulo': asignacion.articulo,
                'ubicacion': asignacion.destino,
                'cantidad_asignada': asignacion.cantidad_asignada,
                'disponible': stock_disponible.get(str(asignacion.articulo_id), 0),
                'observacion': asignacion.descripcion,
                'fecha_asignacion': asignacion.fecha_asignacion,
            })

    # Pasar motivo de rechazo al contexto si el estado es 'rechazado'
    motivo_rechazo = None
    if requerimiento.estado == 'rechazado':
        motivo_rechazo = requerimiento.motivo_rechazo

    if request.method == 'POST':
        if not puede_gestionar_requerimiento:
            messages.error(request, "No tiene permiso para modificar requerimientos.")
            return redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento.id)
        if requerimiento.solicitudes_origen.exists():
            messages.error(request, 'Agregue artículos con su origen en una nueva solicitud; este requerimiento conserva el desglose original.')
            return redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento.pk)
        articulo_id = request.POST.get('articulo')
        cantidad = int(request.POST.get('cantidad', 0))
        observacion = request.POST.get('observaciones', '')

        if not articulo_id or cantidad <= 0:
            messages.error(request, "Debe seleccionar un artículo y una cantidad válida.")
        else:
            articulo = Articulo.objects.get(id=articulo_id)
            disponible = stock_disponible.get(str(articulo.id), 0)

            if cantidad > disponible:
                messages.error(request, f"No puedes requerir más de {cantidad_formato(disponible)} unidades de {articulo.nombre}.")
            else:
                DetalleRequerimiento.objects.create(
                    requerimiento=requerimiento,
                    articulo=articulo,
                    cantidad=cantidad,
                    observacion=observacion
                )
                messages.success(request, "Detalle agregado correctamente.")
                return redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento.id)

    return render(request, 'almacen/detalle_requerimiento.html', {
        'requerimiento': requerimiento,
        'articulos': articulos,
        'detalles_requerimiento': detalles_requerimiento,
        'detalles_cancelados': DetalleRequerimiento.all_objects.filter(
            requerimiento=requerimiento, cancelado_en__isnull=False).select_related(
                'articulo', 'cancelado_por', 'detalle_solicitud_origen__asignacion_directa',
                'detalle_solicitud_origen__division_articulo_ubicacion__division_articulo__division'),
        'stock_disponible': stock_disponible,
        'es_admin': es_admin,
        'es_almacen': es_almacen,
        'es_departamento': es_departamento,
        'es_gestor': es_gestor,
        'puede_gestionar_requerimiento': puede_gestionar_requerimiento,
        'puede_despachar_requerimiento': puede_despachar_requerimiento,
        'puede_anular_requerimiento': puede_anular_requerimiento,
        'puede_imprimir_requerimiento': (not es_gestor) and (es_admin or es_almacen or tiene_departamento_asignado),
        'solicitud_relacionada': solicitud_relacionada,
        'motivo_rechazo': motivo_rechazo,  # Agregar el motivo de rechazo al contexto
    })



@login_required
@require_GET
def detalle_requerimiento_api(request, detalle_id):
    if request.user.groups.filter(name='Gestor').exists() or not request.user.groups.filter(name__in=['Administrador', 'Departamento']).exists():
        return JsonResponse({'error': 'No tiene permiso para consultar esta acción administrativa.'}, status=403)
    try:
        detalle = DetalleRequerimiento.objects.get(id=detalle_id)
        data = {
            'id': detalle.id,
            'articulo_id': detalle.articulo.id,
            'cantidad': detalle.cantidad,
            'observacion': detalle.observacion,  # usa el nombre real del campo en tu modelo
        }
        return JsonResponse(data)
    except DetalleRequerimiento.DoesNotExist:
        raise Http404("Detalle no encontrado")
  
@login_required
@transaction.atomic
def editar_detalle_requerimiento(request):
    if not request.user.groups.filter(name__in=['Administrador', 'Almacen', 'Departamento']).exists():
        messages.error(request, "No tiene permiso para realizar esta acción.")
        return redirect('almacen:acceso_denegado')

    if request.method == 'POST':
        detalle_id = request.POST.get('detalle_id')
        articulo_id = request.POST.get('articulo')
        cantidad = request.POST.get('cantidad')
        observaciones = request.POST.get('observaciones')

        try:
            detalle = DetalleRequerimiento.objects.get(id=detalle_id)
            bloquear_departamento(detalle.requerimiento.departamento)
            detalle = DetalleRequerimiento.objects.select_for_update().get(pk=detalle.pk)
            if detalle.cantidad_despachada:
                messages.error(request, 'Una línea con entregas conserva su artículo y cantidades.')
                return redirect('almacen:detalle_requerimiento', requerimiento_id=detalle.requerimiento_id)
            if detalle.requerimiento.solicitudes_origen.exists():
                messages.error(request, 'Este detalle conserva una fuente reservada. Anule el requerimiento y cree una nueva solicitud para cambiar su desglose.')
                return redirect('almacen:detalle_requerimiento', requerimiento_id=detalle.requerimiento_id)
            articulo = Articulo.objects.get(id=articulo_id)
            try:
                nueva_cantidad = int(cantidad)
            except (TypeError, ValueError):
                nueva_cantidad = 0
            saldo = sum((f['disponible'] for f in fuentes_departamento(detalle.requerimiento.departamento)
                         if f['origen'] == 'Directo' and f['articulo'].pk == articulo.pk), Decimal('0'))
            if articulo.pk == detalle.articulo_id:
                saldo += max(0, detalle.cantidad - detalle.cantidad_despachada)
            if detalle.requerimiento.estado not in ['pendiente', 'enviado'] or nueva_cantidad <= 0 or nueva_cantidad > saldo or nueva_cantidad < detalle.cantidad_despachada:
                messages.error(request, 'La cantidad o el estado del requerimiento no permite modificar la reserva directa.')
                return redirect('almacen:detalle_requerimiento', requerimiento_id=detalle.requerimiento_id)
            detalle.articulo = articulo
            detalle.cantidad = int(cantidad)
            detalle.observacion = observaciones  # o 'observaciones' según modelo
            detalle.save()
            messages.success(request, "Detalle actualizado correctamente.")
        except (DetalleRequerimiento.DoesNotExist, Articulo.DoesNotExist):
            messages.error(request, "Error al actualizar el detalle.")
        
        return redirect('almacen:detalle_requerimiento', requerimiento_id=detalle.requerimiento.id)

    return redirect('almacen:detalle_requerimiento')  # o donde quieras    


from decimal import Decimal
from django.shortcuts import get_object_or_404
from django.http import HttpResponse
from django.template.loader import render_to_string
from weasyprint import HTML


def _procesar_movimientos_kardex(articulo, *, incluir_cierre=True):
    return valoracion.reconstruir(articulo, incluir_cierre=incluir_cierre)

def _datos_exportacion_kardex(request, articulo_id):
    articulo = get_object_or_404(Articulo.objects.select_related('categoria', 'unidad_medida'), pk=articulo_id)
    movimientos, totales = _procesar_movimientos_kardex(articulo)
    kardex_exportacion.preparar_lineas(movimientos)
    if request.method == 'GET':
        return articulo, movimientos, movimientos, totales

    solicitadas = set(request.POST.getlist('lineas'))
    if not solicitadas:
        raise ValidationError('Seleccione al menos una línea del Kardex.')
    seleccion = [mov for mov in movimientos if str(mov.pk) in solicitadas]
    if len(seleccion) != len(solicitadas):
        raise ValidationError('Una o más líneas no pertenecen al Kardex de este artículo.')
    return articulo, movimientos, seleccion, kardex_exportacion.totales_seleccion(seleccion)


@login_required
@grupo_requerido('Administrador', 'Almacen')
@require_http_methods(['GET', 'POST'])
def exportar_kardex_excel(request, articulo_id):
    from textwrap import wrap

    from django.http import HttpResponseBadRequest
    from openpyxl.styles import PatternFill
    from openpyxl.worksheet.page import PageMargins
    from openpyxl.worksheet.pagebreak import Break

    try:
        articulo, _, lineas, totales = _datos_exportacion_kardex(request, articulo_id)
    except ValidationError as exc:
        return HttpResponseBadRequest(exc.messages[0])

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
        hoja.merge_cells(start_row=fila, start_column=1, end_row=fila, end_column=15)
        celda = hoja.cell(fila, 1)
        celda.font = Font(name='Calibri', size=fuente, color='182536', bold=fila == 1)
        celda.alignment = Alignment(wrap_text=True, vertical='center')
        hoja.row_dimensions[fila].height = (fuente + 4) * len(wrap(texto, width=ancho_estimado)) + 4
    hoja.append(['Fecha', 'Tipo', 'Entrada', 'Costo U.', 'Costo entrada', 'Salida',
                 'Costo salida', 'Saldo', 'Costo saldo', 'Estado', 'Observación', 'Línea',
                 'Documento: No. de factura', 'Fecha de factura', 'Proveedor/Dependencia'])
    fila_columnas = hoja.max_row
    fuente_tabla = Font(name='Calibri', size=8)
    for mov in lineas:
        hoja.append([timezone.localdate(mov.fecha), mov.get_tipo_movimiento_display(),
                     mov.entrada_cantidad, mov.precio_unitario, mov.entrada_costo_total,
                     mov.salida_cantidad, mov.salida_costo_total, mov.saldo_calculado,
                     mov.saldo_costo_total, mov.estado_kardex, mov.observacion or '',
                     mov.linea_kardex, mov.numero_documento or None, mov.fecha_documento,
                     mov.proveedor_dependencia or None])
        for celda in hoja[hoja.max_row]:
            celda.font = fuente_tabla
            if isinstance(celda.value, str):
                celda.data_type = 's'
        for columna in (1, 14):
            hoja.cell(hoja.max_row, columna).number_format = 'dd/mm/yyyy'

    seleccion = request.method == 'POST'
    hoja.append(['Totales seleccionados' if seleccion else 'Totales', None,
                 totales['total_ingresos'], None, totales['total_costo_ingresos'], totales['total_salidas'],
                 totales['total_costo_salidas'], totales['saldo_final_unidades'], totales['saldo_final_costo'],
                 None, 'El saldo corresponde a la última línea seleccionada.' if seleccion else None])
    hoja.merge_cells(start_row=hoja.max_row, start_column=1, end_row=hoja.max_row, end_column=2)
    for celdas in hoja.iter_rows(min_row=fila_columnas + 1, min_col=3, max_col=9):
        for celda in celdas:
            if celda.column in (4, 5, 7, 9):
                celda.number_format = '"Q"#,##0.00'
    fuente_destacada = Font(name='Calibri', size=8, bold=True)
    for fila in (hoja[fila_columnas], hoja[hoja.max_row]):
        for celda in fila:
            celda.font = fuente_destacada
            celda.fill = PatternFill('solid', fgColor='E5EEF6')
            celda.alignment = Alignment(wrap_text=True, vertical='center')
    hoja.row_dimensions[fila_columnas].height = 29
    for columna, ancho in zip('ABCDEFGHIJKLMNO', (12, 9, 9, 12, 15, 9, 15, 9, 15, 11, 52, 8, 22, 13, 32)):
        hoja.column_dimensions[columna].width = ancho
    for columna in ('K', 'M', 'O'):
        for celda in hoja[columna][fila_columnas:-1]:
            celda.alignment = Alignment(wrap_text=True, vertical='center')
    hoja.freeze_panes = f'C{fila_columnas + 1}'
    hoja.auto_filter.ref = f'A{fila_columnas}:O{fila_columnas + len(lineas)}'
    hoja.print_title_rows = f'1:{fila_columnas}'
    margen_lateral = kardex_exportacion.MARGEN_LATERAL_PT / 72
    hoja.page_margins = PageMargins(
        left=margen_lateral, right=margen_lateral, top=kardex_exportacion.MARGEN_MEMBRETE_CM / 2.54,
        bottom=kardex_exportacion.MARGEN_INFERIOR_PT / 72, header=0, footer=0,
    )
    hoja.page_setup.paperSize = hoja.PAPERSIZE_LEGAL
    hoja.page_setup.orientation = hoja.ORIENTATION_LANDSCAPE
    hoja.page_setup.fitToWidth = 1
    hoja.page_setup.fitToHeight = 0
    hoja.sheet_properties.pageSetUpPr.fitToPage = True
    for corte in range(kardex_exportacion.LINEAS_POR_HOJA, len(lineas), kardex_exportacion.LINEAS_POR_HOJA):
        hoja.row_breaks.append(Break(id=corte + fila_columnas))
    respuesta = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    respuesta['Content-Disposition'] = f'attachment; filename="kardex_{articulo.pk}.xlsx"'
    libro.save(respuesta)
    return respuesta


@login_required
@grupo_requerido('Administrador', 'Almacen')
@require_http_methods(['GET', 'POST'])
def exportar_kardex_pdf(request, articulo_id):
    from django.http import HttpResponseBadRequest
    from django.utils.http import content_disposition_header

    try:
        articulo, movimientos, lineas, totales = _datos_exportacion_kardex(request, articulo_id)
    except ValidationError as exc:
        return HttpResponseBadRequest(exc.messages[0])
    hojas = kardex_exportacion.hojas_kardex(movimientos, lineas)
    context = {
        'articulo': articulo, 'hojas': hojas, 'totales': totales, 'seleccion': request.method == 'POST',
        'margen_membrete_cm': kardex_exportacion.MARGEN_MEMBRETE_CM,
        'margen_lateral_pt': kardex_exportacion.MARGEN_LATERAL_PT,
        'margen_inferior_pt': kardex_exportacion.MARGEN_INFERIOR_PT,
    }
    # Compactar las hojas con observaciones extensas. El motor puede continuar
    # en otra página si el texto excepcionalmente largo no cabe sin recortar.
    for fuente in ('7pt', '6.5pt', '6pt', '5.5pt'):
        html_string = render_to_string('almacen/pdf_kardex.html', {**context, 'fuente': fuente})
        documento = HTML(string=html_string).render()
        if len(documento.pages) == len(hojas):
            break
    response = HttpResponse(documento.write_pdf(), content_type='application/pdf')
    response['Content-Disposition'] = content_disposition_header(context['seleccion'], f'kardex_{articulo.codigo}.pdf')
    return response


@login_required
def exportar_requerimiento_pdf(request, requerimiento_id):
    requerimiento = get_object_or_404(Requerimiento, id=requerimiento_id)
    es_admin = request.user.is_superuser or request.user.groups.filter(name='Administrador').exists()
    es_almacen = request.user.groups.filter(name='Almacen').exists()
    tiene_departamento_asignado = UsuarioDepartamento.objects.filter(
        usuario=request.user,
        departamento=requerimiento.departamento
    ).exists()
    if request.user.groups.filter(name='Gestor').exists() or not (es_admin or es_almacen or tiene_departamento_asignado):
        messages.error(request, "No tiene permiso para imprimir requerimientos.")
        return redirect('almacen:seguimiento_requerimientos')
    detalles = requerimiento.detalles.select_related('articulo__unidad_medida', 'articulo__categoria')
    institucion = Institucion.objects.first()  # ✅ Agregamos esto

    detalles_pdf = []
    total_general = Decimal('0.00')
    for detalle in detalles:
        cantidad = detalle.cantidad_despachada if requerimiento.estado in ['despachado', 'parcial'] and detalle.cantidad_despachada else detalle.cantidad
        cantidad_decimal = Decimal(cantidad or 0)
        ultimo_ingreso = DetalleFactura.objects.filter(articulo=detalle.articulo).order_by('-form1h__fecha_factura', '-id').first()
        # Si no hay un Formulario 1H asociado al artículo, se muestra Q0.00 sin inventar precios.
        costo_unitario = Decimal(ultimo_ingreso.precio_unitario or 0) if ultimo_ingreso else Decimal('0.00')
        total = cantidad_decimal * costo_unitario
        total_general += total
        detalles_pdf.append({
            'codigo': detalle.articulo.codigo,
            'descripcion': detalle.articulo.nombre,
            'unidad': detalle.articulo.unidad_medida or '',
            'costo_unitario': costo_unitario,
            'cantidad': cantidad,
            'total': total,
        })

    elaborado_por = requerimiento.creado_por.get_full_name() or requerimiento.creado_por.username
    solicitud_origen = requerimiento.solicitudes_origen.order_by('pk').first()

    html_string = render_to_string('almacen/pdf_requerimiento.html', {
        'requerimiento': requerimiento,
        'detalles': detalles_pdf,
        'total_general': total_general,
        'departamento_solicitante': requerimiento.departamento.nombre,
        'fecha': requerimiento.fecha_creacion.strftime('%d/%m/%Y'),
        'elaborado_por': elaborado_por,
        'motivo': requerimiento.motivo or 'No especificado.',
        'correlativo': f'{solicitud_origen.pk:04d}' if solicitud_origen else 'Sin solicitud vinculada',
        'institucion': institucion,  # ✅ Pasamos la instancia al template
    })

    # ✅ base_url ayuda a resolver rutas de imágenes y estáticos
    pdf_file = HTML(string=html_string, base_url=request.build_absolute_uri('/')).write_pdf()

    response = HttpResponse(pdf_file, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="requerimiento_{requerimiento.id}.pdf"'
    return response

@login_required
@grupo_requerido('Administrador', 'Almacen')
def historial_kardex_articulo(request, articulo_id):
    articulo = get_object_or_404(Articulo, id=articulo_id)
    movimientos, totales = _procesar_movimientos_kardex(articulo)
    kardex_exportacion.preparar_lineas(movimientos)
    return render(request, 'almacen/historial_kardex.html', {
        'articulo': articulo,
        'movimientos': movimientos,
        'totales': totales,
    })


def articulos_en_stock(busqueda=''):
    ingresos = DetalleFactura.objects.filter(articulo_id=OuterRef('pk'), form1h__estado='confirmado')
    directas = AsignacionDetalleFactura.objects.filter(articulo_id=OuterRef('pk'))
    divisiones = DivisionArticulo.objects.filter(articulo_id=OuterRef('pk'))
    articulos = Articulo.objects.filter(Exists(ingresos) | Exists(directas) | Exists(divisiones))
    for termino in busqueda.split():
        articulos = articulos.filter(
            Q(codigo__icontains=termino) | Q(nombre__icontains=termino)
            | Q(renglon_presupuestario__icontains=termino) | Q(categoria__nombre__icontains=termino)
            | Exists(directas.filter(destino__nombre__icontains=termino))
            | Exists(divisiones.filter(division__nombre__icontains=termino))
        )
    return articulos.select_related('categoria').order_by('nombre', 'pk')


@lectura_consumos
def construir_stock_list_administrador(articulos=None):
    articulos = list(articulos_en_stock() if articulos is None else articulos)
    if not articulos:
        return []
    articulo_ids = {articulo.pk for articulo in articulos}
    asignaciones_departamento = AsignacionDetalleFactura.objects.filter(articulo_id__in=articulo_ids).values(
        'articulo__id', 'destino__nombre'
    ).annotate(total_asignado_dept=Sum('cantidad_asignada'))
    asignaciones_dept_dict = {}
    for asig in asignaciones_departamento:
        asignaciones_dept_dict.setdefault(asig['articulo__id'], []).append(
            f"{asig['destino__nombre']} ({asig['total_asignado_dept']})"
        )

    asignaciones_division = DivisionArticulo.objects.filter(articulo_id__in=articulo_ids).select_related('division')
    divisiones_dict = {}
    divisiones_historicas_dict = {}
    for div in asignaciones_division:
        articulo_id = div.articulo_id
        historico = f"{div.division.nombre} ({cantidad_formato(div.cantidad_asignada)})"
        divisiones_historicas_dict.setdefault(articulo_id, []).append(historico)
        # La asociación histórica se conserva, pero no representa compromiso actual.
        vigente = div.compromiso_vigente
        if vigente > 0:
            divisiones_dict.setdefault(articulo_id, []).append(
                f"{div.division.nombre} ({cantidad_formato(vigente)})")

    ubicaciones_division = DivisionArticuloUbicacion.objects.filter(
        activo=True, division_articulo__articulo_id__in=articulo_ids,
    ).values(
        'division_articulo__articulo__id'
    ).annotate(
        asignado_ubicaciones=Sum('cantidad_asignada'),
    )
    asignado_ubicaciones_dict = defaultdict(Decimal)
    for item in ubicaciones_division:
        articulo_id = item['division_articulo__articulo__id']
        asignado_ubicaciones_dict[articulo_id] = item['asignado_ubicaciones'] or Decimal('0')

    departamentos_vigentes_dict = {}
    fuentes_directas_por_articulo = defaultdict(list)
    departamentos_con_asignaciones = Departamento.objects.filter(
        asignaciondetallefactura__articulo_id__in=articulo_ids,
    ).distinct()
    for departamento in departamentos_con_asignaciones:
        por_articulo = defaultdict(Decimal)
        for fila in fuentes_departamento(departamento):
            articulo_id = fila['articulo'].pk
            if fila['origen'] == 'Directo' and articulo_id in articulo_ids:
                fuentes_directas_por_articulo[articulo_id].append(fila)
                por_articulo[articulo_id] += max(Decimal('0'), fila['cantidad_asignada'] - fila['consumido'])
        for articulo_id, vigente in por_articulo.items():
            if vigente > 0:
                departamentos_vigentes_dict.setdefault(articulo_id, []).append(
                    f"{departamento.nombre} ({cantidad_formato(vigente)})")

    stock_list = []
    for articulo in articulos:
        articulo_id = articulo.pk
        asignado_ubicaciones = asignado_ubicaciones_dict.get(articulo_id, Decimal('0'))
        globales = resumen_global_articulo(
            articulo, fuentes_directas=fuentes_directas_por_articulo.get(articulo_id, ()),
        )
        requiere_revision = globales['requiere_revision']
        disponible_general = globales['disponible_para_division']
        asignado_directo = globales['asignado_directo']
        asignado_divisiones = globales['asignado_divisiones']
        asignado_total = asignado_directo + asignado_divisiones
        reservado_total = globales['reservado']
        consumido_total = globales['consumido']
        departamentos = ", ".join(departamentos_vigentes_dict.get(articulo_id, [])) or "Sin compromiso vigente"
        divisiones = ", ".join(divisiones_dict.get(articulo_id, [])) or "Sin compromiso vigente"

        _, valor_stock = valoracion.reconstruir(articulo)
        stock_list.append({
            'articulo_id': articulo_id,
            'articulo_codigo': articulo.codigo,
            'renglon_presupuestario': articulo.renglon_presupuestario,
            'categoria': articulo.categoria.nombre if articulo.categoria_id else None,
            'articulo': articulo.nombre,
            'ingresado': globales['total_ingresado'],
            'valor_existencias': valor_stock['saldo_final_costo'],
            'existencia_fisica': globales['existencia_fisica'],
            'liberado_divisiones': globales['liberado_divisiones'],
            'comprometido_directo': globales['comprometido_directo'],
            'comprometido_divisiones': globales['comprometido_divisiones'],
            'comprometido_vigente': globales['comprometido'],
            'asignado': asignado_total,
            'asignado_directo': asignado_directo,
            'asignado_divisiones': asignado_divisiones,
            'asignado_ubicaciones_division': asignado_ubicaciones,
            'reservado_total': reservado_total,
            'consumido_total': consumido_total,
            'disponible': disponible_general,
            'requiere_revision': requiere_revision,
            'motivos_revision': globales['motivos_revision'],
            'departamentos': departamentos,
            'divisiones': divisiones,
            'departamentos_historicos': ', '.join(asignaciones_dept_dict.get(articulo_id, [])),
            'divisiones_historicas': ', '.join(divisiones_historicas_dict.get(articulo_id, [])),
        })
    return stock_list


def renderizar_stock(request, *, form=None):
    busqueda = request.GET.get('q', '').strip()
    pagina = Paginator(articulos_en_stock(busqueda), 25).get_page(request.GET.get('pagina'))
    return render(request, 'almacen/stock_formulario_1h.html', {
        'stock_list': construir_stock_list_administrador(pagina.object_list),
        'pagina_stock': pagina,
        'busqueda_stock': busqueda,
        'form': form,
        'departamentos': Departamento.objects.all(),
        'es_administrador': request.user.is_superuser or request.user.groups.filter(name='Administrador').exists(),
    })


@login_required
@grupo_requerido('Administrador', 'Almacen')
def ver_stock_formulario_1h(request):
    return renderizar_stock(request)


@login_required
@grupo_requerido('Administrador', 'Almacen')
def transferir_stock_a_division(request, articulo_id):
    from .form import TransferirSeccionDivisionForm
    from .models import TransferenciaSeccionDivision
    from .transferencia_seccion_division import transferir_seccion_a_division

    articulo = get_object_or_404(Articulo, pk=articulo_id)
    ruta_stock = reverse('almacen:ver_stock_formulario_1h')
    consulta = request.GET.urlencode()
    volver = f'{ruta_stock}?{consulta}' if consulta else ruta_stock
    form = TransferirSeccionDivisionForm(
        request.POST if request.method == 'POST' else None, initial={'operacion': uuid.uuid4()},
    )
    if form.is_valid():
        datos = form.cleaned_data
        try:
            _, creada = transferir_seccion_a_division(
                articulo=articulo, asignacion_id=datos['asignacion'], division_id=datos['division'],
                cantidad=datos['cantidad'], motivo=datos['motivo'], usuario=request.user,
                operacion=datos['operacion'],
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, 'Transferencia registrada.' if creada else 'Esta transferencia ya estaba registrada.')
            return redirect(volver)

    secciones = Departamento.objects.filter(asignaciondetallefactura__articulo_id=articulo.pk).distinct().order_by('nombre', 'pk')
    origenes = [
        (fila['asignacion'].pk,
         f"{seccion.nombre} ({seccion.id_departamento}) · Asignación #{fila['asignacion'].pk} · "
         f"{cantidad_formato(fila['disponible'])} transferibles")
        for seccion in secciones for fila in fuentes_departamento(seccion)
        if fila['origen'] == 'Directo' and fila['articulo'].pk == articulo.pk and fila['disponible'] > 0
    ]
    divisiones = list(DivisionAlmacen.objects.filter(activa=True).order_by('nombre', 'pk').values_list('pk', 'nombre'))
    form.fields['asignacion'].widget.choices = [('', 'Seleccione una asignación')] + origenes
    form.fields['division'].widget.choices = [('', 'Seleccione una división')] + divisiones
    historial = TransferenciaSeccionDivision.objects.filter(articulo=articulo).select_related(
        'seccion_origen', 'division_destino', 'usuario',
    ).order_by('-fecha', '-pk')[:10]
    return render(request, 'almacen/transferir_stock_a_division.html', {
        'articulo': articulo, 'form': form, 'volver': volver, 'origenes': origenes,
        'divisiones': divisiones, 'historial': historial,
    })


@login_required
@grupo_requerido('Administrador', 'Almacen')
@user_passes_test(lambda u: u.is_superuser or u.groups.filter(name='Administrador').exists())
def asignar_departamento_usuario(request):
    if request.method == 'POST':
        form = UsuarioDepartamentoForm(request.POST)
        if form.is_valid():
            try:
                form.save()
                messages.success(request, 'Departamento asignado correctamente al usuario.')
                return redirect('almacen:asignar_departamento')
            except:
                messages.error(request, 'Este usuario ya está asignado a ese departamento.')
    else:
        form = UsuarioDepartamentoForm()

    # Agrupar departamentos por usuario
    asignaciones = UsuarioDepartamento.objects.select_related('usuario', 'departamento')
    usuarios_con_departamentos = defaultdict(list)
    for asignacion in asignaciones:
        usuarios_con_departamentos[asignacion.usuario].append(asignacion.departamento)

    context = {
        'form': form,
        'usuarios_con_departamentos': usuarios_con_departamentos.items(),
    }
    return render(request, 'almacen/asignar_departamento.html', context)

@login_required
@grupo_requerido('Administrador')
def eliminar_asignacion(request, usuario_id, departamento_id):
    if request.method == 'POST':
        asignacion = get_object_or_404(UsuarioDepartamento, usuario_id=usuario_id, departamento_id=departamento_id)
        asignacion.delete()
        messages.success(request, 'Asignación eliminada correctamente.')
    else:
        messages.error(request, 'Método no permitido.')
    return redirect('almacen:asignar_departamento')


@login_required
def lista_departamentos(request):
    es_departamento = request.user.groups.filter(name='Departamento').exists()
    es_gestor = request.user.groups.filter(name='Gestor').exists()

    if es_departamento or es_gestor:
        # Obtener todos los objetos UsuarioDepartamento vinculados al usuario
        usuario_departamentos = UsuarioDepartamento.objects.filter(usuario=request.user)
        # Mostrar todos los departamentos asociados a esas instancias
        departamentos = Departamento.objects.filter(usuariodepartamento__in=usuario_departamentos)
    else:
        departamentos = Departamento.objects.all()

    return render(request, 'almacen/lista_departamentos.html', {
        'departamentos': departamentos,
        'es_departamento': es_departamento
    })

def acceso_denegado(request, exception=None):
    return render(request, 'almacen/403.html', status=403)

from django.db.models import Q


@lectura_consumos
def construir_resumen_gestor_departamento(departamento):
    detalle_asignaciones = fuentes_departamento(departamento)

    resumen_por_articulo = {}
    for fila in detalle_asignaciones:
        articulo = fila['articulo']
        item = resumen_por_articulo.setdefault(articulo.id, {
            'articulo_id': articulo.id,
            'articulo_codigo': articulo.codigo,
            'renglon_presupuestario': articulo.renglon_presupuestario,
            'nombre_articulo': articulo.nombre,
            'categoria': articulo.categoria.nombre if articulo.categoria else None,
            'asignado_directo': Decimal('0'),
            'asignado_division': Decimal('0'),
            'reservado': Decimal('0'),
            'despachado': Decimal('0'),
            'consumo_historico_compartido': Decimal('0'),
            'disponible': Decimal('0'),
            'requiere_revision': False,
        })
        if fila['origen'] == 'Directo':
            item['asignado_directo'] += fila['cantidad_asignada']
        else:
            item['asignado_division'] += fila['cantidad_asignada']
        item['reservado'] += fila['reservado']
        compartido = fila.get('consumo_historico_compartido',Decimal('0'))
        item['consumo_historico_compartido'] += compartido
        item['despachado'] += fila['consumido']-compartido
        item['disponible'] += fila['disponible']
        item['requiere_revision'] = item['requiere_revision'] or fila['requiere_revision']

    resumen_stock = []
    for item in resumen_por_articulo.values():
        item['asignado_historico'] = item['asignado_directo'] + item['asignado_division']
        item['asignado'] = item['asignado_historico'] - item['consumo_historico_compartido']
        resumen_stock.append(item)

    resumen_stock.sort(key=lambda item: item['nombre_articulo'])
    detalle_asignaciones.sort(key=lambda item: (item['articulo'].nombre, item['origen'], item['division'] or ''))
    return resumen_stock, detalle_asignaciones

@login_required
def detalle_departamento(request, pk):
    departamento = get_object_or_404(Departamento, pk=pk)

    es_departamento = request.user.groups.filter(name='Departamento').exists()
    es_gestor = request.user.groups.filter(name='Gestor').exists()
    es_admin = request.user.groups.filter(name='Administrador').exists()

    tiene_acceso = es_admin or UsuarioDepartamento.objects.filter(usuario=request.user, departamento=departamento).exists()

    asignaciones_agrupadas = []
    asignaciones_detalle = []
    resumen_stock = []
    departamentos = []
    historial_transferencias = []

    if tiene_acceso:
        departamentos = Departamento.objects.exclude(id=departamento.id)

        resumen_stock, asignaciones_detalle = construir_resumen_gestor_departamento(departamento)
        asignaciones_agrupadas = resumen_stock

        # Historial de transferencias donde el departamento es origen o destino
        historial_transferencias = (
            HistorialTransferencia.objects
            .filter(Q(departamento_origen=departamento) | Q(departamento_destino=departamento))
            .order_by('-fecha_transferencia')
        )

    departamentos_consultables, _ = permisos_consulta_solicitudes(request.user)
    return render(request, 'almacen/detalle_departamento.html', {
        'departamento': departamento,
        'asignaciones_agrupadas': asignaciones_agrupadas,
        'asignaciones_detalle': asignaciones_detalle,
        'resumen_stock': resumen_stock,
        'tiene_acceso': tiene_acceso,
        'es_departamento': es_departamento,
        'es_gestor': es_gestor,
        'es_administrador': es_admin,
        'departamentos': departamentos,
        'historial_transferencias': historial_transferencias,
        'puede_ver_historial_solicitudes': departamentos_consultables.filter(pk=departamento.pk).exists(),
    })



def calcular_disponibilidad_para_division(articulo):
    return resumen_global_articulo(articulo)


@login_required
@grupo_requerido('Administrador', 'Almacen')
def asignar_articulo_division(request, articulo_id):
    articulo = get_object_or_404(Articulo.objects.select_related('categoria'), pk=articulo_id)
    disponibilidad = calcular_disponibilidad_para_division(articulo)
    divisiones = DivisionAlmacen.objects.filter(activa=True).order_by('nombre')

    if request.method == 'POST':
        division_id = request.POST.get('division')
        cantidad_raw = request.POST.get('cantidad')
        division = divisiones.filter(pk=division_id).first()

        try:
            cantidad = Decimal(cantidad_raw or '0')
        except Exception:
            cantidad = Decimal('0')

        if not division:
            messages.error(request, 'Debe seleccionar una división activa.')
        elif cantidad <= 0:
            messages.error(request, 'La cantidad a asignar debe ser mayor a cero.')
        elif disponibilidad['disponible_para_division'] <= 0:
            messages.error(request, 'No hay disponibilidad para asignar este artículo a divisiones.')
        elif cantidad > disponibilidad['disponible_para_division']:
            messages.error(request, 'No puede asignar más de la cantidad disponible para divisiones.')
        else:
            try:
                with transaction.atomic():
                    Articulo.objects.select_for_update().get(pk=articulo.pk)
                    division_articulo = DivisionArticulo.objects.select_for_update().filter(
                        division=division,
                        articulo=articulo,
                        activo=True
                    ).first()
                    if division_articulo:
                        division_articulo.cantidad_asignada += cantidad
                        division_articulo.asignado_por = request.user
                    else:
                        division_articulo = DivisionArticulo(
                            division=division,
                            articulo=articulo,
                            cantidad_asignada=cantidad,
                            asignado_por=request.user,
                            activo=True,
                        )
                    division_articulo.save()
                messages.success(request, 'Artículo asignado a la división correctamente.')
                return redirect('almacen:ver_stock_formulario_1h')
            except ValidationError as e:
                messages.error(request, e.message_dict if hasattr(e, 'message_dict') else e.messages)

        disponibilidad = calcular_disponibilidad_para_division(articulo)

    return render(request, 'almacen/asignar_articulo_division.html', {
        'articulo': articulo,
        'divisiones': divisiones,
        'disponibilidad': disponibilidad,
    })

@login_required
@grupo_requerido('Administrador', 'Almacen')
@transaction.atomic
def transferir_articulos(request):
    departamentos = Departamento.objects.all()

    if request.method == 'POST':
        departamento_origen_id = request.POST.get('departamento_origen')
        articulo_id = request.POST.get('articulo')
        cantidad_str = request.POST.get('cantidad_transferir')
        departamento_destino_id = request.POST.get('departamento_destino')
        observacion = request.POST.get('observacion', '').strip()  # <-- aquí

        if not (departamento_origen_id and articulo_id and cantidad_str and departamento_destino_id):
            messages.error(request, 'Faltan datos para realizar la transferencia.')
            return redirect('almacen:lista_departamentos')

        try:
            cantidad = int(cantidad_str)
        except ValueError:
            messages.error(request, 'Cantidad inválida.')
            return redirect('almacen:detalle_departamento', pk=departamento_origen_id)

        departamento_origen = get_object_or_404(Departamento, id=departamento_origen_id)
        articulo = get_object_or_404(Articulo, id=articulo_id)
        departamento_destino = get_object_or_404(Departamento, id=departamento_destino_id)

        if cantidad <= 0 or departamento_origen.pk == departamento_destino.pk:
            messages.error(request, 'La cantidad debe ser positiva y el destino distinto del origen.')
            return redirect('almacen:detalle_departamento', pk=departamento_origen.pk)
        for departamento in sorted([departamento_origen, departamento_destino], key=lambda d: d.pk):
            bloquear_departamento(departamento)
        fuentes = [f for f in fuentes_departamento(departamento_origen)
                   if f['origen'] == 'Directo' and f['articulo'].pk == articulo.pk]
        if cantidad > sum((f['disponible'] for f in fuentes), Decimal('0')):
            messages.error(request, 'La transferencia supera el disponible directo: no puede transferir reservas o consumos.')
            return redirect('almacen:detalle_departamento', pk=departamento_origen.pk)
        restante = cantidad
        for fuente in fuentes:
            mover = min(restante, int(fuente['disponible']))
            if mover:
                asignacion_origen = fuente['asignacion']
                asignacion_origen.cantidad_asignada -= mover
                asignacion_origen.save()
                restante -= mover

        # Incrementar cantidad en destino, o crear asignación si no existe
        asignacion_destino = AsignacionDetalleFactura.objects.filter(articulo=articulo, destino=departamento_destino).order_by('pk').first()
        if not asignacion_destino:
            asignacion_destino = AsignacionDetalleFactura.objects.create(articulo=articulo, destino=departamento_destino, cantidad_asignada=0)
        asignacion_destino.cantidad_asignada += cantidad
        asignacion_destino.save()

        # Guardar historial de transferencia con observación
        HistorialTransferencia.objects.create(
            articulo=articulo,
            cantidad=cantidad,
            departamento_origen=departamento_origen,
            departamento_destino=departamento_destino,
            usuario=request.user,
            observacion=observacion
        )

        messages.success(request, f'Se transfirieron {cantidad_formato(cantidad)} unidades de {articulo.nombre} de {departamento_origen.nombre} a {departamento_destino.nombre}.')

        return redirect('almacen:detalle_departamento', pk=departamento_origen_id)

    return redirect('almacen:lista_departamentos')


@login_required
@grupo_requerido('Administrador', 'Almacen')
def crear_asignacion_detalle(request):
    if request.method == 'POST':
        form = AsignacionDetalleFacturaForm(request.POST)
        if form.is_valid():
            try:
                form.save()
                messages.success(request, "Asignación creada correctamente.")
                return redirect('almacen:crear_asignacion_detalle')
            except ValidationError as exc:
                form.add_error(None, exc)
    else:
        form = AsignacionDetalleFacturaForm()

    articulo_seleccionado = form.cleaned_data.get('articulo') if form.is_bound else None

    ultima_asignacion = AsignacionDetalleFactura.objects.order_by('-fecha_asignacion').first()

    return render(request, 'almacen/crear_asignacion_detalle.html', {
        'form': form,
        'articulo_seleccionado': datos_articulo_asignacion(articulo_seleccionado) if articulo_seleccionado else None,
        'ultima_asignacion': ultima_asignacion,
    })

   
@login_required
@grupo_requerido('Administrador', 'Almacen')
def crear_asignacion_detalle_articulo(request):
    if request.method == 'POST':
        form = AsignacionDetalleFacturaForm(request.POST)
        if form.is_valid():
            try:
                form.save()
                messages.success(request, "Asignación creada correctamente.")
                ruta = reverse('almacen:ver_stock_formulario_1h')
                consulta = request.GET.urlencode()
                return redirect(f'{ruta}?{consulta}' if consulta else ruta)
            except Exception as e:
                messages.error(request, f"Error al asignar: {e}")
    else:
        form = AsignacionDetalleFacturaForm()

    return renderizar_stock(request, form=form)


def datos_articulo_asignacion(articulo):
    # Mantener código comercial e identificador interno separados. Los Decimal
    # se serializan con DjangoJSONEncoder, nunca como código JavaScript.
    return {
        'id': articulo.pk, 'codigo': articulo.codigo, 'nombre': articulo.nombre,
        'categoria': articulo.categoria.nombre if articulo.categoria else 'S/C',
        'renglon_presupuestario': articulo.renglon_presupuestario,
        'existencias': resumen_global_articulo(articulo),
    }


@lectura_consumos
def buscar_articulos(request):
    incluir_existencias = request.GET.get('asignacion_directa') == '1'
    # El catálogo compartido conserva su contrato; los saldos solo se consultan
    # con los mismos permisos que la pantalla de asignación directa.
    if incluir_existencias and not (request.user.is_authenticated and (
            request.user.is_superuser or request.user.groups.filter(name__in=['Administrador', 'Almacen']).exists())):
        return JsonResponse({'error': 'No tiene permiso para consultar la asignación directa.'}, status=403)
    term = request.GET.get('q', '')
    articulos = Articulo.objects.select_related('categoria').filter(Q(codigo__icontains=term) | Q(nombre__icontains=term))[:10]
    results = [
        {
            'id': art.id,
            'codigo': art.codigo,
            'nombre': art.nombre,
            'text': f"{art.codigo} - {art.nombre} — Categoría: {art.categoria.nombre if art.categoria else 'S/C'} — Renglón: {art.renglon_presupuestario or 'S/R'}",
            'categoria': art.categoria.nombre if art.categoria else 'S/C',
            'renglon_presupuestario': art.renglon_presupuestario,
        }
        for art in articulos
    ]
    if incluir_existencias:
        for item, articulo in zip(results, articulos):
            item.update(datos_articulo_asignacion(articulo))
    response = JsonResponse(results, safe=False)
    if incluir_existencias:
        from django.utils.cache import add_never_cache_headers
        add_never_cache_headers(response)
    return response
    
@login_required
@grupo_requerido('Administrador', 'Almacen')   
def serie_form_list(request, pk=None):
    if pk:
        instance = get_object_or_404(Serie, pk=pk)
    else:
        instance = None

    if request.method == 'POST':
        form = SerieForm(request.POST, instance=instance)
        if form.is_valid():
            form.save()
            return redirect('almacen:lista_series')
    else:
        form = SerieForm(instance=instance)

    series = Serie.objects.all()
    return render(request, 'almacen/serie_list.html', {
        'form': form,
        'series': series,
    })

@login_required
@grupo_requerido('Administrador', 'Almacen')
@require_POST
def confirmar_form1h(request, form1h_id):
    from .confirmacion_1h import confirmar_ingreso_form1h
    campos = [request.POST.getlist(k) for k in ('detalle_id', 'division_id', 'cantidad_asignada')]
    try:
        if len({len(c) for c in campos}) != 1:
            raise ValidationError('La distribución contiene filas inválidas o incompletas.')
        confirmado = confirmar_ingreso_form1h(form1h_id, zip(*campos), request.user)
    except form1h.DoesNotExist:
        raise Http404('Formulario 1H inexistente.')
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    else:
        if confirmado:
            messages.success(request, 'Formulario 1H confirmado y artículos asignados a divisiones correctamente.')
        else:
            messages.info(request, 'Este Formulario 1H ya fue confirmado.')
    return redirect('almacen:agregar_detalle_factura', form1h_id=form1h_id)

@login_required
@grupo_requerido('Administrador', 'Almacen')
@transaction.atomic
def anular_requerimiento(request, requerimiento_id):
    if not request.user.groups.filter(name__in=['Administrador', 'Almacen']).exists():
        messages.error(request, "No tienes permiso para anular requerimientos.")
        return redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento_id)

    requerimiento = get_object_or_404(Requerimiento, id=requerimiento_id)

    bloquear_departamento(requerimiento.departamento)
    requerimiento = Requerimiento.objects.select_for_update().get(pk=requerimiento.pk)

    if requerimiento.estado not in ['pendiente', 'enviado']:
        messages.warning(request, "Solo se pueden anular requerimientos en estado 'pendiente' o 'enviado'.")
        return redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento.id)


    if request.method == 'POST':
        motivo_anulacion = request.POST.get('motivo_anulacion')

        # Cambiar el estado del requerimiento a "rechazado" y registrar el motivo de anulacion
        requerimiento.estado = 'rechazado'
        requerimiento.motivo_rechazo = motivo_anulacion  # Usar el nuevo campo 'motivo_rechazo'
        requerimiento.fecha_rechazado = timezone.now()
        requerimiento.rechazado_por = request.user
        requerimiento.save()
        solicitud_origen = requerimiento.solicitudes_origen.first()
        if solicitud_origen:
            try:
                liberar_reservas_division(solicitud_origen)
            except ValidationError as e:
                transaction.set_rollback(True)
                messages.error(request, '; '.join(e.messages))
                return redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento.pk)

        messages.success(request, "Requerimiento anulado exitosamente.")
        return redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento.id)

    messages.error(request, "Método no permitido.")
    return redirect('almacen:detalle_requerimiento', requerimiento_id=requerimiento.id)



@login_required
@grupo_requerido('Administrador', 'Almacen')
@require_POST
@transaction.atomic
def anular_form1h(request, form1h_id):
    formulario = get_object_or_404(form1h.objects.select_for_update(), id=form1h_id)
    if formulario.estado == 'confirmado':
        messages.error(request, 'Un formulario confirmado requiere una reversión documentada.')
        return redirect('almacen:agregar_detalle_factura', form1h_id=form1h_id)

    if formulario.estado != 'anulado':
        formulario.estado = 'anulado'
        formulario.save()
        messages.success(request, f'El formulario Serie {formulario.serie.serie} {formulario.numero_serie} ha sido anulado exitosamente.')
    else:
        messages.info(request, f'El formulario Serie {formulario.serie.serie} {formulario.numero_serie} ya está anulado.')

    # Redirige a la misma vista de agregar detalles, como con "confirmar"
    return redirect('almacen:agregar_detalle_factura', form1h_id=form1h_id)


def buscar_proveedor_nit(request, nit):
    try:
        proveedor = Proveedor.objects.get(nit=nit)
        data = {
            'nombre': proveedor.nombre,
            'telefono': proveedor.telefono,
            'direccion': proveedor.direccion,
            'proveedor_id': proveedor.id,
        }
        return JsonResponse(data)
    except Proveedor.DoesNotExist:
        return JsonResponse({'error': 'Proveedor no encontrado'}, status=404)
    
def buscar_proveedor_id(request, proveedor_id):
    try:
        proveedor = Proveedor.objects.get(id=proveedor_id)
        data = {
            'nombre': proveedor.nombre,
            'telefono': proveedor.telefono,
            'direccion': proveedor.direccion,
            'nit': proveedor.nit,
        }
        return JsonResponse(data)
    except Proveedor.DoesNotExist:
        return JsonResponse({'error': 'Proveedor no encontrado'}, status=404)

@login_required
@grupo_requerido('Administrador', 'Almacen')
def crear_form1h(request):
    form1h_list = form1h.objects.all()
    form = Form1hForm(request.POST or None)

    if request.method == "POST":
        if form.is_valid():
            try:
                nuevo_formulario = form.save()
                messages.success(request, 'Formulario 1H creado correctamente. Agregue los artículos del detalle.')
                return redirect('almacen:agregar_detalle_factura', form1h_id=nuevo_formulario.id)
            except ValidationError as e:
                messages.error(request, e.message)

    return render(request, 'almacen/crear_form1h.html', {
        'form': form,
        'form1h_list': form1h_list
    })

@login_required
@grupo_requerido('Administrador', 'Almacen')
@transaction.atomic
def agregar_detalle_factura(request, form1h_id):
    form1h_instance = get_object_or_404(form1h.objects.select_for_update(), id=form1h_id)
    detalles_factura = DetalleFactura.objects.filter(form1h=form1h_instance)

    total_factura = form1h_instance.calcular_total_factura()
    articulos = Articulo.objects.all()
    categorias = Categoria.objects.all()
    ubicaciones = Ubicacion.objects.all()
    unidades = UnidadDeMedida.objects.all()

    if request.method == "POST":
        if form1h_instance.estado != 'borrador':
            messages.error(request, 'Solo se pueden editar documentos en borrador.')
            return redirect('almacen:agregar_detalle_factura', form1h_id=form1h_id)
        # Obtener listas de folio y nomenclatura
        folios = request.POST.getlist('folio_inventario[]')
        nomenclaturas = request.POST.getlist('nomenclatura[]')

        form = DetalleFacturaForm(request.POST, form1h_instance=form1h_instance)

        if form.is_valid():
            detalle = form.save(commit=False)
            detalle.form1h = form1h_instance
            detalle.id_linea = (detalles_factura.aggregate(Max('id_linea'))['id_linea__max'] or 0) + 1
            try:
                detalle.renglon = int(detalle.articulo.renglon_presupuestario or 0)
            except (TypeError, ValueError):
                detalle.renglon = 0
            try:
                detalle.save()

                # Guardar InventarioDetalle solo si folios o nomenclaturas existen
                for folio, nomen in zip(folios, nomenclaturas):
                    if folio.strip() or nomen.strip():
                        InventarioDetalle.objects.create(
                            detalle_factura=detalle,
                            folio_inventario=folio.strip(),
                            nomenclatura=nomen.strip()
                        )

                messages.success(request, 'Detalle agregado correctamente.')
                return redirect('almacen:agregar_detalle_factura', form1h_id=form1h_id)
            except (ValidationError, IntegrityError) as error:
                messages.error(request, f'Error al guardar el detalle: {error}')
        else:
            print("Errores del formulario:", form.errors)
            messages.error(request, "Error al guardar el detalle. Verifica los campos.")
    else:
        form = DetalleFacturaForm(form1h_instance=form1h_instance)

    return render(request, 'almacen/agregar_detalle_factura.html', {
        'form1h_instance': form1h_instance,
        'form': form,
        'detalles_factura': detalles_factura,
        'total_factura': total_factura,
        'articulos': articulos,
        'categorias': categorias,
        'ubicaciones': ubicaciones,
        'unidades': unidades,
        'divisiones_activas': DivisionAlmacen.objects.filter(activa=True).order_by('nombre'),
    })




@login_required
@require_POST
@grupo_requerido('Administrador', 'Almacen', 'Departamento')
@transaction.atomic
def eliminar_detalle_requerimiento(request, pk):
    if request.user.groups.filter(name='Gestor').exists():
        return JsonResponse({'error': 'No tiene permiso para eliminar detalles.'}, status=403)
    from .cancelacion_detalle import cancelar_detalle_pendiente
    from django.core.exceptions import PermissionDenied
    try:
        cancelar_detalle_pendiente(pk, request.user, request.POST.get('motivo', ''),
                                  request.POST.get('requerimiento_id'))
        return JsonResponse({'success': True})
    except DetalleRequerimiento.DoesNotExist:
        return JsonResponse({'error': 'Detalle no encontrado. Es posible que ya haya sido eliminado.'}, status=404)
    except PermissionDenied as exc:
        return JsonResponse({'error': str(exc)}, status=403)
    except ValidationError as exc:
        logger.warning('Cancelación rechazada para detalle %s: %s', pk, exc.messages)
        return JsonResponse({'error': '; '.join(exc.messages)}, status=400)
    except Exception:
        logger.exception('Error al eliminar detalle de requerimiento %s', pk)
        return JsonResponse({'error': 'No se pudo eliminar el detalle. No se guardaron cambios; intente nuevamente o contacte al administrador.'}, status=500)

# Views for Departamento
@login_required
@grupo_requerido('Administrador', 'Almacen')
def crear_departamento(request):
    departamentos = Departamento.objects.all()  # Obtener todos los departamentos
    form = DepartamentoForm(request.POST or None)  # Crear el formulario
    if form.is_valid():
        form.save()  # Guardar el nuevo departamento
        return redirect('almacen:crear_departamento')  # Redirige a la misma página para mostrar el nuevo departamento
    return render(request, 'almacen/crear_departamento.html', {'form': form, 'departamentos': departamentos})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def editar_departamento(request, pk):
    departamento = get_object_or_404(Departamento, pk=pk)  # Obtener el departamento por su PK
    form = DepartamentoForm(request.POST or None, instance=departamento)  # Rellenar el formulario con los datos existentes
    if form.is_valid():
        form.save()  # Guardar los cambios en el departamento
        return redirect('almacen:crear_departamento')  # Redirige a la vista de creación (o a donde desees)
    return render(request, 'almacen/editar_departamento.html', {'form': form, 'departamentos': Departamento.objects.all()})


# Create your views here.
@login_required
@grupo_requerido('Administrador', 'Almacen')
def crear_articulo(request):
    articulos = Articulo.objects.select_related('categoria', 'unidad_medida', 'ubicacion')
    form = ArticuloForm(request.POST or None)  # Crear el formulario
    if form.is_valid():
        form.save()  # Guardar el nuevo artículo
        return redirect('almacen:crear_articulo')  # Redirige a la misma página para mostrar el nuevo artículo
    return render(request, 'almacen/crear_articulo.html', {'form': form, 'articulos': articulos})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def editar_articulo(request, pk):
    articulo = get_object_or_404(Articulo, pk=pk)  # Obtener el artículo por su PK
    form = ArticuloForm(request.POST or None, instance=articulo)  # Rellenar el formulario con los datos existentes
    if form.is_valid():
        form.save()  # Guardar los cambios en el artículo
        return redirect('almacen:crear_articulo')  # Redirige a la vista de creación (o a donde desees)
    articulos = Articulo.objects.select_related('categoria', 'unidad_medida', 'ubicacion')
    return render(request, 'almacen/editar_articulo.html', {'form': form, 'articulos': articulos})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def crear_proveedor(request):
    proveedores = Proveedor.objects.all()  # Obtener todos los proveedores
    form = ProveedorForm(request.POST or None)  # Crear el formulario
    if form.is_valid():
        form.save()  # Guardar el nuevo proveedor
        return redirect('almacen:crear_proveedor')  # Redirige a la misma página para mostrar el nuevo proveedor
    return render(request, 'almacen/crear_proveedor.html', {'form': form, 'proveedores': proveedores})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def editar_proveedor(request, pk):
    proveedor = get_object_or_404(Proveedor, pk=pk)  # Obtener el proveedor por su PK
    form = ProveedorForm(request.POST or None, instance=proveedor)  # Rellenar el formulario con los datos existentes
    if form.is_valid():
        form.save()  # Guardar los cambios en el proveedor
        return redirect('almacen:crear_proveedor')  # Redirige a la vista de creación (o a donde desees)
    return render(request, 'almacen/editar_proveedor.html', {'form': form, 'proveedores': Proveedor.objects.all()})

# Views for Categoria
@login_required
@grupo_requerido('Administrador', 'Almacen')
def crear_categoria(request):
    categorias = Categoria.objects.all()  # Obtener todas las categorías
    form = CategoriaForm(request.POST or None)  # Crear el formulario
    if form.is_valid():
        form.save()  # Guardar la nueva categoría
        return redirect('almacen:crear_categoria')  # Redirige a la misma página para mostrar la nueva categoría
    return render(request, 'almacen/crear_categoria.html', {'form': form, 'categorias': categorias})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def editar_categoria(request, pk):
    categoria = get_object_or_404(Categoria, pk=pk)  # Obtener la categoría por su PK
    form = CategoriaForm(request.POST or None, instance=categoria)  # Rellenar el formulario con los datos existentes
    if form.is_valid():
        form.save()  # Guardar los cambios en la categoría
        return redirect('almacen:crear_categoria')  # Redirige a la vista de creación (o a donde desees)
    return render(request, 'almacen/editar_categoria.html', {'form': form, 'categorias': Categoria.objects.all()})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def crear_unidad(request):
    unidades = UnidadDeMedida.objects.all()  # Obtener todas las unidades de medida
    form = UnidadDeMedidaForm(request.POST or None)  # Crear el formulario
    if form.is_valid():
        form.save()  # Guardar la nueva unidad de medida
        return redirect('almacen:crear_unidad')  # Redirige a la misma página para mostrar la nueva unidad
    return render(request, 'almacen/crear_unidad.html', {'form': form, 'unidades': unidades})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def editar_unidad(request, pk):
    unidad = get_object_or_404(UnidadDeMedida, pk=pk)
    if request.method == 'POST':
        form = UnidadDeMedidaForm(request.POST, instance=unidad)
        if form.is_valid():
            form.save()
            return redirect('almacen:crear_unidad')  # Redirige a la lista de unidades
    else:
        form = UnidadDeMedidaForm(instance=unidad)

    return render(request, 'almacen/crear_unidad.html', {'form': form})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def crear_programa(request):
    programas = Programa.objects.all()
    form = ProgramaForm(request.POST or None)
    if form.is_valid():
        form.save()
        return redirect('almacen:crear_programa')  # Ajusta a tu namespace de URLs
    return render(request, 'almacen/crear_programa.html', {'form': form, 'programas': programas})


@login_required
@grupo_requerido('Administrador', 'Almacen')
def editar_programa(request, pk):
    programa = get_object_or_404(Programa, pk=pk)
    programas = Programa.objects.all()
    if request.method == 'POST':
        form = ProgramaForm(request.POST, instance=programa)
        if form.is_valid():
            form.save()
            return redirect('almacen:crear_programa')
    else:
        form = ProgramaForm(instance=programa)
    return render(request, 'almacen/crear_programa.html', {'form': form, 'programas': programas})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def crear_dependencia(request):
    dependencias = Dependencia.objects.all()
    form = DependenciaForm(request.POST or None)
    if form.is_valid():
        form.save()
        return redirect('almacen:crear_dependencia')
    return render(request, 'almacen/crear_dependencia.html', {'form': form, 'dependencias': dependencias})


@login_required
@grupo_requerido('Administrador', 'Almacen')
def editar_dependencia(request, pk):
    dependencia = get_object_or_404(Dependencia, pk=pk)
    dependencias = Dependencia.objects.all()

    if request.method == 'POST':
        form = DependenciaForm(request.POST, instance=dependencia)
        if form.is_valid():
            form.save()
            return redirect('almacen:crear_dependencia')
    else:
        form = DependenciaForm(instance=dependencia)

    return render(request, 'almacen/crear_dependencia.html', {'form': form, 'dependencias': dependencias})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def crear_ubicacion(request):
    ubicaciones = Ubicacion.objects.all()
    form = UbicacionForm(request.POST or None)

    if form.is_valid():
        # Guardamos el formulario sin el commit para poder manipular el objeto antes de guardarlo
        ubicacion = form.save(commit=False)
        
        # Solo establecer 'activo' como True si es una nueva ubicación (sin pk)
        if not ubicacion.pk:
            ubicacion.activo = True
        
        # Guardamos la ubicación
        ubicacion.save()
        
        # Redirigimos a la misma página para mostrar la nueva ubicación creada
        return redirect('almacen:crear_ubicacion')

    return render(request, 'almacen/crear_ubicacion.html', {'form': form, 'ubicaciones': ubicaciones})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def editar_ubicacion(request, pk):
    ubicacion = get_object_or_404(Ubicacion, pk=pk)
    form = UbicacionForm(request.POST or None, instance=ubicacion)
    if form.is_valid():
        form.save()
        return redirect('almacen:crear_ubicacion')  # Redirige a la vista de creación
    return render(request, 'almacen/editar_ubicacion.html', {'form': form, 'ubicaciones': Ubicacion.objects.all()})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def buscar_proveedor_por_nit(request, nit):
    try:
        proveedor = Proveedor.objects.get(nit=nit)
        # Devuelve los datos del proveedor en formato JSON
        return JsonResponse({
            'nombre': proveedor.nombre,
            'telefono': proveedor.telefono,
            'direccion': proveedor.direccion,
        })
    except Proveedor.DoesNotExist:
        # Si no se encuentra el proveedor, devuelve un error
        return JsonResponse({'error': 'Proveedor no encontrado'}, status=404)


@login_required
@grupo_requerido('Administrador', 'Almacen')
@require_POST
@transaction.atomic
def eliminar_detalle_factura(request, detalle_id):
    detalle = get_object_or_404(DetalleFactura, pk=detalle_id)
    documento = form1h.objects.select_for_update().get(pk=detalle.form1h_id)
    if documento.estado == 'confirmado':
        return JsonResponse({'success': False, 'error': 'El formulario está confirmado.'}, status=409)
    detalle.delete()
    return JsonResponse({'success': True})


def obtener_detalle_factura(request, detalle_id):
    detalle = get_object_or_404(DetalleFactura, id=detalle_id)
    data = {
        'articulo': detalle.articulo.id,
        'cantidad': detalle.cantidad,
        'precio_unitario': detalle.precio_unitario,
        'renglon': detalle.renglon,
        'fecha_vencimiento': detalle.fecha_vencimiento.strftime('%Y-%m-%d') if detalle.fecha_vencimiento else '',
    }
    return JsonResponse(data)

@login_required
@grupo_requerido('Administrador', 'Almacen')  
@transaction.atomic
def editar_detalle_factura(request):
    if request.method == 'POST':
        detalle_id = request.POST.get("detalle_id")  # Obtener el ID del detalle
        detalle = get_object_or_404(DetalleFactura, id=detalle_id)  # Buscar el detalle existente

        documento = form1h.objects.select_for_update().get(pk=detalle.form1h_id)
        destino = redirect('almacen:agregar_detalle_factura', form1h_id=documento.pk)
        if documento.estado != 'borrador':
            messages.error(request, 'Solo se pueden editar detalles de un borrador.')
            return destino

        # Obtener el artículo y validar si requiere fecha de vencimiento
        articulo_id = request.POST.get("articulo")
        articulo = get_object_or_404(Articulo, id=articulo_id)

        # Verificar si el artículo requiere fecha de vencimiento
        if articulo.requiere_vencimiento:
            fecha_vencimiento = request.POST.get("fecha_vencimiento")
            if not fecha_vencimiento:  # Si no se envió la fecha de vencimiento
                raise ValidationError("Este artículo requiere una fecha de vencimiento.")
        else:
            fecha_vencimiento = None  # No es necesario asignar fecha si no se requiere

        # Actualizar los campos del detalle
        detalle.articulo_id = articulo_id
        try:
            detalle.cantidad = int(request.POST.get('cantidad', ''))
            detalle.precio_unitario = Decimal(request.POST.get('precio_unitario', ''))
        except (ValueError, InvalidOperation):
            messages.error(request, 'Ingrese una cantidad y un precio válidos.')
            return destino
        try:
            detalle.renglon = int(articulo.renglon_presupuestario or 0)
        except (TypeError, ValueError):
            detalle.renglon = 0
        detalle.precio_total = detalle.cantidad * detalle.precio_unitario  # Multiplicación correcta
        
        # Si se requiere fecha de vencimiento y está presente, guardarla
        if fecha_vencimiento:
            detalle.fecha_vencimiento = fecha_vencimiento
        
        try:
            detalle.save()
        except ValidationError as error:
            messages.error(request, '; '.join(error.messages))
            return destino

        # Redirigir después de la actualización
        return redirect('almacen:agregar_detalle_factura', form1h_id=detalle.form1h.id)

    return HttpResponseNotAllowed(['POST'])

@login_required
@grupo_requerido('Administrador', 'Almacen')
def user_create(request):
    if request.method == 'POST':
        form = UserCreateForm(request.POST, request.FILES)
        if form.is_valid():
            user = form.save(commit=False)
            password = form.cleaned_data.get('new_password')
            user.set_password(password)
            user.save()

            group = form.cleaned_data.get('group')
            user.groups.add(group)

            # ✅ Espera a que la señal cree el perfil automáticamente
            foto = form.cleaned_data.get('foto')
            try:
                perfil = user.perfil  # accede al perfil creado por la señal
                if foto:
                    perfil.foto = foto
                    perfil.save()
            except Perfil.DoesNotExist:
                # Fallback solo si la señal falló (raro)
                Perfil.objects.create(user=user, foto=foto)

            messages.success(request, 'Usuario creado correctamente.')
            return redirect('almacen:user_create')
    else:
        form = UserCreateForm()

    users = User.objects.all()
    return render(request, 'almacen/user_form_create.html', {'form': form, 'users': users})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def user_edit(request, user_id):
    user = get_object_or_404(User, pk=user_id)
    try:
        perfil = user.perfil
    except Perfil.DoesNotExist:
        perfil = Perfil(user=user)

    if request.method == 'POST':
        form_user = UserEditForm(request.POST, instance=user)
        form_perfil = PerfilForm(request.POST, request.FILES, instance=perfil)
        if form_user.is_valid() and form_perfil.is_valid():
            user = form_user.save(commit=False)
            user.save()

            # Actualizar grupo: limpiar y agregar el nuevo grupo
            group = form_user.cleaned_data.get('group')
            if group:
                user.groups.clear()
                user.groups.add(group)

            perfil = form_perfil.save(commit=False)
            perfil.user = user
            perfil.save()

            messages.success(request, 'Usuario editado correctamente.')
            return redirect('almacen:user_create')
    else:
        form_user = UserEditForm(instance=user)
        form_perfil = PerfilForm(instance=perfil)

    context = {
        'form': form_user,
        'perfil_form': form_perfil,
        'users': User.objects.all(),
    }
    return render(request, 'almacen/user_form_edit.html', context)



@login_required
@grupo_requerido('Administrador', 'Almacen')
def perfil_edit(request, user_id):
    user = get_object_or_404(User, pk=user_id)
    try:
        perfil = user.perfil
    except Perfil.DoesNotExist:
        perfil = Perfil(user=user)
    
    if request.method == 'POST':
        form = PerfilForm(request.POST, request.FILES, instance=perfil)
        if form.is_valid():
            form.save()
            return redirect('almacen:user_edit', user_id=user.id)
    else:
        form = PerfilForm(instance=perfil)
    
    return render(request, 'almacen/perfil_edit.html', {'form': form, 'user': user})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def user_delete(request, user_id):
    user = get_object_or_404(User, id=user_id)
    if request.method == 'POST':
        try:
            user.delete()
        except ProtectedError:
            return render(request, 'almacen/user_confirm_delete.html', {
                'user': user, 'eliminacion_protegida': True,
            }, status=409)
        return redirect('almacen:user_create')  # Redirige a la misma página para mostrar la lista actualizada
    return render(request, 'almacen/user_confirm_delete.html', {'user': user})


def home(request):
    return render(request, 'almacen/login.html')

from datetime import timedelta
from django.utils import timezone
from django.db.models import Count, Q, Sum
import json

@login_required
@grupo_requerido('Administrador', 'Almacen')
def dahsboard(request):
    # Totales de artículos activos/inactivos
    totales_articulos = Articulo.objects.aggregate(
        activos=Count('id', filter=Q(activo=True)),
        inactivos=Count('id', filter=Q(activo=False))
    )

    # Suma de Kardex: entradas/salidas
    ingresos = Kardex.objects.filter(tipo_movimiento='INGRESO').aggregate(total=Sum('cantidad'))['total'] or 0
    salidas = Kardex.objects.filter(tipo_movimiento='SALIDA').aggregate(total=Sum('cantidad'))['total'] or 0

    # Requerimientos por estado
    estados_orden = ['pendiente', 'despachado', 'rechazado', 'enviado']
    req_por_estado = Requerimiento.objects.values('estado').annotate(cuenta=Count('id'))
    req_por_estado = sorted(
        list(req_por_estado),
        key=lambda r: estados_orden.index(r['estado']) if r['estado'] in estados_orden else len(estados_orden)
    )

    labels_req = [r['estado'].capitalize() for r in req_por_estado]
    data_req = [r['cuenta'] for r in req_por_estado]
    total_reqs = sum(data_req)

    # Evolución semanal de requerimientos (este mes)
    today = timezone.now().date()
    stm = today.replace(day=1)
    etm = (stm + timedelta(days=32)).replace(day=1) - timedelta(days=1)

    req_sem = Requerimiento.objects.annotate(
        week=TruncWeek('fecha_creacion')
    ).filter(fecha_creacion__range=(stm, etm)).values('week').annotate(cuenta=Count('id')).order_by('week')

    semanas = [r['week'].strftime('%b %d') for r in req_sem]
    cantidad_sem = [r['cuenta'] for r in req_sem]

    # NUEVO: Artículos por vencer (en los próximos 30 días)
    limite = today + timedelta(days=30)

    detalles_por_vencer = DetalleFactura.objects.filter(
        articulo__requiere_vencimiento=True,
        fecha_vencimiento__gte=today,
        fecha_vencimiento__lte=limite,
    ).values('fecha_vencimiento').annotate(cantidad=Count('id')).order_by('fecha_vencimiento')

    fechas_vencimiento = [item['fecha_vencimiento'].strftime('%Y-%m-%d') for item in detalles_por_vencer]
    cantidades_vencimiento = [item['cantidad'] for item in detalles_por_vencer]
    total_por_vencer = sum(cantidades_vencimiento)

    context = {
        'totales_articulos': totales_articulos,
        'ingresos': ingresos,
        'salidas': salidas,
        'labels_req': json.dumps(labels_req),
        'data_req': json.dumps(data_req),
        'semanas': json.dumps(semanas),
        'cantidad_sem': json.dumps(cantidad_sem),
        'total_por_vencer': total_por_vencer,
        'fechas_vencimiento': json.dumps(fechas_vencimiento),
        'cantidades_vencimiento': json.dumps(cantidades_vencimiento),
    }

    return render(request, 'almacen/dashboard.html', context)

@login_required
@grupo_requerido('Administrador', 'Almacen')
def articulos_por_vencer(request):
    today = timezone.now().date()
    limite = today + timedelta(days=30)

    # Obtener todas las salidas agrupadas por DetalleFactura (fuente_factura)
    salidas_dict = Kardex.objects.filter(
        tipo_movimiento='SALIDA',
        fuente_factura__isnull=False
    ).values('fuente_factura').annotate(
        total=Coalesce(Sum('cantidad'), 0)
    )

    # Convertir a diccionario para acceso rápido
    salidas_map = {item['fuente_factura']: item['total'] for item in salidas_dict}

    # Artículos por vencer
    articulos_vencer = DetalleFactura.objects.filter(
        articulo__requiere_vencimiento=True,
        fecha_vencimiento__gte=today,
        fecha_vencimiento__lte=limite,
        form1h__estado='confirmado'
    ).select_related('articulo', 'form1h').order_by('fecha_vencimiento')

    # Artículos vencidos
    articulos_vencidos = DetalleFactura.objects.filter(
        articulo__requiere_vencimiento=True,
        fecha_vencimiento__lt=today,
        form1h__estado='confirmado'
    ).select_related('articulo', 'form1h').order_by('-fecha_vencimiento')

    # Calcular el stock restante manualmente (sin Subquery)
    for detalle in list(articulos_vencer) + list(articulos_vencidos):
        total_salidas = salidas_map.get(detalle.pk, 0)
        detalle.stock_restante = detalle.cantidad - total_salidas

    context = {
        'articulos_vencer': articulos_vencer,
        'articulos_vencidos': articulos_vencidos,
        'today': today,
        'limite': limite,
    }

    return render(request, 'almacen/articulos_por_vencer.html', context)




def signout(request):
    logout(request)
    return redirect('almacen:signin')


def signin(request):  
    institucion = Institucion.objects.first()
    if request.method == 'GET':
        # Deberías instanciar el AuthenticationForm correctamente
        return render(request, 'almacen/login.html', {
            'form': AuthenticationForm(),
            'institucion': institucion,
        })
    else:
        # Se instancia AuthenticationForm con los datos del POST para mantener el estado
        form = AuthenticationForm(request, data=request.POST)
        
        if form.is_valid():
            # El método authenticate devuelve el usuario si es válido
            user = form.get_user()
            
            # Si el usuario es encontrado, se inicia sesión
            auth_login(request, user)
            
            # Ahora verificamos los grupos
            for g in user.groups.all():
                print(g.name)
                if g.name == 'Administrador':
                    return redirect('almacen:dahsboard')
                elif g.name == 'Departamento':
                    return redirect('almacen:crear_requerimiento')
                elif g.name == 'Gestor':
                    return redirect('almacen:listado_solicitudes_gestor')
            # Si no se encuentra el grupo adecuado, se redirige a una página por defecto
            return redirect('dahsboard')
        else:
            # Si el formulario no es válido, se retorna con el error
            return render(request, 'almacen/login.html', {
                'form': form,  # Pasamos el formulario con los errores
                'error': 'Usuario o contraseña incorrectos',
                'institucion': institucion,
            })


def _parse_fecha_libro_mayor(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def _moneda(valor):
    return Decimal(valor or 0).quantize(Decimal('0.01'))


def _normalizar_rango_renglones(inicio=None, fin=None):
    try:
        inicio = int(inicio)
    except (TypeError, ValueError):
        inicio = 300
    try:
        fin = int(fin)
    except (TypeError, ValueError):
        fin = 399
    inicio = max(300, min(inicio, 399))
    fin = max(300, min(fin, 399))
    if inicio > fin:
        inicio, fin = fin, inicio
    return inicio, fin


def _departamentos_permitidos_libro_mayor(usuario):
    if usuario.is_superuser or usuario.groups.filter(name__in=['Administrador', 'Almacen']).exists():
        return None
    if usuario.groups.filter(name__in=['Departamento', 'Gestor']).exists():
        return list(UsuarioDepartamento.objects.filter(usuario=usuario).values_list('departamento_id', flat=True))
    return []


def _movimiento_corresponde_departamento(movimiento, departamento_ids):
    if departamento_ids is None:
        return True
    if not departamento_ids:
        return False
    if movimiento.fuente_asignacion_id:
        return movimiento.fuente_asignacion.destino_id in departamento_ids
    if movimiento.fuente_despacho_id and movimiento.fuente_despacho.requerimiento_id:
        return movimiento.fuente_despacho.requerimiento.departamento_id in departamento_ids
    return movimiento.tipo_movimiento == 'INGRESO'


def _datos_departamento_movimiento(movimiento):
    if movimiento.fuente_asignacion_id:
        return movimiento.fuente_asignacion.destino.nombre
    if movimiento.fuente_despacho_id and movimiento.fuente_despacho.requerimiento_id:
        return movimiento.fuente_despacho.requerimiento.departamento.nombre
    return ''


def _calcular_movimientos_valorizados(articulo, departamento_ids, fecha_inicio=None, fecha_fin=None):
    saldo_cantidad = 0
    saldo_monto = Decimal('0.00')
    resumen = {
        'saldo_inicial_cantidad': 0,
        'saldo_inicial_monto': Decimal('0.00'),
        'entradas_cantidad': 0,
        'entradas_monto': Decimal('0.00'),
        'salidas_cantidad': 0,
        'salidas_monto': Decimal('0.00'),
        'sin_costo': False,
        'movimientos': [],
        'tuvo_movimientos': False,
    }

    movimientos, totales = valoracion.reconstruir(articulo)
    legados = totales['ajustes_legados'] if departamento_ids is None else ()
    ajuste_inicial = sum((importe for fecha, importe in legados
                          if fecha_inicio and timezone.localdate(fecha) < fecha_inicio), valoracion.CERO)
    ajuste_periodo = sum((importe for fecha, importe in legados
                          if (not fecha_inicio or timezone.localdate(fecha) >= fecha_inicio)
                          and (not fecha_fin or timezone.localdate(fecha) <= fecha_fin)), valoracion.CERO)
    ajustes = valoracion.CERO
    for mov in movimientos:
        origen = mov.movimiento_revertido if mov.movimiento_revertido_id else mov
        if not _movimiento_corresponde_departamento(origen, departamento_ids):
            continue
        resumen['tuvo_movimientos'] = True
        cantidad = mov.cantidad
        es_ingreso, es_salida = mov.es_entrada, mov.es_salida
        costo_unitario, monto = mov.precio_unitario, mov.precio_total
        sin_costo_movimiento = mov.sin_costo
        ajuste = mov.ajuste_valoracion if departamento_ids is None else valoracion.CERO
        saldo_cantidad += mov.entrada_cantidad - mov.salida_cantidad
        saldo_monto += mov.entrada_costo_total - mov.salida_costo_total + ajuste

        if sin_costo_movimiento:
            resumen['sin_costo'] = True

        fecha_mov = timezone.localdate(mov.fecha)
        dentro_rango = (not fecha_inicio or fecha_mov >= fecha_inicio) and (not fecha_fin or fecha_mov <= fecha_fin)
        if fecha_inicio and fecha_mov < fecha_inicio:
            resumen['saldo_inicial_cantidad'] = saldo_cantidad
            resumen['saldo_inicial_monto'] = saldo_monto
            continue
        if not dentro_rango:
            continue

        if es_ingreso:
            resumen['entradas_cantidad'] += cantidad
            resumen['entradas_monto'] = _moneda(resumen['entradas_monto'] + monto)
        elif es_salida:
            resumen['salidas_cantidad'] += cantidad
            resumen['salidas_monto'] = _moneda(resumen['salidas_monto'] + monto)

        ajustes += ajuste
        resumen['movimientos'].append({
            'fecha': mov.fecha,
            'tipo_movimiento': mov.tipo_movimiento,
            'referencia': mov.numero_kardex,
            'departamento': _datos_departamento_movimiento(origen),
            'entrada_cantidad': cantidad if es_ingreso else 0,
            'entrada_monto': monto if es_ingreso else Decimal('0.00'),
            'salida_cantidad': cantidad if es_salida else 0,
            'salida_monto': monto if es_salida else Decimal('0.00'),
            'saldo_cantidad': saldo_cantidad,
            'saldo_monto': saldo_monto + sum(
                (importe for fecha, importe in legados if fecha <= mov.fecha), valoracion.CERO),
            'costo_unitario': costo_unitario,
            'sin_costo': sin_costo_movimiento,
            'revisar': saldo_cantidad < 0 or saldo_monto < 0,
            'observacion': mov.observacion,
        })

    if not fecha_inicio:
        resumen['saldo_inicial_cantidad'] = 0
        resumen['saldo_inicial_monto'] = Decimal('0.00')
    resumen['saldo_inicial_monto'] += ajuste_inicial
    ajustes += ajuste_periodo
    resumen['saldo_final_cantidad'] = resumen['saldo_inicial_cantidad'] + resumen['entradas_cantidad'] - resumen['salidas_cantidad']
    resumen['saldo_final_monto'] = _moneda(resumen['saldo_inicial_monto'] + resumen['entradas_monto'] - resumen['salidas_monto'] + ajustes)
    resumen['costo_promedio'] = _moneda(resumen['saldo_final_monto'] / Decimal(resumen['saldo_final_cantidad'])) if resumen['saldo_final_cantidad'] > 0 else Decimal('0.00')
    resumen['revisar'] = resumen['saldo_final_cantidad'] < 0 or resumen['saldo_final_monto'] < 0
    return resumen


def generar_datos_libro_mayor(fecha_inicio=None, fecha_fin=None, renglon_inicio=300, renglon_fin=399, articulo=None, departamento=None, usuario=None, incluir_sin_movimientos=False):
    renglon_inicio, renglon_fin = _normalizar_rango_renglones(renglon_inicio, renglon_fin)
    fecha_inicio = _parse_fecha_libro_mayor(fecha_inicio) if isinstance(fecha_inicio, str) else fecha_inicio
    fecha_fin = _parse_fecha_libro_mayor(fecha_fin) if isinstance(fecha_fin, str) else fecha_fin

    departamento_ids = None
    if usuario is not None:
        departamento_ids = _departamentos_permitidos_libro_mayor(usuario)
    if departamento:
        try:
            departamento_id = int(departamento)
            departamento_ids = [departamento_id] if departamento_ids is None or departamento_id in departamento_ids else []
        except (TypeError, ValueError):
            departamento_ids = []

    articulos = Articulo.objects.select_related('unidad_medida').order_by('renglon_presupuestario', 'nombre')
    if articulo:
        articulos = articulos.filter(id=articulo)

    filas = []
    for art in articulos:
        renglon_texto = (art.renglon_presupuestario or '').strip()
        if not renglon_texto.isdigit():
            continue
        renglon_numero = int(renglon_texto)
        if not (renglon_inicio <= renglon_numero <= renglon_fin):
            continue
        calculo = _calcular_movimientos_valorizados(art, departamento_ids, fecha_inicio, fecha_fin)
        if not calculo['tuvo_movimientos'] and not incluir_sin_movimientos:
            continue
        filas.append({
            'renglon': str(renglon_numero),
            'codigo': art.codigo,
            'articulo': art.nombre,
            'unidad': str(art.unidad_medida) if art.unidad_medida else '',
            'saldo_inicial_cantidad': calculo['saldo_inicial_cantidad'],
            'saldo_inicial_monto': calculo['saldo_inicial_monto'],
            'entradas_cantidad': calculo['entradas_cantidad'],
            'entradas_monto': calculo['entradas_monto'],
            'salidas_cantidad': calculo['salidas_cantidad'],
            'salidas_monto': calculo['salidas_monto'],
            'saldo_final_cantidad': calculo['saldo_final_cantidad'],
            'saldo_final_monto': calculo['saldo_final_monto'],
            'costo_promedio': calculo['costo_promedio'],
            'sin_costo': calculo['sin_costo'],
            'revisar': calculo['revisar'],
            'articulo_id': art.id,
        })

    totales = {
        'total_renglones': len({fila['renglon'] for fila in filas}),
        'total_articulos': len(filas),
        'total_entradas_cantidad': sum(fila['entradas_cantidad'] for fila in filas),
        'total_entradas_monto': _moneda(sum((fila['entradas_monto'] for fila in filas), Decimal('0.00'))),
        'total_salidas_cantidad': sum(fila['salidas_cantidad'] for fila in filas),
        'total_salidas_monto': _moneda(sum((fila['salidas_monto'] for fila in filas), Decimal('0.00'))),
        'saldo_final_cantidad': sum(fila['saldo_final_cantidad'] for fila in filas),
        'saldo_final_monto': _moneda(sum((fila['saldo_final_monto'] for fila in filas), Decimal('0.00'))),
    }
    filtros = {
        'fecha_inicio': fecha_inicio,
        'fecha_fin': fecha_fin,
        'renglon_inicio': renglon_inicio,
        'renglon_fin': renglon_fin,
        'articulo': str(articulo or ''),
        'departamento': str(departamento or ''),
        'incluir_sin_movimientos': incluir_sin_movimientos,
    }
    return {'filas': filas, 'totales': totales, 'filtros': filtros}



@login_required
@grupo_requerido('Administrador', 'Almacen', 'Departamento', 'Gestor')
def libro_mayor(request):
    datos = generar_datos_libro_mayor(
        fecha_inicio=request.GET.get('fecha_inicio'),
        fecha_fin=request.GET.get('fecha_fin'),
        renglon_inicio=request.GET.get('renglon_inicio', 300),
        renglon_fin=request.GET.get('renglon_fin', 399),
        articulo=request.GET.get('articulo'),
        departamento=request.GET.get('departamento'),
        usuario=request.user,
        incluir_sin_movimientos=request.GET.get('incluir_sin_movimientos') == 'on',
    )
    departamentos_ids = _departamentos_permitidos_libro_mayor(request.user)
    departamentos = Departamento.objects.all() if departamentos_ids is None else Departamento.objects.filter(id__in=departamentos_ids)
    return render(request, 'almacen/libro_mayor.html', {
        **datos,
        'articulos': Articulo.objects.filter(renglon_presupuestario__regex=r'^3[0-9][0-9]$').order_by('codigo', 'nombre'),
        'departamentos': departamentos,
    })


@login_required
@grupo_requerido('Administrador', 'Almacen', 'Departamento', 'Gestor')
def libro_mayor_pdf(request):
    datos = generar_datos_libro_mayor(request.GET.get('fecha_inicio'), request.GET.get('fecha_fin'), request.GET.get('renglon_inicio', 300), request.GET.get('renglon_fin', 399), request.GET.get('articulo'), request.GET.get('departamento'), request.user, request.GET.get('incluir_sin_movimientos') == 'on')
    html_string = render_to_string('almacen/libro_mayor_pdf.html', {**datos, 'institucion': Institucion.objects.first(), 'generado': timezone.now()})
    pdf_file = HTML(string=html_string, base_url=request.build_absolute_uri('/')).write_pdf()
    response = HttpResponse(pdf_file, content_type='application/pdf')
    response['Content-Disposition'] = 'inline; filename="libro_mayor.pdf"'
    return response


@login_required
@grupo_requerido('Administrador', 'Almacen', 'Departamento', 'Gestor')
def libro_mayor_excel(request):
    datos = generar_datos_libro_mayor(request.GET.get('fecha_inicio'), request.GET.get('fecha_fin'), request.GET.get('renglon_inicio', 300), request.GET.get('renglon_fin', 399), request.GET.get('articulo'), request.GET.get('departamento'), request.user, request.GET.get('incluir_sin_movimientos') == 'on')
    wb = Workbook()
    ws = wb.active
    ws.title = 'Libro Mayor'
    ws.append(['Libro Mayor'])
    ws.append(['Generado', timezone.now().strftime('%d/%m/%Y %H:%M')])
    ws.append(['Rango renglones', f"{datos['filtros']['renglon_inicio']} - {datos['filtros']['renglon_fin']}"])
    ws.append(['Fecha inicio', datos['filtros']['fecha_inicio'] or ''])
    ws.append(['Fecha fin', datos['filtros']['fecha_fin'] or ''])
    ws.append([])
    headers = [
        'Renglón', 'Código', 'Artículo', 'Unidad',
        'Saldo Inicial Cantidad', 'Saldo Inicial Monto',
        'Entradas Cantidad', 'Entradas Monto',
        'Salidas Cantidad', 'Salidas Monto',
        'Saldo Final Cantidad', 'Saldo Final Monto', 'Costo Promedio'
    ]
    ws.append(headers)
    for cell in ws[7]:
        cell.font = Font(bold=True)
    for fila in datos['filas']:
        ws.append([
            fila['renglon'], fila['codigo'], fila['articulo'], fila['unidad'],
            fila['saldo_inicial_cantidad'], fila['saldo_inicial_monto'],
            fila['entradas_cantidad'], fila['entradas_monto'],
            fila['salidas_cantidad'], fila['salidas_monto'],
            fila['saldo_final_cantidad'], fila['saldo_final_monto'], fila['costo_promedio']
        ])
    ws.append([])
    ws.append([
        'TOTAL', '', '', '', '', '',
        datos['totales']['total_entradas_cantidad'], datos['totales']['total_entradas_monto'],
        datos['totales']['total_salidas_cantidad'], datos['totales']['total_salidas_monto'],
        datos['totales']['saldo_final_cantidad'], datos['totales']['saldo_final_monto'], ''
    ])
    for row in ws.iter_rows(min_row=8, min_col=5, max_col=11):
        for cell in row:
            if cell.column in [5, 7, 9, 11]:
                cell.number_format = formato_excel_cantidad(cell.value)
    for row in ws.iter_rows(min_row=8, min_col=6, max_col=13):
        for cell in row:
            if cell.column in [6, 8, 10, 12, 13]:
                cell.number_format = '"Q"#,##0.00'
    for col in ws.columns:
        letter = get_column_letter(col[0].column)
        ws.column_dimensions[letter].width = min(max(len(str(cell.value or '')) for cell in col) + 2, 50)
    response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = 'attachment; filename="libro_mayor.xlsx"'
    wb.save(response)
    return response


@login_required
@grupo_requerido('Administrador', 'Almacen', 'Departamento', 'Gestor')
def libro_mayor_movimientos(request, articulo_id):
    articulo = get_object_or_404(Articulo, id=articulo_id)
    fecha_inicio = _parse_fecha_libro_mayor(request.GET.get('fecha_inicio'))
    fecha_fin = _parse_fecha_libro_mayor(request.GET.get('fecha_fin'))
    departamento_ids = _departamentos_permitidos_libro_mayor(request.user)
    if request.GET.get('departamento'):
        try:
            departamento_id = int(request.GET.get('departamento'))
            departamento_ids = [departamento_id] if departamento_ids is None or departamento_id in departamento_ids else []
        except (TypeError, ValueError):
            departamento_ids = []
    calculo = _calcular_movimientos_valorizados(articulo, departamento_ids, fecha_inicio, fecha_fin)
    return render(request, 'almacen/libro_mayor_movimientos.html', {
        'articulo': articulo,
        'movimientos': calculo['movimientos'],
        'filtros': {'fecha_inicio': fecha_inicio, 'fecha_fin': fecha_fin},
    })

@login_required
@grupo_requerido('Administrador', 'Almacen')
def articulo_disponibilidad_json(request, articulo_id):
    articulo = get_object_or_404(Articulo, pk=articulo_id)
    existencia_total = Decimal(existencia_general_articulo(articulo))
    globales = resumen_global_articulo(articulo)
    asignado_divisiones = globales['asignado_divisiones']
    asignado_ubicaciones = DivisionArticuloUbicacion.objects.filter(division_articulo__articulo=articulo, activo=True).aggregate(total=Sum('cantidad_asignada'))['total'] or Decimal('0')
    reservado = globales['reservado']
    disponible_sin_reservar = max(Decimal('0'), existencia_total - reservado)
    disponible_para_division = globales['disponible_para_division']
    return JsonResponse({
        'codigo': articulo.codigo,
        'nombre': articulo.nombre,
        'existencia_total': str(existencia_total),
        'asignado_directo': str(globales['asignado_directo']),
        'consumido': str(globales['consumido']),
        'asignado_divisiones': str(asignado_divisiones),
        'comprometido_divisiones': str(globales['comprometido_divisiones']),
        'liberado_divisiones': str(globales['liberado_divisiones']),
        'asignado_ubicaciones': str(asignado_ubicaciones),
        'reservado': str(reservado),
        'disponible_sin_reservar': str(disponible_sin_reservar),
        'disponible_para_division': str(disponible_para_division),
        'revisar': disponible_sin_reservar <= 0,
    })

@login_required
@grupo_requerido('Administrador', 'Almacen')
@require_POST
@transaction.atomic
def desasignar_articulo_ubicacion(request, asignacion_id):
    asignacion = get_object_or_404(DivisionArticuloUbicacion, pk=asignacion_id)
    bloquear_departamento(asignacion.ubicacion)
    asignacion = DivisionArticuloUbicacion.objects.select_for_update().get(pk=asignacion.pk)
    redirect_to = request.POST.get('next') or reverse('almacen:division_detail', kwargs={'pk': asignacion.division_articulo.division_id})
    try:
        cantidad = Decimal(request.POST.get('cantidad_desasignar') or '0')
    except Exception:
        messages.error(request, 'Cantidad inválida para desasignar.')
        return redirect(redirect_to)
    disponible_para_desasignar = max(Decimal('0'), asignacion.disponible_ubicacion)
    if cantidad <= 0:
        messages.error(request, 'La cantidad a desasignar debe ser mayor a cero.')
        return redirect(redirect_to)
    if cantidad > disponible_para_desasignar:
        messages.error(request, 'No puede desasignar más de la cantidad disponible sin reservar.')
        return redirect(redirect_to)
    asignacion.cantidad_asignada -= cantidad
    if asignacion.cantidad_asignada <= 0 and asignacion.cantidad_reservada <= 0 and asignacion.cantidad_consumida_efectiva <= 0:
        asignacion.activo = False
    asignacion.save(update_fields=['cantidad_asignada', 'activo', 'fecha_actualizacion'])
    messages.success(request, f'Se desasignaron {cantidad_formato(cantidad)} unidades correctamente.')
    return redirect(redirect_to)

@login_required
@grupo_requerido('Administrador')
@require_POST
def liberar_stock_division_view(request, asignacion_id):
    from .liberacion_division import liberar_stock_division
    asignacion = get_object_or_404(DivisionArticulo, pk=asignacion_id)
    try:
        registro, creado = liberar_stock_division(asignacion.pk,
            request.POST.get('cantidad'), request.POST.get('justificacion'),
            request.user, request.POST.get('operacion'))
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
    except IntegrityError:
        messages.error(request, 'La operación no se registró. Recargue y compruebe el historial antes de reintentar.')
    else:
        globales = resumen_global_articulo(asignacion.articulo)
        texto = (f'Se liberaron {cantidad_formato(registro.cantidad)} unidades.' if creado
                 else 'Esta liberación ya estaba registrada; no se duplicó.')
        texto += (f' Disponible general para nuevas asignaciones: {cantidad_formato(globales["disponible_para_division"])}. '
                  f'Compromiso vigente en divisiones: {cantidad_formato(globales["comprometido_divisiones"])}.')
        messages.success(request, texto)
        if globales['requiere_revision']:
            messages.warning(request, ' '.join(globales['motivos_revision']))
    return redirect('almacen:division_detail', pk=asignacion.division_id)


@login_required
@grupo_requerido('Administrador', 'Almacen')
def division_list(request):
    divisiones = DivisionAlmacen.objects.order_by('nombre')
    for division in divisiones:
        division.total_ubicaciones_listado = DivisionUbicacion.objects.filter(
            division=division,
            activa=True
        ).values('ubicacion_id').distinct().count()
        division.total_articulos_listado = DivisionArticulo.objects.filter(
            division=division,
            activo=True
        ).values('articulo_id').distinct().count()
        division.total_reservado_listado = DivisionArticuloUbicacion.objects.filter(
            division_articulo__division=division,
            division_articulo__activo=True,
            activo=True
        ).aggregate(
            total=Coalesce(Sum('cantidad_reservada'), Decimal('0.00'))
        )['total']
    return render(request, 'almacen/divisiones/list.html', {'divisiones': divisiones})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def division_create(request):
    form = DivisionAlmacenForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        division = form.save(commit=False); division.creado_por = request.user; division.save()
        messages.success(request, 'División creada correctamente.')
        return redirect('almacen:division_detail', pk=division.pk)
    return render(request, 'almacen/divisiones/form.html', {'form': form, 'titulo': 'Crear División'})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def division_update(request, pk):
    division = get_object_or_404(DivisionAlmacen, pk=pk)
    form = DivisionAlmacenForm(request.POST or None, instance=division)
    if request.method == 'POST' and form.is_valid():
        form.save(); messages.success(request, 'División actualizada correctamente.')
        return redirect('almacen:division_detail', pk=division.pk)
    return render(request, 'almacen/divisiones/form.html', {'form': form, 'titulo': 'Editar División'})

@login_required
@grupo_requerido('Administrador', 'Almacen')
def division_detail(request, pk):
    from .models import TransferenciaSeccionDivision

    division = get_object_or_404(DivisionAlmacen, pk=pk)
    ubicacion_form = DivisionUbicacionForm(prefix='ubicacion')
    articulo_form = DivisionArticuloForm(prefix='articulo')
    if request.method == 'POST':
        accion = request.POST.get('accion')
        try:
            if accion == 'agregar_ubicacion':
                ubicacion_form = DivisionUbicacionForm(request.POST, prefix='ubicacion')
                if ubicacion_form.is_valid():
                    ubicacion = ubicacion_form.cleaned_data['ubicacion']
                    existente = DivisionUbicacion.objects.filter(division=division, ubicacion=ubicacion).first()
                    if existente and existente.activa:
                        messages.warning(request, 'Esta ubicación ya está agregada a esta división.')
                    elif existente:
                        existente.activa = True
                        existente.save(update_fields=['activa'])
                        messages.success(request, 'La ubicación ya existía y fue reactivada correctamente.')
                    else:
                        obj = ubicacion_form.save(commit=False)
                        obj.division = division
                        try:
                            obj.save()
                            messages.success(request, 'Ubicación agregada.')
                        except IntegrityError:
                            messages.warning(request, 'Esta ubicación ya está agregada a esta división.')
            elif accion == 'agregar_articulo':
                articulo_form = DivisionArticuloForm(request.POST, prefix='articulo')
                if articulo_form.is_valid():
                    obj = articulo_form.save(commit=False); obj.division = division; obj.asignado_por = request.user; obj.save(); messages.success(request, 'Artículo agregado.')
            elif accion == 'desactivar_ubicacion':
                DivisionUbicacion.objects.filter(pk=request.POST.get('id'), division=division).update(activa=False); messages.success(request, 'Ubicación desactivada.')
            elif accion == 'desactivar_articulo':
                DivisionArticulo.objects.filter(pk=request.POST.get('id'), division=division).update(activo=False); messages.success(request, 'Artículo desactivado.')
            elif accion == 'desasignar_ubicacion':
                messages.error(request, 'Use la opción de desasignación parcial e indique una cantidad.')
        except ValidationError as e:
            messages.error(request, e.message_dict if hasattr(e, 'message_dict') else e.messages)
        return redirect('almacen:division_detail', pk=division.pk)
    with contexto_lectura():
        ubicaciones = division.ubicaciones.select_related('ubicacion').order_by('ubicacion__nombre')
        from .liberacion_division import estado_liberacion
        articulos = list(division.articulos.select_related('articulo__categoria'))
        for articulo in articulos:
            articulo.liberacion_estado = estado_liberacion(articulo)
            articulo.operacion_liberacion = uuid.uuid4()
        es_administrador = request.user.is_superuser or request.user.groups.filter(name='Administrador').exists()
        return render(request, 'almacen/divisiones/detail.html', {
            'division': division, 'ubicacion_form': ubicacion_form, 'articulo_form': articulo_form,
            'ubicaciones': ubicaciones, 'articulos_division': articulos, 'es_administrador': es_administrador,
            'transferencias_recibidas': TransferenciaSeccionDivision.objects.filter(division_destino=division)
                .select_related('articulo', 'seccion_origen', 'usuario').order_by('-fecha', '-pk'),
            'liberaciones': division.liberaciones.select_related('articulo', 'usuario', 'division', 'asignacion')})

@login_required
@grupo_requerido('Administrador', 'Almacen')
@require_POST
def division_ubicacion_desactivar(request, pk):
    item = get_object_or_404(DivisionUbicacion, pk=pk)
    item.activa = False
    item.save(update_fields=['activa'])
    messages.success(request, 'Ubicación desactivada correctamente.')
    return redirect('almacen:division_detail', pk=item.division_id)

@login_required
@grupo_requerido('Administrador', 'Almacen')
@require_POST
def division_ubicacion_activar(request, pk):
    item = get_object_or_404(DivisionUbicacion, pk=pk)
    item.activa = True
    item.save(update_fields=['activa'])
    messages.success(request, 'Ubicación activada correctamente.')
    return redirect('almacen:division_detail', pk=item.division_id)

@login_required
@grupo_requerido('Administrador', 'Almacen')
@require_POST
def division_ubicacion_eliminar(request, pk):
    item = get_object_or_404(DivisionUbicacion, pk=pk)
    division_id = item.division_id
    tiene_asignaciones = DivisionArticuloUbicacion.objects.filter(
        division_articulo__division=item.division,
        ubicacion=item.ubicacion
    ).exists()
    if tiene_asignaciones:
        messages.error(request, 'No se puede eliminar porque tiene movimientos o asignaciones asociadas. Puede desactivarla.')
    else:
        try:
            item.delete()
            messages.success(request, 'Ubicación eliminada correctamente.')
        except IntegrityError:
            messages.error(request, 'No se puede eliminar porque tiene movimientos o asignaciones asociadas. Puede desactivarla.')
    return redirect('almacen:division_detail', pk=division_id)

@login_required
@grupo_requerido('Administrador', 'Almacen')
@lectura_consumos
def division_control(request):
    articulos = DivisionArticulo.objects.select_related('division','articulo','articulo__categoria').order_by('division__nombre','articulo__nombre')
    asignaciones = DivisionArticuloUbicacion.objects.filter(activo=True).select_related('division_articulo__division', 'division_articulo__articulo', 'ubicacion').order_by('division_articulo__division__nombre', 'ubicacion__nombre', 'division_articulo__articulo__nombre')
    totales = {}
    for articulo in articulos:
        fila = totales.setdefault(articulo.division_id, dict(division=articulo.division,
            historico=Decimal('0'), liberado=Decimal('0'), consumido=Decimal('0'),
            reservado=Decimal('0'), comprometido=Decimal('0'), disponible=Decimal('0')))
        fila['historico'] += articulo.cantidad_asignada
        fila['liberado'] += articulo.total_liberado
        fila['consumido'] += articulo.total_consumido
        fila['reservado'] += articulo.total_reservado
        fila['comprometido'] += articulo.compromiso_vigente
        fila['disponible'] += articulo.disponible_division
    return render(request, 'almacen/divisiones/control.html', {
        'articulos': articulos, 'asignaciones': asignaciones, 'totales_division': totales.values()})

@login_required
@grupo_requerido('Gestor', 'Departamento')
def mis_divisiones(request):
    deptos = UsuarioDepartamento.objects.filter(usuario=request.user).values_list('departamento_id', flat=True)
    articulos = DivisionArticulo.objects.filter(activo=True, division__ubicaciones__ubicacion_id__in=deptos, division__ubicaciones__activa=True).select_related('division','articulo','articulo__categoria','articulo__unidad_medida').distinct()
    asignaciones = DivisionArticuloUbicacion.objects.filter(ubicacion_id__in=deptos, activo=True)
    asignacion_map = {(a.division_articulo_id, a.ubicacion_id): a for a in asignaciones}
    return render(request, 'almacen/divisiones/mis_divisiones.html', {'articulos': articulos, 'deptos': deptos, 'asignacion_map': asignacion_map})

@login_required
@grupo_requerido('Gestor', 'Departamento')
@transaction.atomic
def autoasignar_division_articulo(request, pk):
    da = get_object_or_404(DivisionArticulo, pk=pk, activo=True)
    depto = UsuarioDepartamento.objects.filter(usuario=request.user, departamento__divisiones_almacen__division=da.division, departamento__divisiones_almacen__activa=True).first()
    if not depto:
        messages.error(request, 'No pertenece a esta división.'); return redirect('almacen:mis_divisiones')
    if request.method == 'POST':
        Articulo.objects.select_for_update().get(pk=da.articulo_id)
        bloquear_departamento(depto.departamento)
        da = DivisionArticulo.objects.select_for_update().get(pk=da.pk)
        try:
            cantidad = Decimal(request.POST.get('cantidad') or '0')
            if not cantidad.is_finite() or cantidad <= 0:
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            messages.error(request, 'La cantidad a autoasignar debe ser positiva y válida.')
            return redirect('almacen:mis_divisiones')
        obj = DivisionArticuloUbicacion.objects.filter(division_articulo=da, ubicacion=depto.departamento).first()
        if obj:
            obj.cantidad_asignada += cantidad
        else:
            obj = DivisionArticuloUbicacion(division_articulo=da, ubicacion=depto.departamento, cantidad_asignada=cantidad)
        obj.activo = True; obj.asignado_por = request.user
        try:
            obj.save(); messages.success(request, 'Artículo autoasignado correctamente.')
        except ValidationError as e:
            messages.error(request, e.message_dict if hasattr(e, 'message_dict') else e.messages)
    return redirect('almacen:mis_divisiones')

@login_required
@grupo_requerido('Gestor', 'Departamento')
def mis_articulos_asignados(request):
    deptos = UsuarioDepartamento.objects.filter(usuario=request.user).values_list('departamento_id', flat=True)
    asignaciones = [fila for departamento in Departamento.objects.filter(pk__in=deptos)
                    for fila in fuentes_departamento(departamento)]
    return render(request, 'almacen/divisiones/mis_articulos_asignados.html', {'asignaciones': asignaciones})


def obtener_referencia_movimiento(movimiento):
    if movimiento.fuente_factura_id:
        formulario = movimiento.fuente_factura.form1h
        return f'Formulario 1H {formulario.numero_serie_completo}'
    if movimiento.fuente_despacho_id:
        return f'Requerimiento REQ-{movimiento.fuente_despacho.requerimiento_id:06d}'
    if movimiento.fuente_asignacion_id:
        return f'Asignación directa #{movimiento.fuente_asignacion_id}'
    return f'Kardex {movimiento.numero_kardex}'


def _es_administrador(user):
    return user.is_superuser or user.groups.filter(name='Administrador').exists()


def _validar_acceso_reversion(request):
    if _es_administrador(request.user):
        return None
    messages.error(request, 'No tiene permiso para realizar reversiones.')
    return redirect('almacen:acceso_denegado')


def _saldo_actual_articulo(articulo_id):
    ultimo = Kardex.objects.filter(articulo_id=articulo_id).order_by('-fecha', '-id').first()
    return ultimo.saldo_actual if ultimo else 0


@login_required
@grupo_requerido('Administrador')
def reversiones_movimientos(request):
    acceso_denegado = _validar_acceso_reversion(request)
    if acceso_denegado:
        return acceso_denegado

    movimientos = list(Kardex.objects.select_related(
        'articulo', 'fuente_factura__form1h', 'fuente_asignacion',
        'fuente_despacho__requerimiento',
    ).order_by('-fecha', '-id'))
    reversiones_por_movimiento = {}
    if movimientos:
        movimiento_ids = [movimiento.id for movimiento in movimientos]
        reversiones = ReversionMovimiento.objects.filter(
            Q(movimiento_original_id__in=movimiento_ids)
            | Q(movimiento_reversion_id__in=movimiento_ids)
        ).select_related('realizado_por')
        for reversion in reversiones:
            nombre_usuario = (
                reversion.realizado_por.get_full_name().strip()
                or reversion.realizado_por.username
            )
            reversiones_por_movimiento[reversion.movimiento_original_id] = nombre_usuario
            if reversion.movimiento_reversion_id:
                reversiones_por_movimiento[reversion.movimiento_reversion_id] = nombre_usuario

    saldos = {}
    for movimiento in movimientos:
        movimiento.documento_origen = obtener_referencia_movimiento(movimiento)
        movimiento.revertido_por = reversiones_por_movimiento.get(movimiento.id, '—')
        if movimiento.articulo_id not in saldos:
            saldos[movimiento.articulo_id] = _saldo_actual_articulo(movimiento.articulo_id)
        movimiento.puede_revertir = movimiento.estado == 'activo'
        if (movimiento.puede_revertir
                and movimiento.tipo_movimiento == 'INGRESO'
                and saldos[movimiento.articulo_id] < movimiento.cantidad):
            movimiento.puede_revertir = False
            movimiento.motivo_no_reversible = 'Existencia insuficiente'

    return render(request, 'almacen/reversiones/movimientos.html', {
        'movimientos': movimientos,
    })


@login_required
@grupo_requerido('Administrador')
def reversiones_historial(request):
    acceso_denegado = _validar_acceso_reversion(request)
    if acceso_denegado:
        return acceso_denegado

    reversiones = ReversionMovimiento.objects.select_related(
        'realizado_por', 'articulo', 'movimiento_original', 'movimiento_reversion',
    )
    fecha_inicio = request.GET.get('fecha_inicio')
    fecha_fin = request.GET.get('fecha_fin')
    articulo = request.GET.get('articulo')
    tipo_reversion = request.GET.get('tipo_reversion')
    usuario = request.GET.get('usuario')
    if fecha_inicio:
        reversiones = reversiones.filter(fecha_reversion__date__gte=fecha_inicio)
    if fecha_fin:
        reversiones = reversiones.filter(fecha_reversion__date__lte=fecha_fin)
    if articulo:
        reversiones = reversiones.filter(articulo_id=articulo)
    if tipo_reversion:
        reversiones = reversiones.filter(tipo_reversion=tipo_reversion)
    if usuario:
        reversiones = reversiones.filter(realizado_por_id=usuario)

    return render(request, 'almacen/reversiones/historial.html', {
        'reversiones': reversiones,
        'articulos': Articulo.objects.order_by('codigo', 'nombre'),
        'administradores': User.objects.filter(
            Q(is_superuser=True) | Q(groups__name='Administrador')
        ).distinct().order_by('username'),
        'filtros': request.GET,
        'tipos_reversion': ReversionMovimiento.TIPO_REVERSION_CHOICES,
    })


@login_required
@grupo_requerido('Administrador')
def detalle_reversion(request, pk):
    acceso_denegado = _validar_acceso_reversion(request)
    if acceso_denegado:
        return acceso_denegado
    reversion = get_object_or_404(
        ReversionMovimiento.objects.select_related(
            'realizado_por', 'articulo', 'movimiento_original', 'movimiento_reversion',
        ), pk=pk,
    )
    return render(request, 'almacen/reversiones/detalle.html', {
        'reversion': reversion,
    })


@login_required
@grupo_requerido('Administrador')
def crear_reversion(request, kardex_id):
    acceso_denegado = _validar_acceso_reversion(request)
    if acceso_denegado:
        return acceso_denegado

    movimiento = get_object_or_404(Kardex.objects.select_related(
        'articulo', 'fuente_factura__form1h', 'fuente_asignacion',
        'fuente_despacho__requerimiento',
    ), pk=kardex_id)
    form = ReversionMovimientoForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                # Serializa movimientos nuevos y reversiones del mismo artículo.
                Articulo.objects.select_for_update().get(pk=movimiento.articulo_id)

                # Bloquea únicamente el registro Kardex para evitar
                # el error FOR UPDATE con relaciones opcionales (NULL).
                movimiento = Kardex.objects.select_for_update().get(
                    pk=kardex_id
                )

                if movimiento.estado == 'reversion':
                    raise ValidationError('No se puede revertir un movimiento de reversión.')

                if (movimiento.estado == 'revertido'
                        or ReversionMovimiento.objects.filter(
                            movimiento_original=movimiento
                        ).exists()):
                    raise ValidationError('Este movimiento ya fue revertido.')

                saldo_actual = _saldo_actual_articulo(movimiento.articulo_id)
                if (movimiento.tipo_movimiento == 'INGRESO'
                        and saldo_actual < movimiento.cantidad):
                    raise ValidationError(
                        'No se puede revertir este ingreso porque la existencia '
                        'actual del artículo no es suficiente.'
                    )

                importe, residuo = valoracion.preparar_reversion(movimiento)
                justificacion = form.cleaned_data['justificacion']
                tipo_inverso = 'SALIDA' if movimiento.tipo_movimiento == 'INGRESO' else 'INGRESO'
                movimiento_inverso = Kardex.objects.create(
                    articulo=movimiento.articulo,
                    tipo_movimiento=tipo_inverso,
                    cantidad=movimiento.cantidad,
                    estado='reversion',
                    movimiento_revertido=movimiento,
                    motivo_reversion=justificacion,
                    observacion=(
                        f'Reversión del movimiento {movimiento.numero_kardex}. '
                        f'Justificación: {justificacion}'
                    ),
                )
                valoracion.registrar_importe(movimiento_inverso, importe)
                reversion = ReversionMovimiento.objects.create(
                    movimiento_original=movimiento,
                    movimiento_reversion=movimiento_inverso,
                    tipo_reversion=movimiento.tipo_movimiento,
                    articulo=movimiento.articulo,
                    cantidad=movimiento.cantidad,
                    justificacion=justificacion,
                    realizado_por=request.user,
                    documento_referencia=obtener_referencia_movimiento(movimiento),
                    observacion_sistema=(
                        f'Se generó {movimiento_inverso.numero_kardex} como movimiento inverso.'
                    ),
                )
                Kardex.objects.filter(pk=movimiento.pk).update(
                    estado='revertido', motivo_reversion=justificacion,
                )
                valoracion.cerrar_reversion(reversion, residuo)
        except ValidationError as error:
            form.add_error(None, error)
        except IntegrityError:
            form.add_error(None, 'Este movimiento ya fue revertido.')
        else:
            messages.success(request, 'Reversión realizada correctamente.')
            return redirect('almacen:detalle_reversion', pk=reversion.pk)

    movimiento.documento_origen = obtener_referencia_movimiento(movimiento)
    movimiento.saldo_disponible = _saldo_actual_articulo(movimiento.articulo_id)
    return render(request, 'almacen/reversiones/crear_reversion.html', {
        'form': form,
        'movimiento': movimiento,
    })
