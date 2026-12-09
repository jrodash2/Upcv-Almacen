"""Operación de cierre única para la secuencia histórica del artículo 675."""
import hashlib
import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder
from django.db.models import Q
from django.db.models.functions import Coalesce

from .models import (
    Articulo, CierreHistorico675, CompensacionInventario, DetalleFactura, DetalleRequerimiento,
    Kardex, ReversionMovimiento, Serie, ValorMovimientoInventario, existencia_general_articulo, form1h,
)

CODIGO = '675'
RESIDUO = Decimal('411.60')
DOCUMENTO_POSTERIOR = 'F713580'
UNIDADES_POSTERIORES = 1200
PRECIO_POSTERIOR = Decimal('20.80')
IMPORTE_POSTERIOR = UNIDADES_POSTERIORES * PRECIO_POSTERIOR
LEGADO = ('almacen_app_ajustevaloracion', 'almacen_app_conciliacionvaloracion')
MIGRACIONES_LEGADAS = {
    '0062_valoracion_inventario', '0063_estado_borrador_kardex', '0064_despachos_valorizados',
    '0065_evidencia_conciliacion', '0066_decisiones_conciliacion',
}
SECUENCIA = (
    ('INGRESO', 620, '18600.00', 'F713539'),
    ('SALIDA', 620, '18600.00', 867),
    ('INGRESO', 1200, '24960.00', 'F713546'),
    ('INGRESO', 60, '1680.00', 'F713559'),
    ('SALIDA', 60, '1268.40', 884),
    ('SALIDA', 1200, '24960.00', None),
)


def estado_esquema():
    aplicadas = sorted(
        nombre for app, nombre in MigrationRecorder(connection).applied_migrations()
        if app == 'almacen_app' and nombre in MIGRACIONES_LEGADAS
    )
    tablas = set(connection.introspection.table_names())
    return aplicadas, tablas


def ajustes_anteriores(articulo_id, tablas):
    if not set(LEGADO).issubset(tablas):
        return []
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT a.id, a.importe, a.posterior, a.documento, a.autorizado_por_id, a.fecha
               FROM almacen_app_ajustevaloracion a
               JOIN almacen_app_conciliacionvaloracion c ON c.id = a.conciliacion_id
               WHERE c.articulo_id = %s ORDER BY a.id""", [articulo_id],
        )
        return cursor.fetchall()


def _importes_guardados(articulo_id):
    with connection.cursor() as cursor:
        columnas = connection.introspection.get_table_description(cursor, Kardex._meta.db_table)
        if 'valor_movimiento' not in {columna.name for columna in columnas}:
            return {}
        cursor.execute(
            'SELECT id, valor_movimiento FROM almacen_app_kardex WHERE articulo_id = %s',
            [articulo_id],
        )
        return dict(cursor.fetchall())


def _referencia(fila):
    if fila.fuente_factura_id:
        factura = fila.fuente_factura.form1h
        serie = factura.numero_serie_completo if factura.numero_serie is not None else None
        return serie if serie in ('F713539', 'F713546', 'F713559') else factura.numero_factura
    if fila.fuente_despacho_id:
        return fila.fuente_despacho.requerimiento_id
    return None


def inspeccionar(articulo, tablas):
    from .views import _procesar_movimientos_kardex

    existente = CierreHistorico675.objects.filter(articulo=articulo).first()
    if existente:
        return {'existente': existente}
    legado = ajustes_anteriores(articulo.pk, tablas)
    if legado:
        return {'legado': legado}
    if CompensacionInventario.objects.filter(reversion__articulo=articulo).exists():
        return {'bloqueo': 'Ya existe una compensación de inventario para el artículo 675.'}

    filas, totales = _procesar_movimientos_kardex(articulo, incluir_cierre=False)
    fisico = existencia_general_articulo(articulo)
    unidades = totales['saldo_final_unidades']
    saldo = totales['saldo_final_costo']
    resultado = {'fisico': fisico, 'unidades': unidades, 'saldo': saldo}
    evidencia = [(f.tipo_movimiento, f.cantidad, str(f.precio_total), _referencia(f)) for f in filas]
    if tuple(evidencia[:len(SECUENCIA)]) != SECUENCIA:
        return {**resultado, 'bloqueo': 'La secuencia histórica o sus documentos difieren del caso reportado.'}

    historicas = filas[:len(SECUENCIA)]
    posteriores = filas[len(SECUENCIA):]
    original, inverso = historicas[2], historicas[-1]
    if inverso.saldo_calculado != 0 or inverso.saldo_costo_total != RESIDUO:
        return {**resultado, 'bloqueo': 'La reversión debe dejar 0 unidades y Q411.60 en el Kardex.'}
    if len(posteriores) > 1 or (posteriores and posteriores[0].tipo_movimiento != 'INGRESO'):
        return {**resultado, 'bloqueo': 'Hay movimientos posteriores distintos del único ingreso admitido F713580.'}
    if (Kardex.objects.filter(articulo=articulo).exclude(pk__in=[f.pk for f in filas])
            .alias(fecha_efectiva=Coalesce('valoracion_nueva__fecha_efectiva', 'fecha'))
            .filter(Q(fecha_efectiva__gt=inverso.fecha) | Q(fecha_efectiva=inverso.fecha, pk__gt=inverso.pk))
            .exists()):
        return {**resultado, 'bloqueo': 'Hay registros posteriores fuera del Kardex confirmado. Revise su evidencia.'}

    evidencia_posterior = None
    if posteriores:
        posterior = posteriores[0]
        detalle = posterior.fuente_factura
        factura = detalle.form1h if detalle else None
        if (not factura or factura.estado != 'confirmado' or factura.numero_serie != 713580
                or (factura.numero_serie_completo if factura.serie_id else factura.numero_factura)
                != DOCUMENTO_POSTERIOR or posterior.estado != 'activo'
                or posterior.es_reversion or posterior.movimiento_revertido_id
                or posterior.fuente_despacho_id or posterior.fuente_asignacion_id):
            return {**resultado, 'bloqueo': 'Falta evidencia de un ingreso activo del 1H confirmado F713580.'}
        if (posterior.cantidad != UNIDADES_POSTERIORES or posterior.precio_unitario != PRECIO_POSTERIOR
                or posterior.precio_total != IMPORTE_POSTERIOR or detalle.precio_unitario != PRECIO_POSTERIOR):
            return {**resultado, 'bloqueo': 'F713580 debe acreditar 1,200 unidades a Q20.80 por Q24,960.00.'}
        evidencia_posterior = (
            detalle.pk, detalle.articulo_id, detalle.cantidad, detalle.precio_unitario, detalle.precio_total,
            factura.pk, factura.estado, factura.serie_id, factura.numero_serie, factura.numero_serie_completo,
            factura.numero_factura, factura.fecha_factura, factura.fecha_ingreso, factura.fecha_actualizacion,
            posterior.numero_kardex, posterior.observacion,
        )
    if fisico != unidades:
        return {**resultado, 'bloqueo': 'La existencia actual del sistema no coincide con las unidades del Kardex.'}

    for fila in filas:
        if fila.fuente_factura_id and (
            fila.fuente_factura.articulo_id != articulo.pk
            or fila.fuente_factura.cantidad != fila.cantidad
            or fila.fuente_factura.precio_total != fila.precio_total
        ):
            return {**resultado, 'bloqueo': 'El importe o las unidades del ingreso difieren de la factura.'}
        if fila.fuente_despacho_id and (
            fila.fuente_despacho.articulo_id != articulo.pk
            or fila.fuente_despacho.cantidad_despachada != fila.cantidad
        ):
            return {**resultado, 'bloqueo': 'El artículo o las unidades difieren del detalle despachado.'}

    reversion = ReversionMovimiento.objects.filter(
        articulo=articulo, movimiento_original=original, movimiento_reversion=inverso,
        tipo_reversion='INGRESO', cantidad=1200,
    ).first()
    if (not reversion or not reversion.justificacion.strip()
            or original.estado != 'revertido' or inverso.estado != 'reversion'
            or inverso.movimiento_revertido_id not in (None, original.pk)):
        return {**resultado, 'bloqueo': 'Falta una reversión verificable con justificación.'}

    guardados = _importes_guardados(articulo.pk)
    if any(guardados.get(f.pk) not in (None, f.precio_total) for f in filas):
        return {**resultado, 'bloqueo': 'Hay importes persistidos que difieren de la reconstrucción histórica.'}

    aplicadas = estado_esquema()[0]
    if (aplicadas or set(LEGADO).intersection(tablas)) and (
        len(aplicadas) != 5 or not set(LEGADO).issubset(tablas)
    ):
        return {**resultado, 'bloqueo': 'El esquema de valoración previo está incompleto.'}

    evidencia_legada = None
    if aplicadas:
        filas_reporte, _ = _procesar_movimientos_kardex(articulo)
        if [f.pk for f in filas_reporte] != [f.pk for f in filas]:
            return {**resultado, 'bloqueo': 'Las fechas de valoración previas alteran el orden del Kardex.'}
        evidencia_legada = [f.fecha.isoformat() for f in filas_reporte]

    huella = hashlib.sha256(json.dumps([
        articulo.pk, [(f.pk, f.fecha.isoformat(), f.estado, f.precio_unitario, f.numero_kardex,
                       f.fuente_factura_id, f.fuente_despacho_id, f.movimiento_revertido_id,
                       guardados.get(f.pk)) for f in filas], evidencia,
        reversion.pk, reversion.justificacion, reversion.documento_referencia,
        evidencia_posterior, evidencia_legada, fisico,
    ], default=str, ensure_ascii=False).encode()).hexdigest()
    return {
        **resultado, 'huella': huella, 'reversion': reversion,
        'saldo_reversion': inverso.saldo_costo_total, 'saldo_proyectado': saldo - RESIDUO,
        'documento_posterior': DOCUMENTO_POSTERIOR if posteriores else None,
    }


@transaction.atomic
def ejecutar(usuario, documento, justificacion, huella, fisico_verificado, *, conteo_fisico=0):
    if connection.vendor != 'postgresql':
        raise ValidationError('La ejecución requiere PostgreSQL.')
    if not fisico_verificado or not documento.strip() or len(documento.strip()) > 150 or not justificacion.strip():
        raise ValidationError('Confirme el conteo físico actual e indique respaldo y justificación.')
    administrador = User.objects.filter(
        pk=usuario.pk, is_active=True, groups__name='Administrador',
    ).first()
    if not administrador:
        raise ValidationError('Indique una cuenta activa del grupo Administrador.')

    _, tablas = estado_esquema()
    # El código anterior también tiene escritores que no bloquean el artículo.
    fuentes = [modelo._meta.db_table for modelo in (
        Kardex, DetalleFactura, DetalleRequerimiento, form1h, Serie, ReversionMovimiento,
        ValorMovimientoInventario, CompensacionInventario,
    )] + [tabla for tabla in LEGADO if tabla in tablas]
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '5s'")
        cursor.execute('LOCK TABLE ' + ', '.join(map(connection.ops.quote_name, fuentes)) + ' IN SHARE MODE')
    articulo = Articulo.objects.select_for_update().get(codigo=CODIGO)
    resultado = inspeccionar(articulo, tablas)
    if any(clave in resultado for clave in ('existente', 'legado')):
        return resultado
    if 'bloqueo' in resultado:
        raise ValidationError(resultado['bloqueo'])
    if resultado['huella'] != huella:
        raise ValidationError('La evidencia cambió desde la simulación. Genere una huella nueva.')
    if conteo_fisico != resultado['fisico']:
        raise ValidationError(f"El conteo físico confirmado debe ser de {resultado['fisico']:,} unidades.")
    cierre = CierreHistorico675.objects.create(
        articulo=articulo, reversion=resultado['reversion'], usuario=administrador,
        documento=documento.strip(), justificacion=justificacion.strip(), huella=huella,
        saldo_anterior=RESIDUO, importe=-RESIDUO, saldo_posterior=Decimal('0.00'),
    )
    return {'creado': cierre}
