"""Datos de presentación del Kardex y cortes de hoja, sin cambiar la valoración."""
from decimal import Decimal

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
