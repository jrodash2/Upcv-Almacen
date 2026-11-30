from django.contrib import admin
from .models import (
    Proveedor, Departamento, Categoria, Ubicacion, UnidadDeMedida, 
    Articulo, Kardex, AsignacionDetalleFactura, Movimiento, FraseMotivacional, 
    Serie, form1h, DetalleFactura, Dependencia, Programa, ReversionMovimiento, UsuarioDepartamento, Requerimiento, DivisionAlmacen, DivisionUbicacion, DivisionArticulo, DivisionArticuloUbicacion
)


# Configuración para el modelo Dependencia
class DependenciaAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'descripcion', 'activo', 'fecha_creacion', 'fecha_actualizacion')
    search_fields = ('nombre', 'descripcion')
    list_filter = ('activo', 'fecha_creacion', 'fecha_actualizacion')
    # Registrar los modelos en el administrador
admin.site.register(Dependencia, DependenciaAdmin)


class UsuarioDepartamentoAdmin(admin.ModelAdmin):
    list_display = ('usuario', 'departamento')
    search_fields = ('usuario__username', 'departamento__nombre')
    list_filter = ('departamento',)

admin.site.register(UsuarioDepartamento, UsuarioDepartamentoAdmin)

# Configuración para el modelo Programa
class ProgramaAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'descripcion', 'activo', 'fecha_creacion', 'fecha_actualizacion')
    search_fields = ('nombre', 'descripcion')
    list_filter = ('activo', 'fecha_creacion', 'fecha_actualizacion')


admin.site.register(Programa, ProgramaAdmin)

# Registrar Proveedor
class ProveedorAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'direccion', 'telefono', 'email', 'nit', 'fecha_creacion', 'fecha_actualizacion')
    search_fields = ('nombre', 'nit', 'email')
    list_filter = ('fecha_creacion', 'fecha_actualizacion')

admin.site.register(Proveedor, ProveedorAdmin)

# Crea una clase que personaliza la vista en el admin
class FraseMotivacionalAdmin(admin.ModelAdmin):
    list_display = ('frase', 'personaje')  # Qué campos mostrar en la lista
    search_fields = ('frase', 'personaje')  # Habilitar búsqueda por estos campos
    ordering = ('personaje',)  # Ordenar por el campo 'personaje'

admin.site.register(FraseMotivacional, FraseMotivacionalAdmin)

# Registrar Departamento
class DepartamentoAdmin(admin.ModelAdmin):
    list_display = ('id_departamento', 'nombre', 'descripcion', 'fecha_creacion', 'fecha_actualizacion')
    search_fields = ('nombre', 'id_departamento')
    list_filter = ('fecha_creacion', 'fecha_actualizacion')

admin.site.register(Departamento, DepartamentoAdmin)

# Registrar Categoria
class CategoriaAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'descripcion', 'fecha_creacion', 'fecha_actualizacion')
    search_fields = ('nombre',)
    list_filter = ('fecha_creacion', 'fecha_actualizacion')

admin.site.register(Categoria, CategoriaAdmin)

# Registrar Ubicacion
class UbicacionAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'descripcion', 'fecha_creacion', 'fecha_actualizacion', 'activo')
    search_fields = ('nombre',)
    list_filter = ('fecha_creacion', 'fecha_actualizacion')

admin.site.register(Ubicacion, UbicacionAdmin)

# Registrar UnidadDeMedida
class UnidadDeMedidaAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'simbolo')
    search_fields = ('nombre', 'simbolo')

admin.site.register(UnidadDeMedida, UnidadDeMedidaAdmin)

# Registrar Articulo
class ArticuloAdmin(admin.ModelAdmin):
    list_display = ('codigo', 'nombre', 'renglon_presupuestario', 'categoria', 'unidad_medida', 'ubicacion')
    search_fields = ('codigo', 'nombre', 'renglon_presupuestario')
    list_filter = ('categoria', 'renglon_presupuestario')


admin.site.register(Articulo, ArticuloAdmin)

# Registrar Serie
class SerieAdmin(admin.ModelAdmin):
    list_display = ('serie', 'numero_inicial', 'numero_final', 'numero_actual', 'activo')
    search_fields = ('serie',)
    list_filter = ('activo',)

admin.site.register(Serie, SerieAdmin)

# Registrar Kardex
class KardexAdmin(admin.ModelAdmin):
    list_display = ('articulo', 'tipo_movimiento', 'cantidad', 'fecha', 'estado', 'observacion')
    search_fields = ('articulo__codigo', 'articulo__nombre')
    list_filter = ('tipo_movimiento', 'estado', 'fecha')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register(Kardex, KardexAdmin)


@admin.register(ReversionMovimiento)
class ReversionMovimientoAdmin(admin.ModelAdmin):
    list_display = (
        'fecha_reversion', 'realizado_por', 'articulo', 'cantidad',
        'tipo_reversion', 'movimiento_original', 'movimiento_reversion',
    )
    list_filter = ('tipo_reversion', 'fecha_reversion', 'realizado_por')
    search_fields = (
        'articulo__codigo', 'articulo__nombre',
        'movimiento_original__numero_kardex',
        'movimiento_reversion__numero_kardex', 'justificacion',
    )
    readonly_fields = (
        'movimiento_original', 'movimiento_reversion', 'tipo_reversion',
        'articulo', 'cantidad', 'justificacion', 'realizado_por',
        'fecha_reversion', 'documento_referencia', 'observacion_sistema',
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

# Registrar AsignacionDetalleFactura
class AsignacionDetalleFacturaAdmin(admin.ModelAdmin):
    list_display = ('get_articulo', 'cantidad_asignada', 'destino', 'fecha_asignacion')
    search_fields = ('detalle__articulo__codigo', 'detalle__articulo__nombre', 'destino__nombre')
    list_filter = ('fecha_asignacion', 'destino')

    def get_articulo(self, obj):
        return obj.detalle.articulo.nombre
    get_articulo.short_description = 'Artículo'

admin.site.register(AsignacionDetalleFactura, AsignacionDetalleFacturaAdmin)

# Registrar Movimiento
class MovimientoAdmin(admin.ModelAdmin):
    list_display = ('articulo', 'tipo_movimiento', 'cantidad', 'fecha_movimiento', 'usuario', 'observacion')
    search_fields = ('articulo__codigo', 'articulo__nombre', 'usuario__username')
    list_filter = ('tipo_movimiento', 'fecha_movimiento', 'usuario')

admin.site.register(Movimiento, MovimientoAdmin)

# Registrar DetalleFactura
class DetalleFacturaInline(admin.TabularInline):
    model = DetalleFactura
    extra = 1  # Número de detalles de factura a mostrar como formularios vacíos al principio

    def has_add_permission(self, request, obj=None):
        return (obj is None or obj.estado == 'borrador') and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return (obj is None or obj.estado == 'borrador') and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return (obj is None or obj.estado == 'borrador') and super().has_delete_permission(request, obj)

# Registrar form1h
class form1hAdmin(admin.ModelAdmin):
    list_display = ('numero_factura', 'proveedor', 'fecha_factura', 'fecha_creacion', 'fecha_actualizacion')
    search_fields = ('numero_factura', 'proveedor__nombre')
    list_filter = ('fecha_creacion', 'fecha_actualizacion', 'proveedor')
    inlines = [DetalleFacturaInline]

    def get_readonly_fields(self, request, obj=None):
        return ['estado']

    def has_delete_permission(self, request, obj=None):
        return (obj is None or obj.estado == 'borrador') and super().has_delete_permission(request, obj)

    def get_actions(self, request):
        acciones = super().get_actions(request)
        acciones.pop('delete_selected', None)
        return acciones


admin.site.register(form1h, form1hAdmin)


# Configuración para el modelo Requerimiento
class RequerimientoAdmin(admin.ModelAdmin):
    list_display = ('id', 'departamento', 'creado_por', 'fecha_creacion', 'estado')
    search_fields = ('departamento__nombre', 'creado_por__username', 'estado')
    list_filter = ('estado', 'fecha_creacion', 'departamento')
    date_hierarchy = 'fecha_creacion'

    def estado(self, obj):
        return obj.get_estado_display()  # Muestra el estado con su representación legible

admin.site.register(Requerimiento, RequerimientoAdmin)



class DivisionAlmacenAdmin(admin.ModelAdmin):
    list_display = ('nombre', 'activa', 'creado_por', 'fecha_creacion')
    search_fields = ('nombre', 'descripcion')
    list_filter = ('activa', 'fecha_creacion')

class DivisionUbicacionAdmin(admin.ModelAdmin):
    list_display = ('division', 'ubicacion', 'activa', 'fecha_asignacion')
    search_fields = ('division__nombre', 'ubicacion__nombre')
    list_filter = ('activa', 'division')

class DivisionArticuloAdmin(admin.ModelAdmin):
    list_display = ('division', 'articulo', 'cantidad_asignada', 'activo', 'fecha_asignacion')
    search_fields = ('division__nombre', 'articulo__codigo', 'articulo__nombre')
    list_filter = ('activo', 'division', 'fecha_asignacion')

class DivisionArticuloUbicacionAdmin(admin.ModelAdmin):
    list_display = ('division_articulo', 'ubicacion', 'cantidad_asignada', 'cantidad_reservada', 'cantidad_consumida', 'activo')
    search_fields = ('division_articulo__division__nombre', 'division_articulo__articulo__codigo', 'ubicacion__nombre')
    list_filter = ('activo', 'ubicacion')

admin.site.register(DivisionAlmacen, DivisionAlmacenAdmin)
admin.site.register(DivisionUbicacion, DivisionUbicacionAdmin)
admin.site.register(DivisionArticulo, DivisionArticuloAdmin)
admin.site.register(DivisionArticuloUbicacion, DivisionArticuloUbicacionAdmin)
