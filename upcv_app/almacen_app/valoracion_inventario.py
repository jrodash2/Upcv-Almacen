"""Valoración en centavos, con reconstrucción del criterio histórico de Kardex."""
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from types import SimpleNamespace

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q

from .models import (
    AjusteValoracion, Articulo, ConciliacionValoracion, DecisionConciliacion,
    Kardex, ReversionMovimiento, existencia_general_articulo,
)

CERO = Decimal('0.00')
CENTAVO = Decimal('0.01')


def moneda(valor):
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_EVEN)


def promedio(valor, cantidad):
    with localcontext() as contexto:
        contexto.prec = 38
        return valor / Decimal(cantidad) if cantidad > 0 else CERO


def valor_salida(valor, existencia, cantidad):
    with localcontext() as contexto:
        contexto.prec = 38
        return valor if existencia == cantidad else moneda(promedio(valor, existencia) * cantidad)


def movimientos_confirmados(articulo_id):
    return Kardex.objects.filter(articulo_id=articulo_id).exclude(estado='borrador_anulado').exclude(
        Q(tipo_movimiento='INGRESO', fuente_factura__isnull=False)
        & ~Q(fuente_factura__form1h__estado='confirmado') & ~Q(estado='reversion')
    )


def reconstruir(articulo_id):
    movimientos = list(movimientos_confirmados(articulo_id).select_related(
        'fuente_factura', 'fuente_asignacion__destino',
        'fuente_despacho__requerimiento__departamento',
        'movimiento_revertido__fuente_asignacion__destino',
        'movimiento_revertido__fuente_despacho__requerimiento__departamento',
    ))
    reversiones = list(ReversionMovimiento.objects.filter(articulo_id=articulo_id).values_list(
        'movimiento_reversion_id', 'movimiento_original_id',
    ))
    originales = dict(reversiones)
    pares = {original: inverso for inverso, original in reversiones}
    reversion_incompleta = costo_documental = False
    ajustes = AjusteValoracion.objects.filter(conciliacion__articulo_id=articulo_id)
    filas = sorted(
        [(mov.fecha_valoracion or mov.fecha, 0, mov.pk, mov) for mov in movimientos]
        + [(ajuste.fecha, 1, ajuste.pk, ajuste) for ajuste in ajustes]
    )
    importes = {}
    resultado = []
    unidades = 0
    saldo = CERO
    totales = dict(total_ingresos=0, total_salidas=0, total_costo_ingresos=CERO,
                   total_costo_salidas=CERO, total_ajustes=CERO)

    for fecha, es_ajuste, pk, registro in filas:
        if es_ajuste:
            saldo += registro.importe
            totales['total_ajustes'] += registro.importe
            fila = SimpleNamespace(
                fecha=fecha, numero_kardex=f'Ajuste {pk}', observacion=registro.documento,
                tipo_movimiento='AJUSTE', cantidad=0, es_ajuste=True, importe_ajuste=registro.importe,
                es_entrada=False, es_salida=False, es_reversion=False, esta_revertido=False,
                entrada_cantidad=0, salida_cantidad=0, entrada_costo_total=CERO, salida_costo_total=CERO,
                precio_total=registro.importe, precio_unitario=CERO, sin_costo=False,
            )
        else:
            fila = registro
            fila.fecha = fecha
            entrada = fila.tipo_movimiento in ('INGRESO', 'ENTRADA')
            salida = fila.tipo_movimiento in ('SALIDA', 'EGRESO')
            original_id = originales.get(pk)
            if fila.valor_movimiento is not None:
                original_id = fila.movimiento_revertido_id or original_id
            if fila.valor_movimiento is not None:
                importe = fila.valor_movimiento
                unitario = promedio(importe, fila.cantidad)
            else:
                # Los importes históricos siguen el redondeo unitario anterior.
                if original_id:
                    unitario = importes.get(original_id, (CERO, CERO))[0]
                elif fila.fuente_factura_id:
                    unitario = fila.fuente_factura.precio_unitario
                elif salida:
                    unitario = moneda(promedio(saldo, unidades))
                else:
                    unitario = CERO
                importe = moneda(unitario * fila.cantidad)
            if fila.estado == 'reversion':
                reversion_incompleta |= (
                    not original_id or originales.get(pk) != original_id
                    or (fila.movimiento_revertido_id and fila.movimiento_revertido_id != original_id)
                    or original_id not in importes or importes[original_id][1] != importe
                )
            if fila.estado == 'revertido':
                reversion_incompleta |= not pares.get(pk)
            if entrada and fila.fuente_factura_id and fila.valor_movimiento is not None:
                costo_documental |= (
                    fila.cantidad != fila.fuente_factura.cantidad
                    or importe != moneda(fila.fuente_factura.precio_unitario * fila.cantidad)
                )
            importes[pk] = (moneda(unitario), importe)
            fila.es_entrada = entrada
            fila.es_salida = salida
            fila.es_ajuste = False
            fila.importe_ajuste = CERO
            fila.es_reversion = bool(original_id) or fila.estado == 'reversion'
            fila.esta_revertido = fila.estado == 'revertido'
            fila.precio_unitario = moneda(unitario)
            fila.precio_total = importe
            fila.sin_costo = importe == 0 and fila.cantidad > 0
            fila.entrada_cantidad = fila.cantidad if entrada else 0
            fila.salida_cantidad = fila.cantidad if salida else 0
            fila.entrada_costo_total = importe if entrada else CERO
            fila.salida_costo_total = importe if salida else CERO
            unidades += fila.entrada_cantidad - fila.salida_cantidad
            saldo += fila.entrada_costo_total - fila.salida_costo_total
            totales['total_ingresos'] += fila.entrada_cantidad
            totales['total_salidas'] += fila.salida_cantidad
            totales['total_costo_ingresos'] += fila.entrada_costo_total
            totales['total_costo_salidas'] += fila.salida_costo_total

        fila.saldo_calculado = unidades
        fila.saldo_costo_total = saldo
        fila.precio_unitario_saldo = moneda(promedio(saldo, unidades))
        resultado.append(fila)

    diferencia = tipo_diferencia(unidades, saldo)
    if not diferencia and reversion_incompleta:
        diferencia = 'reversion_incompleta'
    if not diferencia and costo_documental:
        diferencia = 'costo_documental'
    totales.update(saldo_final_unidades=unidades, saldo_final_costo=saldo, diferencia=diferencia)
    return resultado, totales


def tipo_diferencia(cantidad, valor):
    if cantidad < 0:
        return 'fisico_negativo'
    if cantidad == 0 and valor != 0:
        return 'residuo'
    if cantidad > 0 and valor < 0:
        return 'valor_negativo'
    if cantidad > 0 and valor == 0:
        return 'sin_valor'
    return ''


def validar_reapertura(totales):
    if totales['saldo_final_unidades'] == 0 and totales['saldo_final_costo'] != 0:
        raise ValidationError('Concilie el saldo monetario pendiente antes de reabrir la existencia.')


def valorar_nuevo_movimiento(movimiento):
    es_ingreso = movimiento.tipo_movimiento == 'INGRESO'
    if es_ingreso and movimiento.fuente_factura_id and not movimiento.movimiento_revertido_id:
        importe = moneda(movimiento.fuente_factura.precio_unitario * movimiento.cantidad)
        if importe < 0:
            raise ValidationError('El ingreso no puede tener un valor documental negativo.')
        if movimiento._state.adding and movimiento.fuente_factura.form1h.estado == 'confirmado':
            validar_reapertura(reconstruir(movimiento.articulo_id)[1])
        return importe
    filas, totales = reconstruir(movimiento.articulo_id)
    if es_ingreso:
        validar_reapertura(totales)
        if not movimiento.movimiento_revertido_id:
            return CERO
    cantidad = totales['saldo_final_unidades']
    valor = totales['saldo_final_costo']
    if movimiento.movimiento_revertido_id:
        original = next((fila for fila in filas if not fila.es_ajuste
                         and fila.pk == movimiento.movimiento_revertido_id), None)
        if (original is None or original.cantidad != movimiento.cantidad
                or original.tipo_movimiento == movimiento.tipo_movimiento):
            raise ValidationError('El movimiento original no tiene una valoración confirmada.')
        importe = original.precio_total
        if not es_ingreso:
            from .disponibilidad import resumen_global_articulo

            estado_stock = resumen_global_articulo(movimiento.articulo)
            if estado_stock['disponible_para_division'] < movimiento.cantidad:
                raise ValidationError('La reversión afectaría unidades comprometidas o sin trazabilidad verificable.')
            if original.fuente_factura_id and original.fuente_factura.asignaciones_division.exists():
                raise ValidationError('El ingreso está vinculado a una distribución por documento. Requiere revisión administrativa.')
            posteriores = any(
                fila.es_salida and not fila.es_reversion and not fila.esta_revertido
                and (fila.fecha, fila.pk) > (original.fecha, original.pk) for fila in filas
            )
            if (posteriores or movimiento.cantidad > cantidad or importe < 0 or importe > valor
                    or (movimiento.cantidad == cantidad and importe != valor)):
                raise ValidationError(
                    'El ingreso requiere revisión documental y de valoración antes de revertirse.'
                )
        elif importe < 0 or valor + importe < 0:
            raise ValidationError('La restitución dejaría una valoración monetaria inválida.')
        return importe
    if movimiento.fuente_factura_id:
        importe = moneda(movimiento.fuente_factura.precio_unitario * movimiento.cantidad)
        if (movimiento.cantidad > cantidad or importe < 0 or importe > valor
                or (movimiento.cantidad == cantidad and importe != valor)):
            raise ValidationError('El costo identificado del lote requiere revisión.')
        return importe
    if movimiento.cantidad > cantidad or valor < 0:
        raise ValidationError('Existencia física o monetaria insuficiente para el despacho.')
    return valor_salida(valor, cantidad, movimiento.cantidad)


def diagnosticar(articulo_id, totales):
    fisico = existencia_general_articulo(articulo_id)
    tipo = totales['diferencia']
    if fisico != totales['saldo_final_unidades']:
        return 'fisico_distinto', fisico
    return tipo, fisico


def kardex_para_reporte(articulo_id):
    filas, totales = reconstruir(articulo_id)
    totales['diferencia'], totales['existencia_fisica'] = diagnosticar(articulo_id, totales)
    return filas, totales


@transaction.atomic
def registrar_diferencia(articulo_id):
    Articulo.objects.select_for_update().get(pk=articulo_id)
    filas, totales = reconstruir(articulo_id)
    tipo, fisico = diagnosticar(articulo_id, totales)
    if not tipo:
        return None
    cantidad = totales['saldo_final_unidades']
    valor = totales['saldo_final_costo']
    ultimo = next((fila for fila in reversed(filas) if not fila.es_ajuste), None)
    incidencia, _ = ConciliacionValoracion.objects.get_or_create(
        articulo_id=articulo_id, tipo=tipo,
        clave=f'{ultimo.pk if ultimo else 0}:{cantidad}:{fisico}:{valor}',
        defaults=dict(movimiento=ultimo, cantidad=fisico, cantidad_kardex=cantidad, valor_calculado=valor,
                      valor_esperado=CERO if tipo == 'residuo' else None,
                      costo_promedio=moneda(promedio(valor, cantidad))),
    )
    return incidencia


TIPOS_AJUSTABLES = ('residuo', 'valor_negativo', 'sin_valor')


def validar_autorizacion(usuario, justificacion, documento):
    if not usuario.is_authenticated or not usuario.groups.filter(name='Administrador').exists():
        raise PermissionDenied
    if not justificacion.strip() or not documento.strip() or len(documento.strip()) > 150:
        raise ValidationError('Ingrese una justificación y un documento de respaldo válido.')


@transaction.atomic
def registrar_decision(incidencia_id, usuario, estado, justificacion, documento):
    validar_autorizacion(usuario, justificacion, documento)
    incidencia = ConciliacionValoracion.objects.select_for_update().get(pk=incidencia_id)
    transiciones = {
        'detectada': ('revision', 'rechazada'),
        'revision': ('rechazada',),
        'rechazada': ('revision',),
    }
    if estado not in transiciones.get(incidencia.estado, ()):
        raise ValidationError('La transición de estado no está disponible.')
    DecisionConciliacion.objects.create(
        conciliacion=incidencia, estado=estado, usuario=usuario,
        justificacion=justificacion.strip(), documento=documento.strip(),
    )
    incidencia.estado = estado
    incidencia.save(update_fields=['estado'])


@transaction.atomic
def autorizar_ajuste(incidencia_id, usuario, justificacion, documento, valor_documentado=None):
    validar_autorizacion(usuario, justificacion, documento)
    articulo_id = ConciliacionValoracion.objects.values_list('articulo_id', flat=True).get(pk=incidencia_id)
    Articulo.objects.select_for_update().get(pk=articulo_id)
    incidencia = ConciliacionValoracion.objects.select_for_update().get(pk=incidencia_id)
    if incidencia.estado not in ('detectada', 'revision'):
        raise ValidationError('La conciliación ya fue resuelta.')
    vigente = registrar_diferencia(articulo_id)
    if vigente != incidencia or incidencia.tipo not in TIPOS_AJUSTABLES:
        raise ValidationError('El ajuste requiere una diferencia monetaria vigente y un saldo físico consistente.')
    if incidencia.tipo == 'residuo':
        if valor_documentado not in (None, CERO):
            raise ValidationError('El valor de cierre debe ser cero cuando no hay existencias.')
        posterior = CERO
    else:
        if (not isinstance(valor_documentado, Decimal) or not valor_documentado.is_finite()
                or valor_documentado <= 0 or valor_documentado >= Decimal('1e26')
                or valor_documentado != moneda(valor_documentado)):
            raise ValidationError('Ingrese el valor positivo documentado de las existencias, con hasta dos decimales.')
        posterior = valor_documentado
    ajuste = AjusteValoracion.objects.create(
        conciliacion=incidencia, anterior=incidencia.valor_calculado, posterior=posterior,
        importe=posterior - incidencia.valor_calculado, autorizado_por=usuario,
        justificacion=justificacion.strip(), documento=documento.strip(),
    )
    incidencia.estado = 'conciliada'
    incidencia.save(update_fields=['estado'])
    return ajuste
