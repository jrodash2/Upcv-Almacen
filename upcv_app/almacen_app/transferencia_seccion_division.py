from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from .disponibilidad import bloquear_departamento, fuentes_departamento, resumen_global_articulo
from .formatos_cantidades import cantidad_formato
from .models import (
    Articulo, AsignacionDetalleFactura, DivisionAlmacen, DivisionArticulo,
    TransferenciaSeccionDivision,
)


@transaction.atomic
def transferir_seccion_a_division(*, articulo, asignacion_id, division_id, cantidad, motivo, usuario, operacion):
    if not usuario.is_authenticated or not usuario.is_active or not (
        usuario.is_superuser or usuario.groups.filter(name__in=('Administrador', 'Almacen')).exists()
    ):
        raise PermissionDenied('Solo Inventario puede transferir suministros a una división.')

    origen = AsignacionDetalleFactura.objects.select_related('destino').filter(
        pk=asignacion_id, articulo=articulo,
    ).first()
    if origen is None:
        raise ValidationError('Seleccione una asignación directa de este artículo.')
    if cantidad <= 0 or not motivo.strip():
        raise ValidationError('Indique una cantidad positiva y el motivo de la transferencia.')

    # El despacho y la liberación también comienzan por el artículo.
    Articulo.objects.select_for_update().get(pk=articulo.pk)
    bloquear_departamento(origen.destino)
    datos = {
        'articulo': articulo, 'asignacion_origen': origen, 'seccion_origen': origen.destino,
        'division_destino_id': division_id, 'cantidad': cantidad, 'motivo': motivo.strip(),
        'usuario': usuario,
    }

    def verificar_reintento(registro):
        for campo, valor in datos.items():
            if getattr(registro, campo) != valor:
                raise ValidationError('El identificador ya corresponde a otra transferencia.')
        return registro, False

    previa = TransferenciaSeccionDivision.objects.filter(operacion=operacion).first()
    if previa is not None:
        return verificar_reintento(previa)

    division = DivisionAlmacen.objects.select_for_update().filter(pk=division_id, activa=True).first()
    if division is None:
        raise ValidationError('Seleccione una división de destino activa.')
    destino = DivisionArticulo.objects.select_for_update().filter(division=division, articulo=articulo).first()
    if destino is not None and not destino.activo:
        raise ValidationError('El artículo está desactivado en la división de destino. Revise esa asignación.')

    fuente = next((fila for fila in fuentes_departamento(origen.destino)
                   if fila['fuente'] == f'D:{origen.pk}'), None)
    if fuente is None or fuente['requiere_revision']:
        raise ValidationError('La asignación de origen requiere revisión antes de transferir.')
    if cantidad > fuente['disponible']:
        disponible = cantidad_formato(fuente['disponible'])
        raise ValidationError(f'Quedan {disponible} unidades transferibles. Las reservas y los consumos se conservan.')

    antes = resumen_global_articulo(articulo)
    registro, creado = TransferenciaSeccionDivision.objects.get_or_create(operacion=operacion, defaults=datos)
    if not creado:
        return verificar_reintento(registro)

    if destino is None:
        destino = DivisionArticulo(division=division, articulo=articulo, asignado_por=usuario)
    destino.cantidad_asignada += cantidad
    destino.save()

    despues = resumen_global_articulo(articulo)
    if (despues['existencia_fisica'] != antes['existencia_fisica']
            or despues['comprometido_directo'] != antes['comprometido_directo'] - cantidad
            or despues['comprometido_divisiones'] != antes['comprometido_divisiones'] + cantidad
            or despues['reservado'] != antes['reservado']
            or despues['consumido'] != antes['consumido']):
        raise ValidationError('Los saldos requieren revisión. La transferencia no se registró.')
    return registro, True
