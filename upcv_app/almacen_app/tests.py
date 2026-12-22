from datetime import date, datetime, timezone as datetime_timezone
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .form import Form1hForm, ReversionMovimientoForm
from .models import (
    Articulo,
    Dependencia,
    DetalleFactura,
    Kardex,
    Programa,
    ReversionMovimiento,
    Serie,
    form1h,
)
from .templatetags.moneda_filters import fecha_corta, quetzales
from .views import _procesar_movimientos_kardex


class Form1hFormTests(TestCase):
    def test_preselecciona_primera_dependencia_y_programa_disponibles(self):
        primera_dependencia = Dependencia.objects.create(
            nombre="Primera", activo=False
        )
        Dependencia.objects.create(nombre="Segunda")
        primera_programa = Programa.objects.create(nombre="Primero", activo=False)
        Programa.objects.create(nombre="Segundo")

        formulario = Form1hForm()

        self.assertEqual(
            formulario.fields["dependencia"].initial, primera_dependencia
        )
        self.assertEqual(formulario.fields["programa"].initial, primera_programa)

    def test_muestra_todas_las_opciones_disponibles(self):
        dependencia_inactiva = Dependencia.objects.create(
            nombre="Inactiva", activo=False
        )
        dependencia_activa = Dependencia.objects.create(nombre="Activa")
        programa_inactivo = Programa.objects.create(nombre="Inactivo", activo=False)
        programa_activo = Programa.objects.create(nombre="Activo")

        formulario = Form1hForm()

        self.assertEqual(
            list(formulario.fields["dependencia"].queryset),
            [dependencia_inactiva, dependencia_activa],
        )
        self.assertEqual(
            list(formulario.fields["programa"].queryset),
            [programa_inactivo, programa_activo],
        )

    def test_respeta_valores_iniciales_existentes(self):
        primera_dependencia = Dependencia.objects.create(nombre="Primera")
        dependencia_inicial = Dependencia.objects.create(nombre="Inicial")
        primer_programa = Programa.objects.create(nombre="Primero")
        programa_inicial = Programa.objects.create(nombre="Inicial")

        formulario = Form1hForm(
            initial={
                "dependencia": dependencia_inicial,
                "programa": programa_inicial,
            }
        )

        self.assertEqual(formulario.initial["dependencia"], dependencia_inicial)
        self.assertEqual(formulario.initial["programa"], programa_inicial)
        self.assertNotEqual(
            formulario.initial["dependencia"], primera_dependencia
        )
        self.assertNotEqual(formulario.initial["programa"], primer_programa)


class CrearForm1hTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = User.objects.create_user(username='crear-1h')
        cls.usuario.groups.add(Group.objects.create(name='Almacen'))
        cls.dependencia = Dependencia.objects.create(nombre='Dependencia de prueba')
        cls.programa = Programa.objects.create(nombre='Programa de prueba')
        cls.serie = Serie.objects.create(serie='F', numero_inicial=10, numero_final=20)

    def setUp(self):
        self.client.force_login(self.usuario)
        self.url = reverse('almacen:crear_form1h')
        self.datos = {
            'numero_factura': 'A193DF20-2739358621', 'dependencia': self.dependencia.pk, 'programa': self.programa.pk,
            'nit_proveedor': '1234567', 'telefono_proveedor': '12345678', 'direccion_proveedor': 'Dirección de prueba',
        }

    def test_crea_borrador_y_conserva_catalogos(self):
        respuesta = self.client.post(self.url, self.datos)
        formulario = form1h.objects.get(numero_factura=self.datos['numero_factura'])
        self.assertRedirects(respuesta, reverse('almacen:agregar_detalle_factura', args=[formulario.pk]),
                             fetch_redirect_response=False)
        self.assertEqual(formulario.estado, 'borrador')
        self.assertEqual((formulario.dependencia, formulario.programa), (self.dependencia, self.programa))
        self.assertEqual(formulario.numero_serie_completo, 'F0010')
        self.assertEqual(list(Dependencia.objects.all()), [self.dependencia])
        self.assertEqual(list(Programa.objects.all()), [self.programa])

    def test_programa_muestra_activo_al_crear_y_permite_reactivar_al_editar(self):
        nuevo = self.client.get(reverse('almacen:crear_programa'))
        self.assertContains(nuevo, 'name="activo"')
        self.assertTrue(nuevo.context['form']['activo'].value())

        Programa.objects.filter(pk=self.programa.pk).update(activo=False)
        url = reverse('almacen:editar_programa', args=[self.programa.pk])
        editar = self.client.get(url)
        self.assertContains(editar, 'name="activo"')
        self.assertFalse(editar.context['form']['activo'].value())
        respuesta = self.client.post(url, {'nombre': self.programa.nombre, 'activo': 'on'})
        self.assertRedirects(respuesta, reverse('almacen:crear_programa'))
        self.programa.refresh_from_db()
        self.assertTrue(self.programa.activo)

    def test_factura_duplicada_muestra_el_error_y_conserva_los_datos(self):
        form1h.objects.create(numero_factura=self.datos['numero_factura'])

        respuesta = self.client.post(self.url, self.datos)

        formulario = respuesta.context['form']
        self.assertTrue(formulario.has_error('numero_factura', 'unique'))
        self.assertContains(respuesta, 'Ya existe un Formulario 1H con este número de factura.')
        self.assertContains(respuesta, 'getOrCreateInstance(document.getElementById("crearForm1hModal"))')
        for campo in ('nit_proveedor', 'telefono_proveedor', 'direccion_proveedor'):
            self.assertContains(respuesta, f'value="{self.datos[campo]}"')
        self.assertEqual(form1h.objects.count(), 1)

    def test_sin_serie_activa_muestra_el_error_de_guardado(self):
        Serie.objects.filter(pk=self.serie.pk).update(activo=False)

        respuesta = self.client.post(self.url, self.datos)

        self.assertContains(respuesta, 'No hay series activas disponibles para asignar un número.')
        self.assertFalse(form1h.objects.exists())


class FormatoVisualTests(SimpleTestCase):
    def test_quetzales_usa_punto_decimal_y_coma_de_miles(self):
        casos = (
            (5, "Q5.00"),
            (50, "Q50.00"),
            (1250, "Q1,250.00"),
            (Decimal("15000.5"), "Q15,000.50"),
        )
        for valor, esperado in casos:
            with self.subTest(valor=valor):
                self.assertEqual(quetzales(valor), esperado)

    def test_quetzales_maneja_valores_vacios_o_invalidos(self):
        self.assertEqual(quetzales(None), "Q0.00")
        self.assertEqual(quetzales("no es un monto"), "Q0.00")

    def test_fecha_corta_acepta_fecha_datetime_e_iso(self):
        self.assertEqual(fecha_corta(date(2026, 9, 11)), "11/09/2026")
        self.assertEqual(
            fecha_corta(datetime(2026, 9, 11, 15, 30, tzinfo=datetime_timezone.utc)),
            "11/09/2026",
        )
        self.assertEqual(fecha_corta("2026-09-11"), "11/09/2026")

    def test_fecha_corta_conserva_valor_no_interpretable(self):
        self.assertEqual(fecha_corta(None), "")
        self.assertEqual(fecha_corta("sin fecha"), "sin fecha")


class ReversionMovimientoFormTests(SimpleTestCase):
    def test_justificacion_es_obligatoria_y_requiere_diez_caracteres(self):
        formulario_vacio = ReversionMovimientoForm(data={"justificacion": ""})
        formulario_corto = ReversionMovimientoForm(data={"justificacion": "corto"})

        self.assertFalse(formulario_vacio.is_valid())
        self.assertIn(
            "Debe ingresar una justificación para realizar la reversión.",
            formulario_vacio.errors["justificacion"],
        )
        self.assertFalse(formulario_corto.is_valid())
        self.assertIn(
            "La justificación debe tener al menos 10 caracteres.",
            formulario_corto.errors["justificacion"],
        )


class ReversionesViewsTests(TestCase):
    def setUp(self):
        administradores = Group.objects.create(name="Administrador")
        self.administrador = User.objects.create_user(
            username="admin_reversion", password="secreto"
        )
        self.administrador.groups.add(administradores)
        self.gestor = User.objects.create_user(username="gestor", password="secreto")
        self.gestor.groups.add(Group.objects.get_or_create(name="Gestor")[0])
        self.articulo = Articulo.objects.create(codigo="REV-001", nombre="Prueba")

    def ingreso_confirmado(self, cantidad):
        Serie.objects.create(serie="REV", numero_inicial=1, numero_final=100, activo=True)
        formulario = form1h.objects.create(numero_factura="REV", estado="confirmado")
        detalle = DetalleFactura.objects.create(
            articulo=self.articulo, form1h=formulario, cantidad=cantidad,
            precio_unitario=Decimal("12.10"), id_linea=1, renglon=100,
        )
        return Kardex.objects.get(fuente_factura=detalle)

    def test_administrador_revierte_ingreso_y_no_puede_repetirlo(self):
        original = self.ingreso_confirmado(10)
        self.client.force_login(self.administrador)

        respuesta = self.client.post(
            reverse("almacen:crear_reversion", args=[original.id]),
            {"justificacion": "Corrección administrativa"},
        )

        reversion = ReversionMovimiento.objects.get(movimiento_original=original)
        original.refresh_from_db()
        self.assertRedirects(
            respuesta, reverse("almacen:detalle_reversion", args=[reversion.id])
        )
        self.assertEqual(original.estado, "revertido")
        self.assertEqual(reversion.movimiento_reversion.tipo_movimiento, "SALIDA")
        self.assertEqual(reversion.movimiento_reversion.estado, "reversion")
        self.assertEqual(reversion.movimiento_reversion.saldo_actual, 0)

        respuesta_repetida = self.client.post(
            reverse("almacen:crear_reversion", args=[original.id]),
            {"justificacion": "Segundo intento inválido"},
        )
        self.assertContains(respuesta_repetida, "Este movimiento ya fue revertido.")
        self.assertEqual(ReversionMovimiento.objects.count(), 1)

    def test_reversion_de_salida_genera_ingreso(self):
        self.ingreso_confirmado(10)
        salida = Kardex.objects.create(
            articulo=self.articulo, tipo_movimiento="SALIDA", cantidad=4
        )
        self.client.force_login(self.administrador)

        self.client.post(
            reverse("almacen:crear_reversion", args=[salida.id]),
            {"justificacion": "Salida registrada por error"},
        )

        reversion = ReversionMovimiento.objects.get(movimiento_original=salida)
        self.assertEqual(reversion.movimiento_reversion.tipo_movimiento, "INGRESO")
        self.assertEqual(reversion.movimiento_reversion.saldo_actual, 10)

    def test_no_revierte_ingreso_sin_existencia_suficiente(self):
        ingreso = self.ingreso_confirmado(10)
        Kardex.objects.create(
            articulo=self.articulo, tipo_movimiento="SALIDA", cantidad=6
        )
        self.client.force_login(self.administrador)

        respuesta = self.client.post(
            reverse("almacen:crear_reversion", args=[ingreso.id]),
            {"justificacion": "Intento sin existencia suficiente"},
        )

        self.assertContains(
            respuesta,
            "No se puede revertir este ingreso porque la existencia actual del artículo no es suficiente.",
        )
        self.assertFalse(ReversionMovimiento.objects.exists())
        ingreso.refresh_from_db()
        self.assertEqual(ingreso.estado, "activo")

    def test_gestor_no_accede_a_reversiones(self):
        self.client.force_login(self.gestor)

        respuesta = self.client.get(reverse("almacen:reversiones_historial"))

        self.assertRedirects(respuesta, reverse("almacen:acceso_denegado"), target_status_code=403)

    def test_movimientos_muestra_administrador_en_original_e_inverso(self):
        self.administrador.first_name = "Julio Rene"
        self.administrador.last_name = "Rodas Hernandez"
        self.administrador.save(update_fields=["first_name", "last_name"])
        self.ingreso_confirmado(10)
        salida = Kardex.objects.create(
            articulo=self.articulo, tipo_movimiento="SALIDA", cantidad=2
        )
        self.client.force_login(self.administrador)
        self.client.post(
            reverse("almacen:crear_reversion", args=[salida.id]),
            {"justificacion": "Salida registrada por error"},
        )

        respuesta = self.client.get(reverse("almacen:reversiones_movimientos"))
        movimientos = {
            movimiento.id: movimiento for movimiento in respuesta.context["movimientos"]
        }
        reversion = ReversionMovimiento.objects.get(movimiento_original=salida)

        self.assertEqual(
            movimientos[salida.id].revertido_por,
            "Julio Rene Rodas Hernandez",
        )
        self.assertEqual(
            movimientos[reversion.movimiento_reversion_id].revertido_por,
            "Julio Rene Rodas Hernandez",
        )
        movimiento_normal = Kardex.objects.exclude(
            id__in=[salida.id, reversion.movimiento_reversion_id]
        ).get()
        self.assertEqual(movimientos[movimiento_normal.id].revertido_por, "—")
        self.assertContains(respuesta, "Julio Rene Rodas Hernandez")

    def test_movimientos_usa_username_si_administrador_no_tiene_nombre(self):
        self.ingreso_confirmado(2)
        salida = Kardex.objects.create(
            articulo=self.articulo, tipo_movimiento="SALIDA", cantidad=1
        )
        self.client.force_login(self.administrador)
        self.client.post(
            reverse("almacen:crear_reversion", args=[salida.id]),
            {"justificacion": "Salida registrada por error"},
        )

        respuesta = self.client.get(reverse("almacen:reversiones_movimientos"))

        reversion = ReversionMovimiento.objects.get(movimiento_original=salida)
        movimientos = {
            movimiento.id: movimiento for movimiento in respuesta.context["movimientos"]
        }
        self.assertEqual(
            movimientos[salida.id].revertido_por, self.administrador.username
        )
        self.assertEqual(
            movimientos[reversion.movimiento_reversion_id].revertido_por,
            self.administrador.username,
        )


class CalculoKardexConReversionesTests(TestCase):
    def setUp(self):
        self.articulo = Articulo.objects.create(codigo="TAPE", nombre='Cinta 2"')
        Serie.objects.create(
            serie="F", numero_inicial=1, numero_final=100, activo=True
        )

    def ingreso_confirmado(self, cantidad):
        formulario = form1h.objects.create(numero_factura="FACT-REV-1", estado="confirmado")
        detalle = DetalleFactura.objects.create(
            form1h=formulario,
            articulo=self.articulo,
            cantidad=cantidad,
            precio_unitario=Decimal("12.10"),
            id_linea=1,
            renglon=100,
        )
        return Kardex.objects.get(fuente_factura=detalle)

    def test_reversion_de_salida_cuadra_filas_y_totales(self):
        self.ingreso_confirmado(226)
        salida = Kardex.objects.create(
            articulo=self.articulo, tipo_movimiento="SALIDA", cantidad=2
        )
        movimiento_reversion = Kardex.objects.create(
            articulo=self.articulo,
            tipo_movimiento="INGRESO",
            cantidad=2,
            estado="reversion",
            movimiento_revertido=salida,
        )
        ReversionMovimiento.objects.create(
            movimiento_original=salida,
            movimiento_reversion=movimiento_reversion,
            tipo_reversion="SALIDA",
            articulo=self.articulo,
            cantidad=2,
            justificacion="Salida registrada por error",
            realizado_por=User.objects.create_user(username="auditor"),
        )

        movimientos, totales = _procesar_movimientos_kardex(self.articulo)

        self.assertEqual(movimientos[0].saldo_calculado, 226)
        self.assertEqual(movimientos[0].saldo_costo_total, Decimal("2734.60"))
        self.assertEqual(movimientos[1].saldo_calculado, 224)
        self.assertEqual(movimientos[1].precio_unitario, Decimal("12.10"))
        self.assertEqual(movimientos[1].saldo_costo_total, Decimal("2710.40"))
        self.assertEqual(movimientos[2].saldo_calculado, 226)
        self.assertEqual(movimientos[2].precio_unitario, Decimal("12.10"))
        self.assertEqual(movimientos[2].precio_total, Decimal("24.20"))
        self.assertEqual(movimientos[2].saldo_costo_total, Decimal("2734.60"))
        self.assertEqual(totales["total_ingresos"], 228)
        self.assertEqual(totales["total_costo_ingresos"], Decimal("2758.80"))
        self.assertEqual(totales["total_salidas"], 2)
        self.assertEqual(totales["total_costo_salidas"], Decimal("24.20"))
        self.assertEqual(totales["saldo_final_unidades"], 226)
        self.assertEqual(totales["saldo_final_costo"], Decimal("2734.60"))

    def test_reversion_de_ingreso_conserva_costo_original(self):
        ingreso = self.ingreso_confirmado(10)
        movimiento_reversion = Kardex.objects.create(
            articulo=self.articulo,
            tipo_movimiento="SALIDA",
            cantidad=10,
            estado="reversion",
            movimiento_revertido=ingreso,
        )
        ReversionMovimiento.objects.create(
            movimiento_original=ingreso,
            movimiento_reversion=movimiento_reversion,
            tipo_reversion="INGRESO",
            articulo=self.articulo,
            cantidad=10,
            justificacion="Ingreso registrado por error",
            realizado_por=User.objects.create_user(username="auditor_ingreso"),
        )

        movimientos, totales = _procesar_movimientos_kardex(self.articulo)

        self.assertEqual(movimientos[1].precio_unitario, Decimal("12.10"))
        self.assertEqual(movimientos[1].precio_total, Decimal("121.00"))
        self.assertEqual(totales["saldo_final_unidades"], 0)
        self.assertEqual(totales["saldo_final_costo"], Decimal("0.00"))

    def test_kardex_sin_reversion_mantiene_saldo_secuencial(self):
        self.ingreso_confirmado(226)
        Kardex.objects.create(
            articulo=self.articulo, tipo_movimiento="SALIDA", cantidad=2
        )

        movimientos, totales = _procesar_movimientos_kardex(self.articulo)

        self.assertEqual(movimientos[-1].saldo_calculado, 224)
        self.assertEqual(movimientos[-1].saldo_costo_total, Decimal("2710.40"))
        self.assertEqual(totales["saldo_final_unidades"], 224)
        self.assertEqual(totales["saldo_final_costo"], Decimal("2710.40"))
