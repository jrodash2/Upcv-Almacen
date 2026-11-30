"""Operación de cierre única para la secuencia histórica del artículo 675."""
import hashlib
import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder

from .models import (
    Articulo, CierreHistorico675, DetalleFactura, DetalleRequerimiento,
    Kardex, ReversionMovimiento, Serie, existencia_general_articulo, form1h,
)

CODIGO = '675'
RESIDUO = Decimal('411.60')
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

    filas, totales = _procesar_movimientos_kardex(articulo, incluir_cierre=False)
    fisico = existencia_general_articulo(articulo)
    unidades = totales['saldo_final_unidades']
    saldo = totales['saldo_final_costo']
    resultado = {'fisico': fisico, 'unidades': unidades, 'saldo': saldo}
    if fisico != 0 or unidades != 0 or saldo != RESIDUO:
        return {**resultado, 'bloqueo': 'Los saldos no coinciden con el caso aprobado.'}

    evidencia = [(f.tipo_movimiento, f.cantidad, str(f.precio_total), _referencia(f)) for f in filas]
    if tuple(evidencia) != SECUENCIA:
        return {**resultado, 'bloqueo': 'La secuencia histórica o sus documentos difieren del caso reportado.'}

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

    original, inverso = filas[2], filas[-1]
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

    huella = hashlib.sha256(json.dumps([
        articulo.pk, [(f.pk, f.fecha.isoformat(), f.estado, f.precio_unitario)
                      for f in filas], evidencia,
        reversion.pk, reversion.justificacion, reversion.documento_referencia,
    ], default=str, ensure_ascii=False).encode()).hexdigest()
    return {**resultado, 'huella': huella, 'reversion': reversion}


@transaction.atomic
def ejecutar(usuario, documento, justificacion, huella, fisico_verificado):
    if connection.vendor != 'postgresql':
        raise ValidationError('La ejecución requiere PostgreSQL.')
    if not fisico_verificado or not documento.strip() or len(documento.strip()) > 150 or not justificacion.strip():
        raise ValidationError('Confirme el conteo físico de cero unidades e indique respaldo y justificación.')
    administrador = User.objects.filter(
        pk=usuario.pk, is_active=True, groups__name='Administrador',
    ).first()
    if not administrador:
        raise ValidationError('Indique una cuenta activa del grupo Administrador.')

    _, tablas = estado_esquema()
    # El código anterior también tiene escritores que no bloquean el artículo.
    fuentes = [modelo._meta.db_table for modelo in (
        Kardex, DetalleFactura, DetalleRequerimiento, form1h, Serie, ReversionMovimiento,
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
    cierre = CierreHistorico675.objects.create(
        articulo=articulo, reversion=resultado['reversion'], usuario=administrador,
        documento=documento.strip(), justificacion=justificacion.strip(), huella=huella,
        saldo_anterior=RESIDUO, importe=-RESIDUO, saldo_posterior=Decimal('0.00'),
    )
    return {'creado': cierre}
