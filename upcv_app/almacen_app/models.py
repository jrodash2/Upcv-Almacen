import uuid

from asyncio import open_connection
from django.core.exceptions import ValidationError
from django.db import connection, models, transaction
from django.contrib.auth.models import User
from django.db.models.signals import pre_save
from django.dispatch import receiver
from django.urls import reverse
from django.db.models import Sum
from django.db.models.signals import post_save


class Institucion(models.Model):
    nombre = models.CharField(max_length=255)
    direccion = models.CharField(max_length=255)
    telefono = models.CharField(max_length=20)
    pagina_web = models.URLField(blank=True, null=True)
    logo = models.ImageField(upload_to='logos/', blank=True, null=True)
    logo2 = models.ImageField(upload_to='logos/', blank=True, null=True)

    def __str__(self):
        return self.nombre


# Modelo de Proveedor
class Proveedor(models.Model):
    nombre = models.CharField(max_length=255)                       
    direccion = models.CharField(max_length=255)
    telefono = models.CharField(max_length=20, null=True, blank=True)
    email = models.EmailField(null=True, blank=True)
    nit = models.CharField(max_length=50, unique=True, null=True, blank=True)  # NIT del proveedor
    fecha_creacion = models.DateTimeField(auto_now_add=True)  # Fecha de creación automática
    fecha_actualizacion = models.DateTimeField(auto_now=True)  # Fecha de actualización automática

    def __str__(self): 
        return self.nombre


class Ubicacion(models.Model):
    nombre = models.CharField(max_length=255)
    descripcion = models.TextField(null=True, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)  # Fecha de creación automática
    fecha_actualizacion = models.DateTimeField(auto_now=True)  # Fecha de actualización automática
    activo = models.BooleanField(default=True)  # Campo para determinar si la ubicación está activa

    def __str__(self):
        return self.nombre



# Modelo de Unidad de Medida
class UnidadDeMedida(models.Model):
    nombre = models.CharField(max_length=50) 
    simbolo = models.CharField(max_length=10)

    def __str__(self):
        return f'{self.nombre} ({self.simbolo})'
    
# Modelo de Categoría
class Categoria(models.Model):
    nombre = models.CharField(max_length=255)
    descripcion = models.TextField(null=True, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)  # Fecha de creación automática
    fecha_actualizacion = models.DateTimeField(auto_now=True)  # Fecha de actualización automática

    def __str__(self):
        return self.nombre
    
class Articulo(models.Model):
    codigo = models.CharField(
        max_length=50,
        unique=True,
        verbose_name="Código",
        help_text="Código único de referencia del artículo."
    )
    nombre = models.CharField(max_length=1085)
    renglon_presupuestario = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        verbose_name="Renglón presupuestario"
    )
    categoria = models.ForeignKey(Categoria, on_delete=models.SET_NULL, null=True, blank=True)
    unidad_medida = models.ForeignKey(UnidadDeMedida, on_delete=models.SET_NULL, null=True, blank=True)
    ubicacion = models.ForeignKey(Ubicacion, on_delete=models.SET_NULL, null=True, blank=True)
    activo = models.BooleanField(default=True)
    requiere_vencimiento = models.BooleanField(default=False)  # <-- NUEVO CAMPO
    requiere_inventario_individual = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.codigo} - {self.nombre}"


class CargaInicialInventario(models.Model):
    ESTADOS = [('procesada', 'Procesada'), ('error', 'Error')]

    archivo = models.FileField(upload_to='cargas_iniciales/')
    nombre_archivo = models.CharField(max_length=255)
    hash_archivo = models.CharField(max_length=64, unique=True)
    fecha_carga = models.DateTimeField(auto_now_add=True)
    usuario = models.ForeignKey(User, on_delete=models.PROTECT)
    estado = models.CharField(max_length=20, choices=ESTADOS, default='procesada')
    total_filas = models.PositiveIntegerField(default=0)
    filas_validas = models.PositiveIntegerField(default=0)
    filas_error = models.PositiveIntegerField(default=0)
    observacion = models.TextField(blank=True)

    class Meta:
        ordering = ['-fecha_carga']

    def __str__(self):
        return f'{self.nombre_archivo} - {self.fecha_carga:%d/%m/%Y}'


class CargaInicialInventarioDetalle(models.Model):
    carga = models.ForeignKey(CargaInicialInventario, related_name='detalles', on_delete=models.CASCADE)
    codigo = models.CharField(max_length=50)
    articulo = models.ForeignKey(Articulo, on_delete=models.PROTECT)
    nombre = models.CharField(max_length=1085)
    renglon = models.CharField(max_length=20, blank=True)
    categoria = models.CharField(max_length=255, blank=True)
    unidad = models.CharField(max_length=50, blank=True)
    cantidad = models.PositiveIntegerField()
    costo_unitario = models.DecimalField(max_digits=25, decimal_places=2)
    total = models.DecimalField(max_digits=25, decimal_places=2)
    estado = models.CharField(max_length=20)
    mensaje = models.TextField(blank=True)

    def __str__(self):
        return f'{self.carga_id}: {self.codigo}'


# Modelo de Departamento
class Departamento(models.Model):
    id_departamento = models.CharField(max_length=50, unique=True)  # ID personalizado del departamento
    nombre = models.CharField(max_length=255)
    descripcion = models.TextField(null=True, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)  # Fecha de creación automática
    fecha_actualizacion = models.DateTimeField(auto_now=True)  # Fecha de actualización automática
    activo = models.BooleanField(default=True) # Campo para determinar si el departamento está activo
    
    def __str__(self):
        return self.nombre

class UsuarioDepartamento(models.Model):
    usuario = models.ForeignKey(User, on_delete=models.CASCADE)
    departamento = models.ForeignKey(Departamento, on_delete=models.CASCADE)

    class Meta:
        unique_together = ('usuario', 'departamento')

    def __str__(self):
        return f'{self.usuario.username} - {self.departamento.nombre}' 
 

class InventarioDetalle(models.Model):
    detalle_factura = models.ForeignKey('DetalleFactura', on_delete=models.CASCADE, related_name='inventarios')
    folio_inventario = models.CharField(max_length=30)
    nomenclatura = models.CharField(max_length=10)

 
 
class DetalleFactura(models.Model):
    form1h = models.ForeignKey('form1h', related_name='detalles', on_delete=models.CASCADE)
    articulo = models.ForeignKey(Articulo, related_name='detalles_factura', on_delete=models.CASCADE)
    cantidad = models.PositiveIntegerField()
    precio_unitario = models.DecimalField(max_digits=25, decimal_places=2)
    precio_total = models.DecimalField(max_digits=25, decimal_places=2)
    id_linea = models.PositiveIntegerField()
    renglon = models.PositiveIntegerField()
    fecha_vencimiento = models.DateField(null=True, blank=True)  # <-- NUEVO CAMPO
    folio_inventario = models.CharField(max_length=50, null=True, blank=True)
    nomenclatura = models.CharField(max_length=70, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['form1h', 'id_linea'], name='unique_linea_per_form1h')
        ]

    def clean(self):
        from django.core.exceptions import ValidationError
        if self.articulo.requiere_vencimiento and not self.fecha_vencimiento:
            raise ValidationError("Este artículo requiere una fecha de vencimiento.")
        super().clean()

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.form1h = form1h.objects.select_for_update().get(pk=self.form1h_id)
        editando = not self._state.adding
        if editando:
            anterior = DetalleFactura.objects.select_for_update().get(pk=self.pk)
            if anterior.form1h_id != self.form1h_id or self.form1h.estado != 'borrador':
                raise ValidationError('Solo se pueden editar detalles de un 1H en borrador.')
            list(Articulo.objects.select_for_update().filter(
                pk__in=(anterior.articulo_id, self.articulo_id)).order_by('pk'))
        elif self.form1h.estado == 'confirmado':
            Articulo.objects.select_for_update().get(pk=self.articulo_id)
            from .valoracion_inventario import saldo_verificado
            saldo_verificado(self.articulo)
        self.precio_total = self.precio_unitario * self.cantidad
        self.full_clean()  # Asegúrate de ejecutar clean() al guardar
        super().save(*args, **kwargs)
        if editando:
            Kardex.objects.filter(fuente_factura=self, estado='activo', tipo_movimiento='INGRESO').update(
                articulo_id=self.articulo_id, cantidad=self.cantidad,
            )

    def __str__(self):
        stock_total = DetalleFactura.objects.filter(articulo=self.articulo).aggregate(models.Sum('cantidad'))['cantidad__sum'] or 0
        return f'Detalle de {self.articulo.nombre} (Stock total: {stock_total})'



from django.core.mail import send_mail

from django.conf import settings
from django.core.mail import EmailMessage
import ssl
import certifi
from django.db.models import Sum
from django.core.exceptions import ValidationError
import logging

# Logger para errores
logger = logging.getLogger(__name__)

class AsignacionDetalleFactura(models.Model):
    articulo = models.ForeignKey(Articulo, on_delete=models.CASCADE)
    cantidad_asignada = models.PositiveIntegerField()
    destino = models.ForeignKey(Departamento, on_delete=models.CASCADE)
    fecha_asignacion = models.DateTimeField(auto_now_add=True)
    descripcion = models.TextField(null=True, blank=True)

    def clean(self):
        super().clean()
        if not self.articulo_id:
            raise ValidationError({'articulo': 'El campo artículo es obligatorio.'})

    def __str__(self):
        return f"{self.cantidad_asignada} de {self.articulo.nombre} a {self.destino.nombre}"

    def save(self, *args, **kwargs):
        # Llamar a la lógica de guardado del modelo
        super().save(*args, **kwargs)
        
        # Obtener todos los usuarios asociados al departamento
        usuarios = UsuarioDepartamento.objects.filter(departamento=self.destino).values_list('usuario', flat=True)
        
        if usuarios:
            try:
                # Crear el cuerpo del mensaje en formato HTML
                mensaje_html = f"""
                <html>
                    <body>
                        <p>Se ha asignado el artículo <strong>{self.articulo.nombre}</strong> a <strong>{self.destino.nombre}</strong>.</p>

                        <ul>
                            <li><strong>Artículo:</strong> {self.articulo.nombre}</li>
                            <li><strong>Descripción:</strong> {self.articulo.descripcion if self.articulo.descripcion else 'No disponible'}</li>
                            <li><strong>Código del artículo:</strong> {self.articulo.codigo if hasattr(self.articulo, 'codigo') else 'No disponible'}</li>
                            <li><strong>Cantidad asignada:</strong> {self.cantidad_asignada}</li>
                            <li><strong>Cantidad disponible en stock:</strong> {self.articulo.stock_total if hasattr(self.articulo, 'stock_total') else 'No disponible'}</li>
                            <li><strong>Fecha de asignación:</strong> {self.fecha_asignacion.strftime('%d/%m/%Y %H:%M:%S')}</li>
                        </ul>

                        <p>Puedes revisar los detalles en el sistema: <a href="https://apps.upcv.gob.gt">Acceder al sistema</a></p>

                        <p>Atentamente,</p>
                        <p>El equipo de administración de inventarios.</p>
                    </body>
                </html>
                """
                
                # Iterar sobre los usuarios y enviar el correo
                for usuario_id in usuarios:
                    usuario = User.objects.get(id=usuario_id)
                    send_mail(
                        f"Asignación de artículo: {self.articulo.nombre}",
                        "Este correo no soporta HTML.",  # El cuerpo del mensaje en texto plano
                        'informatica@upcv.gob.gt',
                        [usuario.email],
                        fail_silently=False,
                        html_message=mensaje_html  # Aquí pasamos el mensaje en formato HTML
                    )
                    logger.info(f"Correo enviado correctamente a {usuario.email} para la asignación del artículo {self.articulo.nombre}")

            except Exception as e:
                logger.error(f"Error al enviar correo para Asignación de Artículo: {e}")



class HistorialTransferencia(models.Model):
    articulo = models.ForeignKey(Articulo, on_delete=models.CASCADE)
    cantidad = models.PositiveIntegerField()
    departamento_origen = models.ForeignKey(Departamento, related_name="transferencias_origen", on_delete=models.SET_NULL, null=True)
    departamento_destino = models.ForeignKey(Departamento, related_name="transferencias_destino", on_delete=models.SET_NULL, null=True)
    fecha_transferencia = models.DateTimeField(auto_now_add=True)
    usuario = models.ForeignKey(User, on_delete=models.CASCADE)
    observacion = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"Transferencia de {self.cantidad} {self.articulo.nombre} de {self.departamento_origen.nombre} a {self.departamento_destino.nombre} - {self.fecha_transferencia}"   

class Serie(models.Model):
    serie = models.CharField(max_length=50)  # Serie que puede contener letras
    numero_inicial = models.PositiveIntegerField()  # Número inicial
    numero_final = models.PositiveIntegerField()  # Número final
    activo = models.BooleanField(default=True)  # Campo de activo
    numero_actual = models.PositiveIntegerField(default=0)  # Número actual para seguimiento

    def __str__(self):
        return f'Serie {self.serie} ({self.numero_inicial} - {self.numero_final})'


class Dependencia(models.Model):
    nombre = models.CharField(max_length=255)
    descripcion = models.TextField(null=True, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)  # Fecha de creación automática
    fecha_actualizacion = models.DateTimeField(auto_now=True)  # Fecha de actualización automática
    activo = models.BooleanField(default=True)  # Campo para determinar si la ubicación está activa

    def __str__(self):
        return self.nombre


class LineaLibre(models.Model):
    id_linea = models.IntegerField(unique=True)


class Programa(models.Model):
    nombre = models.CharField(max_length=255)
    descripcion = models.TextField(null=True, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)  # Fecha de creación automática
    fecha_actualizacion = models.DateTimeField(auto_now=True)  # Fecha de actualización automática
    activo = models.BooleanField(default=True)  # Campo para determinar si la ubicación está activa

    def __str__(self):
        return self.nombre


    
from django.db import models

class LineaReservada(models.Model):
    form1h = models.ForeignKey('form1h', on_delete=models.CASCADE)
    numero_linea = models.IntegerField(unique=True)
    disponible = models.BooleanField(default=True)

    def __str__(self):
        return f"Línea {self.numero_linea} para Formulario {self.form1h.id}"

    
class form1h(models.Model):
    ESTADO_CHOICES = [
        ('borrador', 'Borrador'),
        ('confirmado', 'Confirmado'),
        ('anulado', 'Anulado'),               
    ]

    estado = models.CharField(max_length=20, choices=ESTADO_CHOICES, default='borrador')
    proveedor = models.ForeignKey(Proveedor, on_delete=models.SET_NULL, null=True, blank=True)
    nit_proveedor = models.CharField(max_length=50, null=True, blank=True)
    proveedor_nombre = models.CharField(max_length=255, null=True, blank=True)
    telefono_proveedor = models.CharField(max_length=20, null=True, blank=True)
    direccion_proveedor = models.CharField(max_length=255, null=True, blank=True)
    numero_factura = models.CharField(max_length=50, unique=True)
    dependencia = models.ForeignKey(Dependencia, on_delete=models.SET_NULL, null=True, blank=True)
    programa = models.ForeignKey(Programa, on_delete=models.SET_NULL, null=True, blank=True)
    orden_compra = models.CharField(max_length=50, null=True, blank=True)
    patente = models.CharField(max_length=50, null=True, blank=True)
    fecha_factura = models.DateField(null=True, blank=True)
    fecha_ingreso = models.DateField(auto_now_add=True)
    serie = models.ForeignKey(Serie, on_delete=models.SET_NULL, null=True, blank=True)
    numero_serie = models.PositiveIntegerField(null=True, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_actualizacion = models.DateTimeField(auto_now=True)


    def save(self, *args, **kwargs):
        if not self.numero_serie:
            serie_activa = Serie.objects.filter(activo=True).order_by('numero_inicial').first()

            if not serie_activa:
                raise ValidationError("No hay series activas disponibles para asignar un número.")

            self.serie = serie_activa

            # Obtener el último número asignado dentro de la serie activa
            ultimo_numero = form1h.objects.filter(serie=serie_activa).aggregate(models.Max('numero_serie'))['numero_serie__max']

            # Si hay números asignados, continuar desde el último
            if ultimo_numero is not None:
                nuevo_numero = ultimo_numero + 1
            else:
                nuevo_numero = serie_activa.numero_inicial

            # Verificar que el número no supere el límite de la serie
            if nuevo_numero > serie_activa.numero_final:
                raise ValidationError(f"La serie '{serie_activa.serie}' ha alcanzado su límite. No se pueden asignar más números.")

            self.numero_serie = nuevo_numero
            serie_activa.numero_actual = nuevo_numero
            serie_activa.save()

        super().save(*args, **kwargs)

    def calcular_total_factura(self):
        return self.detalles.aggregate(total=models.Sum('precio_total'))['total'] or 0
    
    @property
    def numero_serie_completo(self):
        if self.serie:
            return f"{self.serie.serie}{self.numero_serie:04d}"  # Ejemplo: A0001, A0002...
        return f"{self.numero_serie:04d}"  # Si no tiene serie, usa 4 dígitos

    def __str__(self):
        return f"Formulario {self.id} - {self.numero_serie_completo}"

# Modelo para el contador global de id_linea
class ContadorDetalleFactura(models.Model):
    contador = models.PositiveIntegerField(default=1)

    def __str__(self):
        return f"Contador global de detalles: {self.contador}"

from django.db import models
from django.utils.timezone import now

class Kardex(models.Model):
    TIPO_MOVIMIENTO = [
        ('INGRESO', 'Ingreso'),
        ('SALIDA', 'Salida'),
    ]
    ESTADO_CHOICES = [
        ('activo', 'Activo'),
        ('revertido', 'Revertido'),
        ('reversion', 'Reversión'),
        ('borrador_anulado', 'Detalle de borrador retirado'),
    ]

    numero_kardex = models.CharField(max_length=20, unique=True, editable=False, blank=True)  # Nuevo campo

    articulo = models.ForeignKey('Articulo', related_name='kardex', on_delete=models.CASCADE)
    tipo_movimiento = models.CharField(max_length=10, choices=TIPO_MOVIMIENTO)
    cantidad = models.PositiveIntegerField()
    saldo_anterior = models.PositiveIntegerField(default=0)
    saldo_actual = models.PositiveIntegerField(default=0)
    fecha = models.DateTimeField(auto_now_add=True)
    
    fuente_factura = models.ForeignKey('DetalleFactura', null=True, blank=True, on_delete=models.SET_NULL)
    fuente_asignacion = models.ForeignKey('AsignacionDetalleFactura', null=True, blank=True, on_delete=models.SET_NULL)
    fuente_despacho = models.ForeignKey('DetalleRequerimiento', null=True, blank=True, on_delete=models.SET_NULL)
    valor_despacho_acumulado = models.PositiveIntegerField(null=True, editable=False)
    
    observacion = models.TextField(null=True, blank=True)
    estado = models.CharField(max_length=20, choices=ESTADO_CHOICES, default='activo')
    movimiento_revertido = models.ForeignKey(
        'self',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='movimientos_reversion',
    )
    motivo_reversion = models.TextField(null=True, blank=True)

    class Meta:
        ordering = ['fecha', 'id']
        constraints = [models.UniqueConstraint(
            fields=['fuente_despacho', 'valor_despacho_acumulado'], name='inventario_despacho_acumulado_unico',
        )]

    def __str__(self):
        return f'Kardex #{self.numero_kardex} - {self.tipo_movimiento} {self.cantidad} {self.articulo.nombre} ({self.fecha.date()})'

    @transaction.atomic
    def save(self, *args, **kwargs):
        if not self._state.adding:
            return super().save(*args, **kwargs)
        Articulo.objects.select_for_update().get(pk=self.articulo_id)
        if self.fuente_despacho_id or self.estado == 'reversion' or (
            self.fuente_factura_id and self.fuente_factura.form1h.estado == 'confirmado'
        ):
            from .valoracion_inventario import movimientos_fisicos

            totales = movimientos_fisicos(self.articulo).aggregate(
                ingresos=Sum('cantidad', filter=models.Q(tipo_movimiento__in=('INGRESO', 'ENTRADA'))),
                salidas=Sum('cantidad', filter=models.Q(tipo_movimiento='SALIDA')),
            )
            self.saldo_anterior = (totales['ingresos'] or 0) - (totales['salidas'] or 0)
        else:
            ultimo = Kardex.objects.filter(articulo_id=self.articulo_id).order_by('-fecha', '-id').first()
            self.saldo_anterior = ultimo.saldo_actual if ultimo else 0

        if self.tipo_movimiento == 'INGRESO':
            self.saldo_actual = self.saldo_anterior + self.cantidad
        elif self.tipo_movimiento == 'SALIDA':
            self.saldo_actual = self.saldo_anterior - self.cantidad

        # Generar número de Kardex único si no existe
        if not self.numero_kardex:
            if connection.vendor == 'postgresql':
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_advisory_xact_lock(%s)', [7561201])
            ultimo = Kardex.objects.all().order_by('-id').first()
            ultimo_numero = 0
            if ultimo and ultimo.numero_kardex:
                try:
                    ultimo_numero = int(ultimo.numero_kardex.split('-')[-1])
                except:
                    pass
            nuevo_numero = ultimo_numero + 1
            self.numero_kardex = f'KDX-{nuevo_numero:06d}'

        super().save(*args, **kwargs)


class ReversionMovimiento(models.Model):
    TIPO_REVERSION_CHOICES = [
        ('INGRESO', 'Reversión de ingreso'),
        ('SALIDA', 'Reversión de salida'),
    ]

    movimiento_original = models.OneToOneField(
        Kardex,
        on_delete=models.PROTECT,
        related_name='reversion_realizada',
    )
    movimiento_reversion = models.OneToOneField(
        Kardex,
        on_delete=models.PROTECT,
        related_name='reversion_generada',
        null=True,
        blank=True,
    )
    tipo_reversion = models.CharField(max_length=20, choices=TIPO_REVERSION_CHOICES)
    articulo = models.ForeignKey(
        Articulo,
        on_delete=models.PROTECT,
        related_name='reversiones',
    )
    cantidad = models.DecimalField(max_digits=12, decimal_places=2)
    justificacion = models.TextField()
    realizado_por = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='reversiones_realizadas',
    )
    fecha_reversion = models.DateTimeField(auto_now_add=True)
    documento_referencia = models.CharField(max_length=150, null=True, blank=True)
    observacion_sistema = models.TextField(null=True, blank=True)

    class Meta:
        ordering = ['-fecha_reversion']

    def __str__(self):
        return f'Reversión de {self.movimiento_original} por {self.realizado_por}'


# Modelo de Movimiento (Registra los movimientos internos, transferencias, etc.)
class Movimiento(models.Model):
    TIPO_MOVIMIENTO = [
        ('ENTRADA', 'Entrada'),
        ('SALIDA', 'Salida'),
        ('TRANSFERENCIA', 'Transferencia'),
    ]
    
    articulo = models.ForeignKey(Articulo, related_name='movimientos', on_delete=models.CASCADE)
    tipo_movimiento = models.CharField(max_length=13, choices=TIPO_MOVIMIENTO)
    cantidad = models.PositiveIntegerField()
    fecha_movimiento = models.DateTimeField(auto_now_add=True)
    usuario = models.ForeignKey(User, on_delete=models.CASCADE)
    observacion = models.TextField(null=True, blank=True)

    def __str__(self):
        return f'{self.tipo_movimiento} de {self.cantidad} unidades de {self.articulo.nombre}'

class FraseMotivacional(models.Model):
    frase = models.CharField(max_length=500)
    personaje = models.CharField(max_length=100)

    def __str__(self):
        return f'{self.personaje}: {self.frase}'
    


def user_directory_path(instance, filename):
    # El archivo se subirá a MEDIA_ROOT/perfil_usuario/<username>/<filename>
    return f'perfil_usuario/{instance.user.username}/{filename}'

class Perfil(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    foto = models.ImageField(upload_to=user_directory_path, null=True, blank=True)

    def __str__(self):
        return f'Perfil de {self.user.username}'

# Señal: Crear perfil automáticamente cuando se crea un usuario
@receiver(post_save, sender=User)
def crear_perfil_usuario(sender, instance, created, **kwargs):
    if created and not hasattr(instance, 'perfil'):
        Perfil.objects.create(user=instance)

# Señal opcional: Guardar perfil cuando el usuario se guarda
@receiver(post_save, sender=User)
def guardar_perfil_usuario(sender, instance, **kwargs):
    if hasattr(instance, 'perfil'):
        instance.perfil.save()
        

def existencias_generales_articulos(articulo_ids):
    saldos = dict.fromkeys(articulo_ids, 0)
    if not saldos:
        return saldos
    # Contar los ingresos confirmados y las devoluciones físicas por reversión.
    ingresos = DetalleFactura.objects.filter(articulo_id__in=saldos, form1h__estado='confirmado').values(
        'articulo_id',
    ).annotate(total=Sum('cantidad'))
    for fila in ingresos:
        saldos[fila['articulo_id']] += fila['total']
    movimientos = Kardex.objects.filter(articulo_id__in=saldos).filter(
        models.Q(tipo_movimiento='SALIDA') | models.Q(tipo_movimiento='INGRESO', estado='reversion'),
    ).values('articulo_id', 'tipo_movimiento').annotate(total=Sum('cantidad'))
    for fila in movimientos:
        saldos[fila['articulo_id']] += fila['total'] if fila['tipo_movimiento'] == 'INGRESO' else -fila['total']
    # Los despachos parciales aún no disparan crear_kardex_salida_despacho.
    # Contar solo lo no reflejado en Kardex, nunca restar dos veces el despacho.
    despachos = DetalleRequerimiento.objects.filter(
        articulo_id__in=saldos, cantidad_despachada__gt=0,
    ).annotate(
        registrado=Sum('kardex__cantidad', filter=models.Q(kardex__tipo_movimiento='SALIDA')),
    ).values_list('articulo_id', 'cantidad_despachada', 'registrado')
    for articulo_id, despachado, registrado in despachos:
        saldos[articulo_id] -= max(0, despachado - (registrado or 0))
    return saldos


def existencia_general_articulo(articulo):
    return existencias_generales_articulos([articulo.pk])[articulo.pk]


class DivisionAlmacen(models.Model):
    nombre = models.CharField(max_length=150, unique=True)
    descripcion = models.TextField(blank=True, null=True)
    activa = models.BooleanField(default=True)
    creado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="divisiones_creadas")
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.nombre

    @property
    def total_reservado(self):
        return self.articulos.filter(activo=True).aggregate(total=Sum('asignaciones_ubicacion__cantidad_reservada'))['total'] or 0


class DivisionUbicacion(models.Model):
    division = models.ForeignKey(DivisionAlmacen, on_delete=models.CASCADE, related_name="ubicaciones")
    ubicacion = models.ForeignKey(Departamento, on_delete=models.CASCADE, related_name="divisiones_almacen")
    activa = models.BooleanField(default=True)
    fecha_asignacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("division", "ubicacion")

    def __str__(self):
        return f"{self.division} - {self.ubicacion}"


class DivisionArticulo(models.Model):
    division = models.ForeignKey(DivisionAlmacen, on_delete=models.CASCADE, related_name="articulos")
    articulo = models.ForeignKey(Articulo, on_delete=models.CASCADE, related_name="divisiones_asignadas")
    cantidad_asignada = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    observacion = models.TextField(blank=True, null=True)
    activo = models.BooleanField(default=True)
    fecha_asignacion = models.DateTimeField(auto_now_add=True)
    asignado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        unique_together = ("division", "articulo")

    def __str__(self):
        return f"{self.division} - {self.articulo}"

    @property
    def total_liberado(self):
        if not self.pk:
            return 0
        return self.liberaciones.aggregate(total=Sum('cantidad'))['total'] or 0

    @property
    def cantidad_vigente(self):
        # La asignación acumulada no se reescribe al liberar.
        return self.cantidad_asignada - self.total_liberado

    @property
    def total_consumido(self):
        from .consumo_historico_division import reconocimientos_consumo
        from decimal import Decimal
        registrado = self.asignaciones_ubicacion.aggregate(total=Sum('cantidad_consumida'))['total'] or 0
        return registrado + sum((Decimal(d['consumo_extra']) for d in reconocimientos_consumo(self.articulo_id)
                                 if d['asignacion_division_id']==self.pk), Decimal('0'))

    @property
    def compromiso_vigente(self):
        return self.cantidad_vigente - self.total_consumido

    @property
    def existencia_total(self):
        return existencia_general_articulo(self.articulo)

    @property
    def total_asignado_ubicaciones(self):
        return self.asignaciones_ubicacion.aggregate(total=Sum('cantidad_asignada'))['total'] or 0

    @property
    def total_reservado(self):
        return self.asignaciones_ubicacion.aggregate(total=Sum('cantidad_reservada'))['total'] or 0

    @property
    def disponible_division(self):
        return self.cantidad_vigente - self.total_asignado_ubicaciones

    @property
    def disponible_para_solicitud(self):
        return self.cantidad_vigente - self.total_reservado - self.total_consumido

    def clean(self):
        if self.cantidad_asignada is None or self.cantidad_asignada <= 0:
            raise ValidationError({'cantidad_asignada': 'La cantidad debe ser mayor a cero.'})

    def validar_stock_existente(self):
        """Límite para asignaciones normales; no autoriza ingresos de documentos."""
        from .disponibilidad import compromisos_articulo
        compromisos = compromisos_articulo(self.articulo, propuesta=self)
        if compromisos['requiere_revision']:
            raise ValidationError({'cantidad_asignada': 'Los compromisos históricos requieren revisión; no se modificaron saldos.'})
        if compromisos['comprometido'] > self.existencia_total:
            raise ValidationError({'cantidad_asignada': 'No puede asignar más de la existencia disponible del artículo.'})
        if self.pk and self.cantidad_vigente < self.total_asignado_ubicaciones:
            raise ValidationError({'cantidad_asignada': 'No puede ser menor a lo ya asignado a ubicaciones.'})

    def save(self, *args, **kwargs):
        from django.db import transaction
        with transaction.atomic():
            Articulo.objects.select_for_update().get(pk=self.articulo_id)
            self.full_clean()
            self.validar_stock_existente()
            return super().save(*args, **kwargs)


class TransferenciaSeccionDivision(models.Model):
    operacion = models.UUIDField(unique=True, editable=False)
    asignacion_origen = models.ForeignKey(
        AsignacionDetalleFactura, on_delete=models.PROTECT, related_name='transferencias_a_division',
    )
    articulo = models.ForeignKey(Articulo, on_delete=models.PROTECT)
    seccion_origen = models.ForeignKey(Departamento, on_delete=models.PROTECT)
    division_destino = models.ForeignKey(DivisionAlmacen, on_delete=models.PROTECT)
    cantidad = models.PositiveIntegerField()
    motivo = models.TextField()
    usuario = models.ForeignKey(User, on_delete=models.PROTECT)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(cantidad__gt=0), name='transferencia_seccion_division_positiva',
        )]


class LiberacionStockDivision(models.Model):
    """Bitácora administrativa: no modifica ingresos, asignaciones ni Kardex."""
    operacion = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    asignacion = models.ForeignKey(DivisionArticulo, on_delete=models.PROTECT, related_name='liberaciones')
    division = models.ForeignKey(DivisionAlmacen, on_delete=models.PROTECT, related_name='liberaciones')
    articulo = models.ForeignKey(Articulo, on_delete=models.PROTECT, related_name='liberaciones_division')
    cantidad = models.DecimalField(max_digits=12, decimal_places=2)
    justificacion = models.TextField()
    usuario = models.ForeignKey(User, on_delete=models.PROTECT, related_name='liberaciones_stock')
    fecha = models.DateTimeField(auto_now_add=True)
    tipo = models.CharField(max_length=7, choices=[('parcial', 'Parcial'), ('total', 'Total')])
    disponible_antes = models.DecimalField(max_digits=12, decimal_places=2)
    disponible_despues = models.DecimalField(max_digits=12, decimal_places=2)
    procedencias = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ['-fecha', '-pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(cantidad__gt=0), name='liberacion_cantidad_positiva'),
            models.CheckConstraint(condition=models.Q(disponible_despues__gte=0), name='liberacion_saldo_no_negativo'),
            models.CheckConstraint(condition=models.Q(disponible_antes=models.F('disponible_despues') + models.F('cantidad')), name='liberacion_saldos_coherentes'),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('Las liberaciones registradas son de solo lectura.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Las liberaciones registradas son de solo lectura.')


class DetalleFacturaDivision(models.Model):
    """Distribución inicial auditable de un detalle de 1H entre divisiones."""
    detalle_factura = models.ForeignKey(DetalleFactura, on_delete=models.CASCADE, related_name='asignaciones_division')
    division = models.ForeignKey(DivisionAlmacen, on_delete=models.PROTECT, related_name='detalles_factura')
    cantidad_asignada = models.DecimalField(max_digits=12, decimal_places=2)
    creado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['detalle_factura', 'division'],
                name='unique_detalle_factura_division',
            )
        ]

    def __str__(self):
        return f'{self.detalle_factura} - {self.division}: {self.cantidad_asignada}'


class DivisionArticuloUbicacion(models.Model):
    division_articulo = models.ForeignKey(DivisionArticulo, on_delete=models.CASCADE, related_name="asignaciones_ubicacion")
    ubicacion = models.ForeignKey(Departamento, on_delete=models.CASCADE, related_name="articulos_division_asignados")
    cantidad_asignada = models.DecimalField(max_digits=12, decimal_places=2)
    cantidad_reservada = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    cantidad_consumida = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    activo = models.BooleanField(default=True)
    asignado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    fecha_asignacion = models.DateTimeField(auto_now_add=True)
    fecha_actualizacion = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("division_articulo", "ubicacion")

    def __str__(self):
        return f"{self.ubicacion} - {self.division_articulo}"

    @property
    def cantidad_consumida_efectiva(self):
        from .consumo_historico_division import extra_ubicacion
        return self.cantidad_consumida + extra_ubicacion(self)

    @property
    def disponible_ubicacion(self):
        return self.cantidad_asignada - self.cantidad_reservada - self.cantidad_consumida_efectiva

    def clean(self):
        for field in ['cantidad_asignada', 'cantidad_reservada', 'cantidad_consumida']:
            value = getattr(self, field)
            if value is not None and value < 0:
                raise ValidationError({field: 'La cantidad no puede ser negativa.'})
        if self.cantidad_asignada is None:
            raise ValidationError({'cantidad_asignada': 'La cantidad debe ser mayor a cero.'})
        if self.activo and self.cantidad_asignada <= 0:
            raise ValidationError({'cantidad_asignada': 'La cantidad debe ser mayor a cero.'})
        if self.cantidad_reservada > (self.cantidad_asignada - self.cantidad_consumida_efectiva):
            raise ValidationError({'cantidad_reservada': 'No puede reservar más de lo disponible en la ubicación.'})
        pertenece = DivisionUbicacion.objects.filter(division=self.division_articulo.division, ubicacion=self.ubicacion, activa=True).exists()
        if not pertenece:
            raise ValidationError({'ubicacion': 'La ubicación no pertenece a esta división.'})
        total_otras = DivisionArticuloUbicacion.objects.filter(division_articulo=self.division_articulo).exclude(pk=self.pk).aggregate(total=Sum('cantidad_asignada'))['total'] or 0
        if total_otras + self.cantidad_asignada > self.division_articulo.cantidad_vigente:
            raise ValidationError({'cantidad_asignada': 'No puede asignarse más de la cantidad disponible en la división.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

class Requerimiento(models.Model):
    departamento = models.ForeignKey(Departamento, on_delete=models.CASCADE)
    motivo = models.TextField(max_length=255, blank=True, null=True)
    motivo_rechazo = models.TextField(max_length=255, blank=True, null=True)  # Nuevo campo
    creado_por = models.ForeignKey(User, on_delete=models.CASCADE)
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_despachado = models.DateTimeField(null=True, blank=True)
    fecha_rechazado = models.DateTimeField(null=True, blank=True)
    despachado_por = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='requerimientos_despachados'
    )
    rechazado_por = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='requerimientos_rechazados'
    )
    estado = models.CharField(max_length=20, choices=[
        ('pendiente', 'Pendiente'),
        ('despachado', 'Despachado'),
        ('rechazado', 'Rechazado'),
        ('parcial', 'Parcial'),
        ('enviado', 'Enviado'),
    ], default='pendiente')

    def __str__(self):
        return f"Requerimiento #{self.id} - {self.departamento.nombre}"


class DetallesRequerimientoActivos(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(cancelado_en__isnull=True)


class DetalleRequerimiento(models.Model):
    # El manager operativo excluye cancelados; los vínculos históricos utilizan
    # all_objects como base manager y conservan la relación PROTECT de la solicitud.
    objects = DetallesRequerimientoActivos()
    all_objects = models.Manager()
    cancelado_en = models.DateTimeField(null=True, blank=True, editable=False)
    cancelado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
        blank=True, editable=False, related_name='detalles_requerimiento_cancelados')
    motivo_cancelacion = models.CharField(max_length=500, blank=True, editable=False)

    class Meta:
        base_manager_name = 'all_objects'
        default_manager_name = 'objects'

    requerimiento = models.ForeignKey(Requerimiento, related_name='detalles', on_delete=models.CASCADE)
    articulo = models.ForeignKey(Articulo, on_delete=models.CASCADE)
    cantidad = models.PositiveIntegerField()
    cantidad_despachada = models.PositiveIntegerField(default=0)  # Nuevo campo para cantidad despachada
    observacion = models.TextField(blank=True, null=True)

    # NUEVO campo para marcar el estado del detalle
    estado = models.CharField(max_length=20, choices=[
        ('pendiente', 'Pendiente'),
        ('parcial', 'Parcial'),
        ('despachado', 'Despachado'),
    ], default='pendiente')

    @property
    def cantidad_pendiente(self):
        return max(0, self.cantidad - self.cantidad_despachada)

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.estado in ('parcial', 'despachado') and self.cantidad_despachada:
            Articulo.objects.select_for_update().get(pk=self.articulo_id)
            self._despacho_anterior = 0 if self._state.adding else (
                DetalleRequerimiento.all_objects.values_list('cantidad_despachada', flat=True).get(pk=self.pk)
            )
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.articulo.nombre} x {self.cantidad}"


class SolicitudRequerimiento(models.Model):
    ESTADO_CHOICES = [
        ('pendiente', 'Pendiente'),
        ('convertida', 'Convertida'),
        ('rechazada', 'Rechazada'),
    ]
    TIPO_SOLICITUD_CHOICES = [
        ('bienes', 'Bienes'),
        ('suministros', 'Suministros'),
        ('insumos', 'Insumos'),
    ]

    usuario_solicitante = models.ForeignKey(User, on_delete=models.PROTECT, related_name='solicitudes_requerimiento')
    departamento = models.ForeignKey(Departamento, on_delete=models.PROTECT)
    tipo_solicitud = models.CharField(max_length=20, choices=TIPO_SOLICITUD_CHOICES, default='suministros')
    tipos_solicitud = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Tipos de solicitud",
        help_text="Tipos seleccionados: bienes, suministros, insumos."
    )
    estado = models.CharField(max_length=20, choices=ESTADO_CHOICES, default='pendiente')
    justificacion = models.TextField(blank=True, null=True)
    observaciones = models.TextField(blank=True, null=True)
    motivo_rechazo = models.TextField(blank=True, null=True)
    requerimiento = models.ForeignKey(Requerimiento, on_delete=models.SET_NULL, blank=True, null=True, related_name='solicitudes_origen')
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)
    convertido_por = models.ForeignKey(User, on_delete=models.SET_NULL, blank=True, null=True, related_name='solicitudes_convertidas')
    convertido_en = models.DateTimeField(blank=True, null=True)
    rechazado_por = models.ForeignKey(User, on_delete=models.SET_NULL, blank=True, null=True, related_name='solicitudes_rechazadas')
    rechazado_en = models.DateTimeField(blank=True, null=True)


    def get_tipos_list(self):
        if self.tipos_solicitud:
            return [x.strip() for x in self.tipos_solicitud.split(',') if x.strip()]
        if self.tipo_solicitud:
            return [self.tipo_solicitud]
        return []

    def tiene_tipo(self, tipo):
        return tipo in self.get_tipos_list()

    @property
    def es_bienes(self):
        return self.tiene_tipo('bienes')

    @property
    def es_suministros(self):
        return self.tiene_tipo('suministros')

    @property
    def es_insumos(self):
        return self.tiene_tipo('insumos')

    def get_tipos_display(self):
        labels = dict(self.TIPO_SOLICITUD_CHOICES)
        return ', '.join(labels.get(t, t) for t in self.get_tipos_list())

    def get_tipos_badges(self):
        styles = {
            'bienes': 'badge-light-primary',
            'suministros': 'badge-light-info',
            'insumos': 'badge-light-warning',
        }
        labels = dict(self.TIPO_SOLICITUD_CHOICES)
        return [
            {'label': labels.get(tipo, tipo), 'class': styles.get(tipo, 'badge-light-secondary')}
            for tipo in self.get_tipos_list()
        ]


class DetalleSolicitudRequerimiento(models.Model):
    asignacion_directa = models.ForeignKey(
        AsignacionDetalleFactura, on_delete=models.PROTECT, null=True, blank=True,
        related_name='detalles_solicitud',
    )
    detalle_requerimiento = models.OneToOneField(
        DetalleRequerimiento, on_delete=models.PROTECT, null=True, blank=True,
        related_name='detalle_solicitud_origen',
    )
    solicitud = models.ForeignKey(SolicitudRequerimiento, on_delete=models.CASCADE, related_name='detalles')
    articulo = models.ForeignKey(Articulo, on_delete=models.CASCADE)
    division_articulo_ubicacion = models.ForeignKey(DivisionArticuloUbicacion, on_delete=models.SET_NULL, null=True, blank=True, related_name="detalles_solicitud")
    cantidad = models.PositiveIntegerField()
    cantidad_editada = models.PositiveIntegerField(null=True, blank=True, editable=False)
    observacion = models.TextField(blank=True, null=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=~models.Q(asignacion_directa__isnull=False, division_articulo_ubicacion__isnull=False),
            name='solicitud_una_fuente',
        )]

    @property
    def cantidad_vigente(self):
        return self.cantidad if self.cantidad_editada is None else self.cantidad_editada

    @property
    def origen_label(self):
        if self.division_articulo_ubicacion_id:
            return f"División {self.division_articulo_ubicacion.division_articulo.division.nombre} · Asignación {self.division_articulo_ubicacion_id}"
        return f'Directo · Asignación {self.asignacion_directa_id}' if self.asignacion_directa_id else 'Directo histórico (sin asignación identificada)'


class CierreHistorico675(models.Model):
    articulo = models.OneToOneField(Articulo, on_delete=models.PROTECT)
    reversion = models.OneToOneField(ReversionMovimiento, on_delete=models.PROTECT)
    saldo_anterior = models.DecimalField(max_digits=12, decimal_places=2)
    importe = models.DecimalField(max_digits=12, decimal_places=2)
    saldo_posterior = models.DecimalField(max_digits=12, decimal_places=2)
    documento = models.CharField(max_length=150)
    justificacion = models.TextField()
    usuario = models.ForeignKey(User, on_delete=models.PROTECT)
    huella = models.CharField(max_length=64)
    fecha = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(saldo_anterior='411.60', importe='-411.60', saldo_posterior='0.00'),
            name='cierre_historico_675_importes',
        )]


class ValorMovimientoInventario(models.Model):
    movimiento = models.OneToOneField(Kardex, on_delete=models.PROTECT, related_name='valoracion_nueva')
    importe = models.DecimalField(max_digits=28, decimal_places=2)
    fecha_efectiva = models.DateTimeField()

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(importe__gte=0), name='valor_movimiento_inventario_no_negativo',
        )]


class CompensacionInventario(models.Model):
    reversion = models.OneToOneField(ReversionMovimiento, on_delete=models.PROTECT)
    usuario = models.ForeignKey(User, on_delete=models.PROTECT)
    fecha = models.DateTimeField(auto_now_add=True)
    motivo = models.TextField()
    saldo_anterior = models.DecimalField(max_digits=28, decimal_places=2)
    importe = models.DecimalField(max_digits=28, decimal_places=2)
    saldo_posterior = models.DecimalField(max_digits=28, decimal_places=2, default=0)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(saldo_posterior=0, saldo_anterior=-models.F('importe'))
            & ~models.Q(importe=0), name='compensacion_inventario_cierre_cero',
        )]
