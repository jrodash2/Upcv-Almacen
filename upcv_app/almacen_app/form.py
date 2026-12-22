from .formatos_cantidades import cantidad_formato
from django import forms
from django.contrib.auth.models import User, Group
from django.forms import CheckboxInput, DateInput, inlineformset_factory, modelformset_factory
from django.core.exceptions import ValidationError
from .models import DetalleFactura, Ubicacion, Perfil, UnidadDeMedida, Proveedor, Departamento, Categoria, Articulo, Departamento, Kardex, AsignacionDetalleFactura, Movimiento, FraseMotivacional, Serie, form1h, Dependencia, Programa, ReversionMovimiento, UsuarioDepartamento

from django.db.models import Sum, F, Value, Q
from django.db.models.functions import Coalesce



from django import forms
from .models import Institucion

from django.core.exceptions import ValidationError

class InstitucionForm(forms.ModelForm):
    pagina_web = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control'}),
        help_text='Ingrese URL que comience con www., sin http/https.'
    )

    class Meta:
        model = Institucion
        fields = ['nombre', 'direccion', 'telefono', 'pagina_web', 'logo', 'logo2']
        widgets = {
            'nombre': forms.TextInput(attrs={'class': 'form-control'}),
            'direccion': forms.TextInput(attrs={'class': 'form-control'}),
            'telefono': forms.TextInput(attrs={'class': 'form-control'}),
            # 'pagina_web': forms.URLInput(attrs={'class': 'form-control'}),  # quitamos este
            'logo': forms.ClearableFileInput(attrs={'class': 'form-control'}),
            'logo2': forms.ClearableFileInput(attrs={'class': 'form-control'}),
        }

    def clean_pagina_web(self):
        url = self.cleaned_data.get('pagina_web')
        if url:
            if not url.startswith('www.'):
                raise ValidationError('La URL debe comenzar con "www."')
            # Añadimos http:// para que sea una URL válida
            url = 'http://' + url
        return url



class UserCreateForm(forms.ModelForm):
    new_password = forms.CharField(
        widget=forms.PasswordInput(attrs={'class': 'form-control'}),
        required=True,
        label="Contraseña"
    )
    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={'class': 'form-control'}),
        required=True,
        label="Confirmar Contraseña"
    )
    group = forms.ModelChoiceField(
        queryset=Group.objects.all(),
        required=True,
        widget=forms.Select(attrs={'class': 'form-control'})
    )
    foto = forms.ImageField(
        required=False,
        widget=forms.ClearableFileInput(attrs={'class': 'form-control'})
    )

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'email']
        widgets = {
            'username': forms.TextInput(attrs={'class': 'form-control'}),
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
        }

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get('new_password')
        confirm = cleaned_data.get('confirm_password')

        if password != confirm:
            raise forms.ValidationError("Las contraseñas no coinciden.")
        return cleaned_data
    
class UserEditForm(forms.ModelForm):
    group = forms.ModelChoiceField(
        queryset=Group.objects.all(),
        required=False,
        label="Grupo",
        widget=forms.Select(attrs={'class': 'form-control'})
    )

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'email']
        widgets = {
            'username': forms.TextInput(attrs={'class': 'form-control', 'readonly': 'readonly'}),
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].required = False
        if self.instance and self.instance.pk:
            groups = self.instance.groups.all()
            if groups.exists():
                self.fields['group'].initial = groups.first()



class ArticuloChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        categoria = obj.categoria.nombre if obj.categoria else 'S/C'
        renglon = obj.renglon_presupuestario or 'S/R'
        disponible = getattr(obj, 'cantidad_disponible', None)
        texto = f"{obj.codigo} - {obj.nombre} — Categoría: {categoria} — Renglón: {renglon}"
        if disponible is not None:
            texto += f" — Disponible: {disponible}"
        return texto


class AsignacionDetalleFacturaForm(forms.ModelForm):
    articulo = ArticuloChoiceField(
        queryset=Articulo.objects.none(),  # Inicialmente vacío, se llenará en __init__
        label='Artículo'
    )
    destino = forms.ModelChoiceField(
        queryset=Departamento.objects.all(),
        label='Departamento'
    )

    class Meta:
        model = AsignacionDetalleFactura
        fields = ['articulo', 'cantidad_asignada', 'destino', 'descripcion']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        from .disponibilidad import resumen_global_articulo
        ids = [a.pk for a in Articulo.objects.filter(detalles_factura__form1h__estado='confirmado').distinct()
               if resumen_global_articulo(a)['disponible_para_division'] > 0]
        self.fields['articulo'].queryset = Articulo.objects.filter(pk__in=ids)
        self.fields['cantidad_asignada'].min_value = 1
        self.fields['cantidad_asignada'].widget.attrs.update({'min': 1, 'step': 1})

        for field in self.fields.values():
            field.widget.attrs.update({'class': 'form-control'})

    def clean(self):
        from .disponibilidad import resumen_global_articulo
        cleaned = super().clean()
        articulo = cleaned.get('articulo')
        cantidad = cleaned.get('cantidad_asignada')
        if cantidad is not None and cantidad <= 0:
            self.add_error('cantidad_asignada', 'La cantidad debe ser mayor a cero.')
        elif articulo and cantidad is not None:
            saldo = resumen_global_articulo(articulo)['disponible_para_division']
            if cantidad > saldo:
                self.add_error('cantidad_asignada',
                    f'No puede asignar más de la existencia disponible ({cantidad_formato(saldo)}).')
        return cleaned

    def save(self, commit=True):
        from django.db import transaction
        from .disponibilidad import resumen_global_articulo
        # La validación del navegador no protege de una confirmación concurrente.
        with transaction.atomic():
            Articulo.objects.select_for_update().get(pk=self.instance.articulo_id)
            saldo = resumen_global_articulo(self.instance.articulo)['disponible_para_division']
            if self.instance.cantidad_asignada <= 0 or self.instance.cantidad_asignada > saldo:
                raise ValidationError('No puede asignar más de la existencia disponible del artículo.')
            return super().save(commit=commit)

class DetalleFacturaForm(forms.ModelForm):
    class Meta:
        model = DetalleFactura
        fields = ['articulo', 'cantidad', 'precio_unitario', 'fecha_vencimiento', 'folio_inventario', 'nomenclatura']
        widgets = {
            'articulo': forms.Select(attrs={'class': 'form-control'}),
            'cantidad': forms.NumberInput(attrs={'class': 'form-control'}),
            'precio_unitario': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01'}),
            'folio_inventario': forms.TextInput(attrs={'placeholder': 'Folio Inventario', 'class': 'form-control'}),
            'nomenclatura': forms.TextInput(attrs={'placeholder': 'Nomenclatura de Cuentas', 'class': 'form-control'}),
            'fecha_vencimiento': forms.DateInput(attrs={
                'class': 'form-control',
                'type': 'date'  # input tipo fecha en HTML5
            }),
        }

    def __init__(self, *args, **kwargs):
        form1h_instance = kwargs.pop('form1h_instance', None)  # Obtener form1h desde la vista
        super(DetalleFacturaForm, self).__init__(*args, **kwargs)
        if form1h_instance:
            self.instance.form1h = form1h_instance  # Asignar el form1h automáticamente

    def clean(self):
        cleaned_data = super().clean()
        articulo = cleaned_data.get('articulo')
        fecha_vencimiento = cleaned_data.get('fecha_vencimiento')

        if articulo and articulo.requiere_vencimiento and not fecha_vencimiento:
            self.add_error('fecha_vencimiento', 'Este artículo requiere una fecha de vencimiento.')

class SerieForm(forms.ModelForm):
    class Meta:
        model = Serie
        fields = ['serie', 'numero_inicial', 'numero_final', 'activo']
        widgets = {
            'serie': forms.TextInput(attrs={
                'placeholder': 'Código de la serie',
                'class': 'form-control'
            }),
            'numero_inicial': forms.NumberInput(attrs={
                'placeholder': 'Número inicial',
                'class': 'form-control'
            }),
            'numero_final': forms.NumberInput(attrs={
                'placeholder': 'Número final',
                'class': 'form-control'
            }),
            'activo': forms.CheckboxInput(attrs={
                'class': 'form-check-input'
            }),
        }

    def __init__(self, *args, **kwargs):
        super(SerieForm, self).__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            if not isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs['class'] = field.widget.attrs.get('class', '') + ' form-control'

class Form1hForm(forms.ModelForm):
    class Meta:
        model = form1h
        fields = [
            'proveedor', 'nit_proveedor', 'proveedor_nombre', 'telefono_proveedor',
            'direccion_proveedor', 'numero_factura', 'dependencia', 'programa',
            'orden_compra', 'patente', 'fecha_factura'
        ]
        error_messages = {
            'numero_factura': {'unique': 'Ya existe un Formulario 1H con este número de factura.'},
        }
        widgets = {
            'proveedor': forms.Select(attrs={'class': 'form-control'}),
            'nit_proveedor': forms.TextInput(attrs={'placeholder': 'NIT del proveedor', 'class': 'form-control'}),
            'proveedor_nombre': forms.TextInput(attrs={'placeholder': 'Nombre del proveedor', 'class': 'form-control'}),
            'telefono_proveedor': forms.TextInput(attrs={'placeholder': 'Teléfono del proveedor', 'class': 'form-control'}),
            'direccion_proveedor': forms.TextInput(attrs={'placeholder': 'Dirección del proveedor', 'class': 'form-control'}),
            'numero_factura': forms.TextInput(attrs={'placeholder': 'Número de factura', 'class': 'form-control'}),
            'dependencia': forms.Select(attrs={'class': 'form-control'}),
            'programa': forms.Select(attrs={'class': 'form-control'}),
            'orden_compra': forms.TextInput(attrs={'placeholder': 'Orden de compra', 'class': 'form-control'}),
            'patente': forms.TextInput(attrs={'placeholder': 'Patente', 'class': 'form-control'}),
            'fecha_factura': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            
        }


    def __init__(self, *args, **kwargs):
        super(Form1hForm, self).__init__(*args, **kwargs)

        self.fields['dependencia'].queryset = Dependencia.objects.order_by('id')
        self.fields['programa'].queryset = Programa.objects.order_by('id')

        if not self.is_bound and not self.instance.pk:
            if not self.initial.get('dependencia'):
                self.fields['dependencia'].initial = (
                    self.fields['dependencia'].queryset.order_by('id').first()
                )

            if not self.initial.get('programa'):
                self.fields['programa'].initial = (
                    self.fields['programa'].queryset.order_by('id').first()
                )

        for field in self.fields.values():
            field.widget.attrs['class'] = field.widget.attrs.get('class', '') + ' form-control'


class ReversionMovimientoForm(forms.ModelForm):
    class Meta:
        model = ReversionMovimiento
        fields = ['justificacion']
        error_messages = {
            'justificacion': {
                'required': 'Debe ingresar una justificación para realizar la reversión.',
            },
        }
        widgets = {
            'justificacion': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 5,
                'minlength': 10,
                'placeholder': 'Explique el motivo de la reversión',
            }),
        }

    def clean_justificacion(self):
        justificacion = (self.cleaned_data.get('justificacion') or '').strip()
        if not justificacion:
            raise ValidationError(
                'Debe ingresar una justificación para realizar la reversión.'
            )
        if len(justificacion) < 10:
            raise ValidationError('La justificación debe tener al menos 10 caracteres.')
        return justificacion

class DepartamentoForm(forms.ModelForm):
    class Meta:
        model = Departamento
        fields = ['id_departamento', 'nombre', 'descripcion']
        widgets = {
            'id_departamento': forms.TextInput(attrs={'placeholder': 'ID del departamento', 'class': 'form-control'}),
            'nombre': forms.TextInput(attrs={'placeholder': 'Nombre del departamento', 'class': 'form-control'}),
            'descripcion': forms.Textarea(attrs={'placeholder': 'Descripción del departamento', 'rows': 4, 'cols': 40, 'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super(DepartamentoForm, self).__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = field.widget.attrs.get('class', '') + ' form-control'


class ArticuloForm(forms.ModelForm):
    class Meta:
        model = Articulo
        fields = ['codigo', 'nombre', 'renglon_presupuestario', 'categoria', 'unidad_medida', 'ubicacion', 'requiere_vencimiento', 'requiere_inventario_individual']  # ✅ campo agregado
        widgets = {
            'codigo': forms.TextInput(attrs={'placeholder': 'Ejemplo: SUM-001, INS-010, MAT-025', 'class': 'form-control'}),
            'nombre': forms.TextInput(attrs={'placeholder': 'Nombre del artículo', 'class': 'form-control'}),
            'renglon_presupuestario': forms.TextInput(attrs={'placeholder': 'Ejemplo: 211, 231, 267', 'class': 'form-control'}),
            'categoria': forms.Select(attrs={'class': 'form-select'}),
            'unidad_medida': forms.Select(attrs={'class': 'form-select'}),
            'ubicacion': forms.Select(attrs={'class': 'form-select'}),
            # No se necesita widget personalizado para el checkbox
        }

    def __init__(self, *args, **kwargs):
        super(ArticuloForm, self).__init__(*args, **kwargs)

        if 'categoria' in self.fields:
            self.fields['categoria'].empty_label = 'Seleccione una categoría'
        if 'codigo' in self.fields:
            self.fields['codigo'].label = 'Código'
            self.fields['codigo'].help_text = 'Código único que identifica el artículo en el sistema.'
            self.fields['codigo'].required = True

        for field_name, field in self.fields.items():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs['class'] = 'form-check-input'
            elif isinstance(field.widget, forms.Select):
                field.widget.attrs['class'] = 'form-select'
            else:
                field.widget.attrs['class'] = 'form-control'

    def clean_codigo(self):
        codigo = (self.cleaned_data.get('codigo') or '').strip().upper()
        if not codigo:
            raise forms.ValidationError('Este campo es obligatorio.')

        qs = Articulo.objects.filter(codigo__iexact=codigo)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError('Ya existe un artículo registrado con este código.')
        return codigo


class ProveedorForm(forms.ModelForm):
    class Meta:
        model = Proveedor
        fields = ['nombre', 'direccion', 'telefono', 'email', 'nit']
        widgets = {
            'nombre': forms.TextInput(attrs={'placeholder': 'Nombre del proveedor', 'class': 'form-control'}),
            'direccion': forms.TextInput(attrs={'placeholder': 'Dirección del proveedor', 'class': 'form-control'}),
            'telefono': forms.TextInput(attrs={'placeholder': 'Teléfono del proveedor', 'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'placeholder': 'Email del proveedor', 'class': 'form-control'}),
            'nit': forms.TextInput(attrs={'placeholder': 'NIT del proveedor', 'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super(ProveedorForm, self).__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = field.widget.attrs.get('class', '') + ' form-control'


class CategoriaForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ['nombre', 'descripcion']
        widgets = {
            'nombre': forms.TextInput(attrs={'placeholder': 'Nombre de la categoría', 'class': 'form-control'}),
            'descripcion': forms.Textarea(attrs={'placeholder': 'Descripción de la categoría', 'rows': 4, 'cols': 40, 'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super(CategoriaForm, self).__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = field.widget.attrs.get('class', '') + ' form-control'


class UnidadDeMedidaForm(forms.ModelForm):
    class Meta:
        model = UnidadDeMedida
        fields = ['nombre', 'simbolo']
        widgets = {
            'nombre': forms.TextInput(attrs={'placeholder': 'Nombre de la unidad', 'class': 'form-control'}),
            'simbolo': forms.TextInput(attrs={'placeholder': 'Símbolo de la unidad', 'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super(UnidadDeMedidaForm, self).__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = field.widget.attrs.get('class', '') + ' form-control'


class UbicacionForm(forms.ModelForm):
    class Meta:
        model = Ubicacion
        fields = ['nombre', 'descripcion', 'activo']  # Ensure 'activo' is included
        widgets = {
            'descripcion': forms.Textarea(attrs={'placeholder': 'Descripcion de la ubicacion','rows': 4, 'cols': 40}),
            'nombre': forms.TextInput(attrs={'placeholder': 'Nombre de la ubicacion', 'class': 'form-control'}),
            'activo': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super(UbicacionForm, self).__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs['class'] = field.widget.attrs.get('class', '') + ' form-control'


class UserForm(forms.ModelForm):
    new_password = forms.CharField(
        required=True, 
        widget=forms.PasswordInput, 
        label="Contraseña"
    )
    confirm_password = forms.CharField(
        required=True, 
        widget=forms.PasswordInput, 
        label="Confirmar Contraseña"
    )
    group = forms.ModelChoiceField(queryset=Group.objects.all(), required=True, label="Grupo")
    foto = forms.ImageField(required=False, label="Foto de perfil")  # Agregamos el campo aquí

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'email']

    def __init__(self, *args, **kwargs):
        super(UserForm, self).__init__(*args, **kwargs)

        for field in self.fields.values():
            field.widget.attrs['class'] = field.widget.attrs.get('class', '') + ' form-control'

        # Mostrar foto existente si está editando
        if self.instance.pk:
            try:
                self.fields['foto'].initial = self.instance.perfil.foto
            except Perfil.DoesNotExist:
                pass

    def clean(self):
        cleaned_data = super().clean()
        password = cleaned_data.get("new_password")
        confirm_password = cleaned_data.get("confirm_password")

        if password and confirm_password and password != confirm_password:
            raise ValidationError("Las contraseñas no coinciden.")
        
        return cleaned_data

    def save(self, commit=True):
        user = super().save(commit=False)

        if self.cleaned_data.get("new_password"):
            user.set_password(self.cleaned_data["new_password"])

        if commit:
            user.save()
            user.groups.set([self.cleaned_data['group']])
            # Guardar o crear perfil
            foto = self.cleaned_data.get('foto')
            perfil, created = Perfil.objects.get_or_create(user=user)
            if foto:
                perfil.foto = foto
                perfil.save()

        return user
    def __init__(self, *args, **kwargs):
        super(UserForm, self).__init__(*args, **kwargs)
        
        
        # Agregar la clase 'form-control' a todos los campos del formulario
        for field in self.fields.values():
            field.widget.attrs['class'] = field.widget.attrs.get('class', '') + ' form-control'
            

class UsuarioDepartamentoForm(forms.ModelForm):
    class Meta:
        model = UsuarioDepartamento
        fields = ['usuario', 'departamento']
        widgets = {
            'usuario': forms.Select(attrs={'class': 'form-control'}),
            'departamento': forms.Select(attrs={'class': 'form-control'}),
        }
        
class PerfilForm(forms.ModelForm):
    class Meta:
        model = Perfil
        fields = ['foto']
        widgets = {
            'foto': forms.ClearableFileInput(attrs={'class': 'form-control'}),
        }
        
from django import forms
from .models import Requerimiento, DetalleRequerimiento, AsignacionDetalleFactura, SolicitudRequerimiento, DetalleSolicitudRequerimiento

class RequerimientoForm(forms.ModelForm):
    class Meta:
        model = Requerimiento
        fields = ['departamento', 'motivo']

    def __init__(self, *args, **kwargs):
        usuario = kwargs.pop('usuario', None)
        super().__init__(*args, **kwargs)

        if usuario:
            # Filtra los departamentos asignados al usuario
            self.fields['departamento'].queryset = Departamento.objects.filter(
                usuariodepartamento__usuario=usuario
            )
        else:
            # En caso de que no se pase el usuario (fallback)
            self.fields['departamento'].queryset = Departamento.objects.none()

        self.fields['departamento'].widget.attrs.update({'class': 'form-control'})
        self.fields['motivo'].widget.attrs.update({'class': 'form-control'})

class DependenciaForm(forms.ModelForm):
    class Meta:
        model = Dependencia
        fields = ['nombre', 'descripcion', 'activo']
        widgets = {
            'nombre': forms.TextInput(attrs={'placeholder': 'Nombre de la dependencia', 'class': 'form-control'}),
            'descripcion': forms.Textarea(attrs={'placeholder': 'Descripción de la dependencia', 'class': 'form-control', 'rows': 3}),
            'activo': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super(DependenciaForm, self).__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name != 'activo':
                field.widget.attrs['class'] = field.widget.attrs.get('class', '') + ' form-control'

class ProgramaForm(forms.ModelForm):
    class Meta:
        model = Programa
        fields = ['nombre', 'descripcion', 'activo']
        widgets = {
            'nombre': forms.TextInput(attrs={'placeholder': 'Nombre del programa', 'class': 'form-control'}),
            'descripcion': forms.Textarea(attrs={'placeholder': 'Descripción del programa', 'class': 'form-control', 'rows': 3}),
            'activo': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super(ProgramaForm, self).__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name != 'activo':  # No aplicar form-control al checkbox
                field.widget.attrs['class'] = field.widget.attrs.get('class', '') + ' form-control'

class DetalleRequerimientoForm(forms.ModelForm):
    articulo = ArticuloChoiceField(queryset=Articulo.objects.all())

    class Meta:
        model = DetalleRequerimiento
        fields = ['articulo', 'cantidad', 'observacion']

    def __init__(self, *args, **kwargs):
        departamento = kwargs.pop('departamento', None)
        super().__init__(*args, **kwargs)
        if departamento:
            self.fields['articulo'].queryset = Articulo.objects.filter(
                asignaciondetallefactura__destino=departamento
            ).distinct()

from django.forms import BaseModelFormSet
from collections import defaultdict
from decimal import Decimal

class BaseDetalleRequerimientoFormSet(BaseModelFormSet):
    def __init__(self, *args, **kwargs):
        self.articulos_permitidos = kwargs.pop('articulos_permitidos', None)
        super().__init__(*args, **kwargs)

    def _construct_form(self, i, **kwargs):
        kwargs['articulos_permitidos'] = self.articulos_permitidos
        return super()._construct_form(i, **kwargs)

DetalleRequerimientoFormSet = modelformset_factory(
    DetalleRequerimiento,
    form=DetalleRequerimientoForm,
    formset=BaseDetalleRequerimientoFormSet,
    extra=1,
    can_delete=True
)


from .categorias_solicitud import filtrar_por_tipos, tipo_categoria, MENSAJE_TIPOS, MENSAJE_JUSTIFICACION


class SolicitudRequerimientoForm(forms.ModelForm):
    tipos_solicitud = forms.MultipleChoiceField(
        choices=SolicitudRequerimiento.TIPO_SOLICITUD_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        required=True,
        label="Tipo de solicitud",
        error_messages={'required': MENSAJE_TIPOS},
    )

    class Meta:
        model = SolicitudRequerimiento
        fields = ['departamento', 'tipos_solicitud', 'justificacion']
        labels = {
            'justificacion': 'Justificación',
        }

    def __init__(self, *args, **kwargs):
        usuario = kwargs.pop('usuario', None)
        super().__init__(*args, **kwargs)
        self.fields['justificacion'].required = True
        self.fields['justificacion'].error_messages['required'] = MENSAJE_JUSTIFICACION
        if usuario:
            self.fields['departamento'].queryset = Departamento.objects.filter(
                usuariodepartamento__usuario=usuario
            ).distinct()
        if self.instance and self.instance.pk:
            self.fields['tipos_solicitud'].initial = self.instance.get_tipos_list()
        for name, field in self.fields.items():
            if name == 'tipos_solicitud':
                field.widget.attrs.update({'class': 'form-check-input tipo-solicitud-checkbox'})
            elif isinstance(field.widget, forms.Select):
                field.widget.attrs.update({'class': 'form-select'})
            elif isinstance(field.widget, forms.Textarea):
                field.widget.attrs.update({'class': 'form-control', 'rows': 3})
            else:
                field.widget.attrs.update({'class': 'form-control'})
            field.widget.attrs.setdefault('placeholder', field.label or '')

    def clean_tipos_solicitud(self):
        tipos = self.cleaned_data.get('tipos_solicitud') or []
        if not tipos:
            raise forms.ValidationError(MENSAJE_TIPOS)
        return tipos

    def clean_justificacion(self):
        justificacion = (self.cleaned_data.get('justificacion') or '').strip()
        if not justificacion:
            raise forms.ValidationError(MENSAJE_JUSTIFICACION)
        return justificacion

    def save(self, commit=True):
        solicitud = super().save(commit=False)
        tipos = self.cleaned_data.get('tipos_solicitud') or []
        solicitud.tipos_solicitud = ','.join(tipos)
        solicitud.tipo_solicitud = tipos[0] if tipos else solicitud.tipo_solicitud
        if commit:
            solicitud.save()
            self.save_m2m()
        return solicitud


class DetalleSolicitudRequerimientoForm(forms.ModelForm):
    class ArticuloAsignadoChoiceField(forms.ModelChoiceField):
        def label_from_instance(self, obj):
            categoria = obj.categoria.nombre if obj.categoria else 'S/C'
            renglon = obj.renglon_presupuestario or 'S/R'
            disponible = getattr(obj, 'cantidad_disponible', None)
            texto = f"{obj.codigo} - {obj.nombre} — Categoría: {categoria} — Renglón: {renglon}"
            if disponible is not None:
                texto += f" — Disponible: {disponible}"
            return texto

    articulo = ArticuloAsignadoChoiceField(queryset=Articulo.objects.none())
    origen = forms.ChoiceField(required=False, label='Origen / asignación',
                               widget=forms.Select(attrs={'class': 'form-select select-origen'}))

    class Meta:
        model = DetalleSolicitudRequerimiento
        fields = ['articulo', 'cantidad']

    def __init__(self, *args, **kwargs):
        self.departamento = kwargs.pop('departamento', None)
        self.stock_disponible = kwargs.pop('stock_disponible', {})
        self.tipos_solicitud = kwargs.pop('tipos_solicitud', [])
        fuentes = kwargs.pop('fuentes', None)
        super().__init__(*args, **kwargs)
        from .disponibilidad import fuentes_departamento
        self.fuentes = fuentes if fuentes is not None else {fila['fuente']: fila for fila in fuentes_departamento(self.departamento)}
        self.fields['origen'].choices = [('', 'Seleccione origen')] + [
            (key, f"{fila['origen']} {fila['division'] or ''} · Asignación {fila['asignacion'].pk} · Disponible {cantidad_formato(fila['disponible'])}")
            for key, fila in self.fuentes.items()
        ]
        if self.departamento:
            articulos = Articulo.objects.filter(
                id__in={fila['articulo'].pk for fila in self.fuentes.values()}, activo=True
            )
            # The field validates identity/authorization against the full assigned
            # queryset; the widget offers only selected categories with availability.
            articulos = articulos.select_related('categoria').distinct().order_by('nombre')
            self.fields['articulo'].queryset = articulos
            permitidos = filtrar_por_tipos(articulos, self.tipos_solicitud).filter(
                pk__in=[pk for pk, cantidad in self.stock_disponible.items() if cantidad > 0])
            self.fields['articulo'].choices = [('', '---------')] + [
                (articulo.pk, self.fields['articulo'].label_from_instance(articulo))
                for articulo in permitidos
            ]
        self.fields['articulo'].widget.attrs.update({
            'class': 'form-select rounded-3 select-articulo'
        })
        self.fields['cantidad'].widget.attrs.update({
            'class': 'form-control rounded-3 cantidad-solicitada',
            'min': '1',
            'placeholder': 'Cantidad'
        })

    def clean_articulo(self):
        articulo = self.cleaned_data.get('articulo')
        if articulo and articulo.id not in {fila['articulo'].pk for fila in self.fuentes.values()}:
            raise forms.ValidationError("El artículo seleccionado no está asignado a la ubicación actual.")
        if articulo and tipo_categoria(articulo.categoria.nombre if articulo.categoria else '') not in self.tipos_solicitud:
            categoria = articulo.categoria.nombre if articulo.categoria else 'Sin categoría'
            raise forms.ValidationError(
                f'El artículo {articulo.codigo} - {articulo.nombre} pertenece a {categoria} '
                'y no corresponde al tipo de solicitud seleccionado.')
        return articulo

    def clean(self):
        cleaned_data = super().clean()
        articulo = cleaned_data.get('articulo')
        cantidad = cleaned_data.get('cantidad')
        if cantidad is not None and cantidad <= 0:
            raise forms.ValidationError("La cantidad solicitada debe ser mayor a cero.")
        if articulo and cantidad:
            from .disponibilidad import mensaje_saldo
            key = cleaned_data.get('origen')
            candidatas = [fila for fila in self.fuentes.values() if fila['articulo'].pk == articulo.pk]
            if not key and len(candidatas) == 1:
                # Compatibilidad con formularios antiguos solo cuando no hay ambigüedad.
                key = candidatas[0]['fuente']
                cleaned_data['origen'] = key
            fila = self.fuentes.get(key)
            if not fila or fila['articulo'].pk != articulo.pk:
                self.add_error('origen', 'Seleccione una asignación autorizada del artículo y departamento.')
            elif Decimal(cantidad) > fila['disponible']:
                self.add_error('cantidad', mensaje_saldo(fila, Decimal(cantidad)))
        return cleaned_data


class BaseDetalleSolicitudRequerimientoFormSet(BaseModelFormSet):
    def __init__(self, *args, **kwargs):
        self.departamento = kwargs.pop('departamento', None)
        self.stock_disponible = kwargs.pop('stock_disponible', {})
        self.tipos_solicitud = kwargs.pop('tipos_solicitud', [])
        from .disponibilidad import fuentes_departamento
        self.fuentes = {fila['fuente']: fila for fila in fuentes_departamento(self.departamento)}
        super().__init__(*args, **kwargs)

    def get_form_kwargs(self, index):
        kwargs = super().get_form_kwargs(index)
        kwargs['departamento'] = self.departamento
        kwargs['stock_disponible'] = self.stock_disponible
        kwargs['tipos_solicitud'] = self.tipos_solicitud
        kwargs['fuentes'] = self.fuentes
        return kwargs

    def clean(self):
        super().clean()
        acumulado = defaultdict(Decimal)
        tiene_detalles = False

        for form in self.forms:
            if not getattr(form, 'cleaned_data', None):
                continue
            if form.cleaned_data.get('DELETE'):
                continue

            articulo = form.cleaned_data.get('articulo')
            cantidad = form.cleaned_data.get('cantidad')

            if not articulo and not cantidad:
                continue

            if articulo and cantidad:
                tiene_detalles = True
                acumulado[form.cleaned_data.get('origen')] += Decimal(cantidad)

        if not tiene_detalles:
            raise forms.ValidationError("Debe agregar al menos un artículo a la solicitud.")

        from .disponibilidad import mensaje_saldo
        fuentes = self.fuentes
        for key, cantidad_total in acumulado.items():
            fila = fuentes.get(key)
            if fila and cantidad_total > fila['disponible']:
                raise forms.ValidationError(mensaje_saldo(fila, cantidad_total))


DetalleSolicitudRequerimientoFormSet = modelformset_factory(
    DetalleSolicitudRequerimiento,
    form=DetalleSolicitudRequerimientoForm,
    formset=BaseDetalleSolicitudRequerimientoFormSet,
    extra=1,
    can_delete=True
)

from .models import DivisionAlmacen, DivisionUbicacion, DivisionArticulo, DivisionArticuloUbicacion

def _division_articulo_label(articulo):
    codigo = articulo.codigo or 'SIN-CODIGO'
    renglon = articulo.renglon_presupuestario or 'S/R'
    return f"{codigo} | Renglón: {renglon} | {articulo.nombre}"


class DivisionAlmacenForm(forms.ModelForm):
    class Meta:
        model = DivisionAlmacen
        fields = ['nombre', 'descripcion', 'activa']
        widgets = {
            'nombre': forms.TextInput(attrs={'class': 'form-control'}),
            'descripcion': forms.Textarea(attrs={'class': 'form-control', 'rows': 4}),
            'activa': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

class DivisionUbicacionForm(forms.ModelForm):
    class Meta:
        model = DivisionUbicacion
        fields = ['ubicacion', 'activa']
        widgets = {
            'ubicacion': forms.Select(attrs={'class': 'form-select'}),
            'activa': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

class DivisionArticuloForm(forms.ModelForm):
    class Meta:
        model = DivisionArticulo
        fields = ['articulo', 'cantidad_asignada', 'observacion', 'activo']
        widgets = {
            'articulo': forms.Select(attrs={'class': 'form-select articulo-search-select'}),
            'cantidad_asignada': forms.NumberInput(attrs={'class': 'form-control', 'min': '0.01', 'step': '0.01'}),
            'observacion': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'activo': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['articulo'].label_from_instance = _division_articulo_label

class DivisionArticuloUbicacionForm(forms.ModelForm):
    class Meta:
        model = DivisionArticuloUbicacion
        fields = ['cantidad_asignada']
        widgets = {
            'cantidad_asignada': forms.NumberInput(attrs={'class': 'form-control', 'min': '0.01', 'step': '0.01'}),
        }

class AutoAsignacionDivisionForm(forms.Form):
    cantidad = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal('0.01'),
        widget=forms.NumberInput(attrs={'class': 'form-control', 'min': '0.01', 'step': '0.01'})
    )


class TransferirSeccionDivisionForm(forms.Form):
    asignacion = forms.IntegerField(
        min_value=1, label='Sección y asignación de origen', widget=forms.Select(attrs={'class': 'form-select'}),
    )
    division = forms.IntegerField(
        min_value=1, label='División de destino', widget=forms.Select(attrs={'class': 'form-select'}),
    )
    cantidad = forms.IntegerField(
        min_value=1, max_value=2147483647, widget=forms.NumberInput(attrs={'class': 'form-control'}),
    )
    motivo = forms.CharField(
        max_length=500, widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
    )
    operacion = forms.UUIDField(widget=forms.HiddenInput())


class LiberarStockDivisionForm(forms.Form):
    cantidad = forms.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    justificacion = forms.CharField(max_length=2000, strip=True)
    operacion = forms.UUIDField()
