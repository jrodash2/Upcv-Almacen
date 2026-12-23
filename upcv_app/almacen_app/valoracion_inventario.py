"""Libro de valoración para movimientos físicos y compensaciones monetarias."""
from collections import defaultdict, deque
from decimal import Decimal, ROUND_HALF_EVEN, localcontext

from django.core.exceptions import ValidationError
from django.db import connection
from django.db.models import Q

from .models import (
    CierreHistorico675, CompensacionInventario, Kardex, ReversionMovimiento,
    ValorMovimientoInventario, existencia_general_articulo,
)

CERO = Decimal('0.00')


def moneda(importe):
    return importe.quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN)


def leer_legado(articulo_id):
    """Importes históricos de instalaciones que aplicaron la versión retirada."""
    return _leer_legado_por_articulo([articulo_id])[articulo_id]


def _leer_legado_por_articulo(articulo_ids):
    datos = defaultdict(lambda: ({}, deque()))
    if connection.vendor != 'postgresql':
        return datos
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT EXISTS (SELECT 1 FROM django_migrations WHERE app = 'almacen_app'
               AND name = '0062_valoracion_inventario')"""
        )
        if not cursor.fetchone()[0]:
            return datos
        cursor.execute(
            'SELECT articulo_id, id, valor_movimiento, fecha_valoracion FROM almacen_app_kardex WHERE articulo_id = ANY(%s)',
            [articulo_ids],
        )
        for articulo_id, pk, valor, fecha in cursor.fetchall():
            datos[articulo_id][0][pk] = (valor, fecha)
        cursor.execute(
            """SELECT c.articulo_id, a.fecha, a.importe FROM almacen_app_ajustevaloracion a
               JOIN almacen_app_conciliacionvaloracion c ON c.id = a.conciliacion_id
               WHERE c.articulo_id = ANY(%s) ORDER BY a.fecha, a.id""", [articulo_ids],
        )
        for articulo_id, fecha, importe in cursor.fetchall():
            datos[articulo_id][1].append((fecha, importe))
    return datos


def movimientos_fisicos(articulo):
    return _filtrar_movimientos_fisicos(Kardex.objects.filter(articulo=articulo))


def _filtrar_movimientos_fisicos(movimientos):
    return movimientos.exclude(estado='borrador_anulado').exclude(
        Q(tipo_movimiento='INGRESO', fuente_factura__isnull=False)
        & ~Q(fuente_factura__form1h__estado='confirmado') & ~Q(estado='reversion')
    )


def reconstruir(articulo, *, incluir_cierre=True):
    cierre = None
    if incluir_cierre and articulo.codigo == '675':
        cierre = CierreHistorico675.objects.filter(articulo=articulo).select_related('reversion').first()
    movimientos = list(movimientos_fisicos(articulo).select_related(
        'fuente_factura', 'valoracion_nueva', 'fuente_asignacion__destino',
        'fuente_despacho__requerimiento__departamento',
        'movimiento_revertido__fuente_asignacion__destino',
        'movimiento_revertido__fuente_despacho__requerimiento__departamento',
    ))
    importes_previos, ajustes_previos = leer_legado(articulo.pk) if incluir_cierre else ({}, [])
    compensaciones = dict(CompensacionInventario.objects.filter(reversion__articulo=articulo).values_list(
        'reversion__movimiento_reversion_id', 'importe',
    )) if incluir_cierre else {}
    originales = dict(ReversionMovimiento.objects.filter(
        movimiento_reversion_id__in=[movimiento.pk for movimiento in movimientos]
    ).values_list('movimiento_reversion_id', 'movimiento_original_id'))
    return _reconstruir_movimientos(movimientos, importes_previos, ajustes_previos, compensaciones, originales, cierre)


def costos_existencias(articulos):
    """Costo promedio vigente y saldo monetario del Kardex por artículo."""
    return {
        articulo_id: (moneda(total / unidades) if unidades > 0 else CERO, total)
        for articulo_id, (unidades, total) in saldos_valorados(articulo.pk for articulo in articulos).items()
    }


def saldos_valorados(articulo_ids):
    """Unidades y saldo monetario del Kardex por artículo."""
    articulo_ids = list(dict.fromkeys(articulo_ids))
    if not articulo_ids:
        return {}

    movimientos_por_articulo = defaultdict(list)
    movimientos = _filtrar_movimientos_fisicos(Kardex.objects.filter(articulo_id__in=articulo_ids))
    for movimiento in movimientos.select_related('fuente_factura', 'valoracion_nueva').order_by():
        movimientos_por_articulo[movimiento.articulo_id].append(movimiento)

    legados = _leer_legado_por_articulo(articulo_ids)
    compensaciones = defaultdict(dict)
    for articulo_id, movimiento_id, importe in CompensacionInventario.objects.filter(
        reversion__articulo_id__in=articulo_ids,
    ).values_list('reversion__articulo_id', 'reversion__movimiento_reversion_id', 'importe'):
        compensaciones[articulo_id][movimiento_id] = importe
    originales = dict(ReversionMovimiento.objects.filter(
        movimiento_reversion__articulo_id__in=articulo_ids,
    ).values_list('movimiento_reversion_id', 'movimiento_original_id'))
    cierres = {cierre.articulo_id: cierre for cierre in CierreHistorico675.objects.filter(
        articulo__codigo='675', articulo_id__in=articulo_ids,
    ).select_related('reversion')}

    saldos = {}
    for articulo_id in articulo_ids:
        importes, ajustes = legados[articulo_id]
        _, totales = _reconstruir_movimientos(
            movimientos_por_articulo[articulo_id], importes, ajustes, compensaciones[articulo_id],
            originales, cierres.get(articulo_id),
        )
        saldos[articulo_id] = (totales['saldo_final_unidades'], totales['saldo_final_costo'])
    return saldos


def _reconstruir_movimientos(movimientos, importes_previos, ajustes_previos, compensaciones, originales_por_reversion, cierre):
    fechas_legadas = {pk: fecha for pk, (_, fecha) in importes_previos.items()}
    for movimiento in movimientos:
        valor = getattr(movimiento, 'valoracion_nueva', None)
        movimiento.fecha = valor.fecha_efectiva if valor else (fechas_legadas.get(movimiento.pk) or movimiento.fecha)
    movimientos.sort(key=lambda fila: (fila.fecha, fila.pk))
    costos_por_movimiento = {}

    saldo_unidades = 0
    saldo_costo = Decimal('0.00')
    totales = {
        'total_ingresos': 0,
        'total_costo_ingresos': Decimal('0.00'),
        'total_salidas': 0,
        'total_costo_salidas': Decimal('0.00'),
        'ajustes_legados': tuple(ajustes_previos),
    }

    for movimiento in movimientos:
        while ajustes_previos and ajustes_previos[0][0] <= movimiento.fecha:
            _, importe = ajustes_previos.popleft()
            saldo_costo += importe
        cantidad = movimiento.cantidad or 0
        cantidad_decimal = Decimal(cantidad)
        es_entrada = str(movimiento.tipo_movimiento).upper() in ('INGRESO', 'ENTRADA')
        es_salida = str(movimiento.tipo_movimiento).upper() == 'SALIDA'
        original_id = originales_por_reversion.get(movimiento.id)
        es_reversion = original_id is not None

        if es_reversion:
            costo_unitario = costos_por_movimiento.get(original_id, Decimal('0.00'))
        elif movimiento.fuente_factura_id:
            costo_unitario = Decimal(
                movimiento.fuente_factura.precio_unitario or 0
            )
        elif es_salida and saldo_unidades > 0:
            costo_unitario = saldo_costo / Decimal(saldo_unidades)
        else:
            costo_unitario = Decimal('0.00')

        costo_unitario = costo_unitario.quantize(Decimal('0.01'))
        costo_total = (cantidad_decimal * costo_unitario).quantize(Decimal('0.01'))
        valor_nuevo = getattr(movimiento, 'valoracion_nueva', None)
        importe_previo = importes_previos.get(movimiento.pk, (None, None))[0]
        if valor_nuevo or importe_previo is not None:
            costo_total = valor_nuevo.importe if valor_nuevo else importe_previo
            costo_unitario = moneda(costo_total / cantidad_decimal) if cantidad else CERO
        costos_por_movimiento[movimiento.id] = costo_unitario

        movimiento.es_entrada = es_entrada
        movimiento.es_salida = es_salida
        movimiento.es_reversion = es_reversion or movimiento.estado == 'reversion'
        movimiento.esta_revertido = movimiento.estado == 'revertido'
        movimiento.precio_unitario = costo_unitario
        movimiento.precio_total = costo_total
        movimiento.sin_costo = costo_unitario == 0 and cantidad > 0
        movimiento.entrada_cantidad = cantidad if es_entrada else 0
        movimiento.entrada_costo_total = costo_total if es_entrada else Decimal('0.00')
        movimiento.salida_cantidad = cantidad if es_salida else 0
        movimiento.salida_costo_total = costo_total if es_salida else Decimal('0.00')

        if es_entrada:
            saldo_unidades += cantidad
            saldo_costo += costo_total
            totales['total_ingresos'] += cantidad
            totales['total_costo_ingresos'] += costo_total
        elif es_salida:
            saldo_unidades -= cantidad
            saldo_costo -= costo_total
            totales['total_salidas'] += cantidad
            totales['total_costo_salidas'] += costo_total

        compensacion = compensaciones.get(movimiento.pk, CERO)
        saldo_costo += compensacion
        ajuste_periodo = compensacion
        if cierre and cierre.reversion.movimiento_reversion_id == movimiento.pk:
            saldo_costo += cierre.importe
            ajuste_periodo += cierre.importe
        movimiento.ajuste_valoracion = ajuste_periodo

        saldo_costo = saldo_costo.quantize(Decimal('0.01'))
        movimiento.saldo_calculado = saldo_unidades
        movimiento.saldo_costo_total = saldo_costo
        movimiento.precio_unitario_saldo = (
            (saldo_costo / Decimal(saldo_unidades)).quantize(Decimal('0.01'))
            if saldo_unidades > 0
            else Decimal('0.00')
        )

    if ajustes_previos:
        pendiente = sum((importe for _, importe in ajustes_previos), CERO)
        saldo_costo += pendiente
    if movimientos and ajustes_previos:
        movimientos[-1].saldo_costo_total = saldo_costo
        movimientos[-1].precio_unitario_saldo = moneda(saldo_costo / saldo_unidades) if saldo_unidades else CERO
    totales['saldo_final_unidades'] = saldo_unidades
    totales['saldo_final_costo'] = saldo_costo
    return movimientos, totales



def saldo_verificado(articulo, *, delta_fisico=0):
    filas, totales = reconstruir(articulo)
    unidades = totales['saldo_final_unidades']
    valor = totales['saldo_final_costo']
    if unidades < 0 or existencia_general_articulo(articulo) + delta_fisico != unidades:
        raise ValidationError('La existencia física difiere del Kardex. El movimiento requiere revisión.')
    if valor < 0 or (unidades == 0 and valor != 0):
        raise ValidationError('El saldo monetario previo requiere revisión antes de registrar movimientos.')
    return filas, unidades, valor


def importe_salida(unidades, valor, cantidad):
    if not 0 < cantidad <= unidades:
        raise ValidationError('No hay existencia física suficiente para despachar.')
    if cantidad == unidades:
        return valor
    with localcontext() as contexto:
        contexto.prec = 40
        return moneda(valor * cantidad / unidades)


def registrar_importe(movimiento, importe, fecha=None):
    if importe < 0:
        raise ValidationError('El importe documentado del movimiento no puede ser negativo.')
    return ValorMovimientoInventario.objects.create(
        movimiento=movimiento, importe=importe, fecha_efectiva=fecha or movimiento.fecha,
    )


def preparar_reversion(movimiento):
    from .disponibilidad import resumen_global_articulo

    filas, unidades, saldo = saldo_verificado(movimiento.articulo)
    original = next((fila for fila in filas if fila.pk == movimiento.pk), None)
    if original is None or original.precio_total < 0:
        raise ValidationError('El movimiento original carece de una valoración confirmada.')
    if original.es_salida:
        return original.precio_total, CERO
    if not original.es_entrada or original.cantidad > unidades:
        raise ValidationError('La existencia actual del artículo no es suficiente.')
    stock = resumen_global_articulo(movimiento.articulo)
    if stock['disponible_para_division'] < original.cantidad:
        raise ValidationError('La reversión afectaría existencias comprometidas o sin trazabilidad.')
    detalle = original.fuente_factura
    if detalle and detalle.asignaciones_division.exists():
        raise ValidationError('La distribución del ingreso por 1H requiere revisión antes de revertir.')
    trazado = (
        movimiento.articulo.requiere_inventario_individual or movimiento.articulo.requiere_vencimiento
        or detalle and (detalle.fecha_vencimiento or detalle.folio_inventario
                        or detalle.nomenclatura or detalle.inventarios.exists())
    )
    if trazado and any(f.es_salida and not f.esta_revertido
                       and (f.fecha, f.pk) > (original.fecha, original.pk) for f in filas):
        raise ValidationError('La disponibilidad del lote o unidad original requiere revisión.')
    restante = saldo - original.precio_total
    if unidades == original.cantidad:
        return original.precio_total, restante
    if restante < 0:
        raise ValidationError('La reversión dejaría un saldo monetario negativo.')
    return original.precio_total, CERO


def cerrar_reversion(reversion, residuo):
    _, totales = reconstruir(reversion.articulo)
    fisico = existencia_general_articulo(reversion.articulo)
    if fisico != totales['saldo_final_unidades']:
        raise ValidationError('Las unidades de la reversión requieren revisión.')
    if residuo:
        if fisico != 0 or totales['saldo_final_costo'] != residuo:
            raise ValidationError('El residuo no corresponde al cierre de la reversión.')
        CompensacionInventario.objects.create(
            reversion=reversion, usuario=reversion.realizado_por, motivo=reversion.justificacion,
            saldo_anterior=residuo, importe=-residuo, saldo_posterior=CERO,
        )
