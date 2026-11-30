# signals.py

from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError, Sum
from .valoracion_inventario import importe_salida, registrar_importe, saldo_verificado
from .views import enviar_correo_asignacion

from .models import Articulo, form1h, DetalleFactura, AsignacionDetalleFactura, Kardex, User, Perfil, UsuarioDepartamento, DetalleRequerimiento
import logging
from django.core.mail import send_mail


# Logger para errores
logger = logging.getLogger(__name__)

@receiver(post_save, sender=DetalleFactura)
def crear_kardex_ingreso(sender, instance, created, **kwargs):
    """
    Crea un movimiento de ingreso en el Kardex cuando se guarda un DetalleFactura.
    """
    if created and not kwargs.get('raw'):
        movimiento = Kardex.objects.create(
            articulo=instance.articulo,
            tipo_movimiento='INGRESO',
            cantidad=instance.cantidad,
            observacion=f'Ingreso desde Form 1H {instance.form1h.numero_serie_completo}',
            fuente_factura=instance
        )

        if instance.form1h.estado == 'confirmado':
            registrar_importe(movimiento, instance.precio_total)


@receiver(pre_delete, sender=DetalleFactura)
def retirar_detalle_borrador(sender, instance, **kwargs):
    documento = form1h.objects.select_for_update().get(pk=instance.form1h_id)
    if documento.estado == 'confirmado':
        raise ProtectedError('Un ingreso confirmado debe conservar su documento.', [instance])
    Articulo.objects.select_for_update().get(pk=instance.articulo_id)
    Kardex.objects.filter(fuente_factura=instance, estado='activo').update(estado='borrador_anulado')


@receiver(post_save, sender=DetalleRequerimiento)
def crear_kardex_salida_despacho(sender, instance, raw=False, **kwargs):
    if raw or instance.estado not in ('parcial', 'despachado') or not instance.cantidad_despachada:
        return
    registrado = Kardex.objects.filter(fuente_despacho=instance, tipo_movimiento='SALIDA').aggregate(
        cantidad=Sum('cantidad'),
    )['cantidad'] or 0
    delta = instance.cantidad_despachada - registrado
    if delta < 0:
        raise ValidationError('La cantidad despachada no puede reducirse.')
    if not delta:
        return
    anterior = instance._despacho_anterior
    if anterior != registrado:
        raise ValidationError('El despacho previo no coincide con su Kardex. Requiere revisión.')
    _, unidades, valor = saldo_verificado(instance.articulo, delta_fisico=delta)
    total = importe_salida(unidades, valor, delta)
    movimiento = Kardex.objects.create(
        articulo=instance.articulo, tipo_movimiento='SALIDA', cantidad=delta,
        observacion=f'Requerimiento #{instance.requerimiento_id} para {instance.requerimiento.departamento.nombre}',
        fuente_despacho=instance, valor_despacho_acumulado=instance.cantidad_despachada,
    )
    registrar_importe(movimiento, total)


@receiver(post_save, sender=User)
def crear_perfil_usuario(sender, instance, created, **kwargs):
    if created and not hasattr(instance, 'perfil'):
        Perfil.objects.create(usuario=instance)
        
        
import logging
from django.core.mail import send_mail

logger = logging.getLogger(__name__)

@receiver(post_save, sender=AsignacionDetalleFactura)
def notificar_asignacion(sender, instance, created, **kwargs):
    if created:
        # Verifica si la señal fue activada
        logger.info(f"Señal activada para AsignacionDetalleFactura con ID: {instance.id}")
        
        articulo = instance.articulo
        departamento = instance.destino
        vinculo = UsuarioDepartamento.objects.select_related('usuario').filter(departamento=departamento).first()
        usuario = vinculo.usuario if vinculo else None

        if usuario and usuario.email:
            # Asegúrate de que el correo está siendo enviado
            logger.info(f"Enviando correo a {usuario.email} sobre la asignación del artículo {articulo.nombre}")
            enviar_correo_asignacion(articulo, departamento, usuario)
        else:
            logger.error(f"No se encontró un usuario o un correo electrónico para el artículo {articulo.nombre}")
        