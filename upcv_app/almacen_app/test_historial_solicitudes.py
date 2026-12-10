from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.urls import reverse

from .models import Departamento, Requerimiento, SolicitudRequerimiento, UsuarioDepartamento


class HistorialSolicitudesDepartamentoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        gestor = Group.objects.get_or_create(name='Gestor')[0]
        cls.salida = User.objects.create_user(username='solicitante-anterior', first_name='Solicitante anterior')
        cls.relevo = User.objects.create_user(username='nuevo-gestor')
        cls.salida.groups.add(gestor)
        cls.relevo.groups.add(gestor)
        cls.admin = User.objects.create_user(username='admin-historial')
        cls.admin.groups.add(Group.objects.get_or_create(name='Administrador')[0])
        cls.departamento = Departamento.objects.create(id_departamento='HIST-A', nombre='Sección A')
        cls.otro = Departamento.objects.create(id_departamento='HIST-B', nombre='Sección B')
        UsuarioDepartamento.objects.create(usuario=cls.salida, departamento=cls.departamento)
        UsuarioDepartamento.objects.create(usuario=cls.relevo, departamento=cls.departamento)
        cls.req = Requerimiento.objects.create(departamento=cls.departamento, creado_por=cls.salida)
        cls.historica = SolicitudRequerimiento.objects.create(
            departamento=cls.departamento, usuario_solicitante=cls.salida,
            estado='convertida', requerimiento=cls.req,
        )
        cls.ajena = SolicitudRequerimiento.objects.create(departamento=cls.otro, usuario_solicitante=cls.admin)

    def solicitud_url(self, nombre, solicitud):
        return reverse(f'almacen:{nombre}', args=[solicitud.pk])

    def test_dos_usuarios_asignados_comparten_el_historial(self):
        nueva = SolicitudRequerimiento.objects.create(
            departamento=self.departamento, usuario_solicitante=self.relevo,
        )
        sesiones = [self.client_class(), self.client_class()]
        sesiones[0].force_login(self.salida)
        sesiones[1].force_login(self.relevo)
        historial = reverse('almacen:listado_solicitudes_gestor')
        for sesion in sesiones:
            pagina = sesion.get(historial, {'departamento': self.departamento.pk})
            self.assertEqual(pagina.status_code, 200)
            self.assertCountEqual(pagina.context['solicitudes'], [nueva, self.historica])
            for solicitud in (nueva, self.historica):
                detalle = sesion.get(self.solicitud_url('detalle_solicitud_requerimiento', solicitud))
                self.assertEqual(detalle.status_code, 200)

    def test_relevo_consulta_historial_detalle_pdf_y_requerimiento(self):
        self.client.force_login(self.relevo)
        historial = reverse('almacen:listado_solicitudes_gestor')
        enlace = self.client.get(reverse('almacen:detalle_departamento', args=[self.departamento.pk]))
        self.assertContains(enlace, f'{historial}?departamento={self.departamento.pk}')
        pagina = self.client.get(historial, {'departamento': self.departamento.pk})
        self.assertContains(pagina, 'Solicitante anterior')
        self.assertEqual(list(pagina.context['solicitudes']), [self.historica])
        detalle = self.client.get(self.solicitud_url('detalle_solicitud_requerimiento', self.historica))
        self.assertEqual(detalle.status_code, 200)
        self.assertFalse(detalle.context['puede_procesar_solicitud'])
        with patch('almacen_app.views.HTML.write_pdf', return_value=b'%PDF') as imprimir:
            pdf = self.client.get(self.solicitud_url('solicitud_requerimiento_pdf', self.historica))
            self.assertEqual(pdf.headers['Content-Type'], 'application/pdf')
            imprimir.assert_called_once()
        self.assertEqual(self.client.get(reverse('almacen:detalle_requerimiento', args=[self.req.pk])).status_code, 200)

    def test_creador_rotado_y_otros_departamentos_quedan_fuera(self):
        self.client.force_login(self.salida)
        retirar = reverse('almacen:eliminar_asignacion', args=[self.salida.pk, self.departamento.pk])
        self.assertRedirects(self.client.post(retirar), reverse('almacen:acceso_denegado'),
                             fetch_redirect_response=False)
        self.assertTrue(UsuarioDepartamento.objects.filter(usuario=self.salida, departamento=self.departamento).exists())
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.post(retirar), reverse('almacen:asignar_departamento'),
                             fetch_redirect_response=False)
        UsuarioDepartamento.objects.create(usuario=self.salida, departamento=self.otro)
        self.client.force_login(self.salida)
        historial = reverse('almacen:listado_solicitudes_gestor')
        pagina = self.client.get(historial)
        self.assertEqual(list(pagina.context['solicitudes']), [self.ajena])
        filtro_ajeno = self.client.get(historial, {'departamento': self.departamento.pk})
        self.assertFalse(filtro_ajeno.context['filtro'].is_valid())
        self.assertFalse(filtro_ajeno.context['solicitudes'].exists())
        for vista in ('detalle_solicitud_requerimiento', 'solicitud_requerimiento_pdf'):
            self.assertRedirects(
                self.client.get(self.solicitud_url(vista, self.historica)),
                reverse('almacen:acceso_denegado'), fetch_redirect_response=False,
            )
        seguimiento = reverse('almacen:seguimiento_requerimientos')
        self.assertFalse(self.client.get(seguimiento).context['requerimientos'].exists())
        self.assertEqual(self.client.get(reverse('almacen:detalle_requerimiento', args=[self.req.pk])).status_code, 302)

    def test_gestor_no_procesa_y_departamento_conserva_bandeja(self):
        pendiente = SolicitudRequerimiento.objects.create(departamento=self.departamento, usuario_solicitante=self.salida)
        self.client.force_login(self.relevo)
        for vista in ('convertir_solicitud_en_requerimiento', 'rechazar_solicitud_requerimiento'):
            self.assertRedirects(
                self.client.post(self.solicitud_url(vista, pendiente), {'motivo_rechazo': 'Motivo'}),
                reverse('almacen:acceso_denegado'), fetch_redirect_response=False,
            )
        pendiente.refresh_from_db()
        self.assertEqual(pendiente.estado, 'pendiente')
        departamento_user = User.objects.create_user(username='usuario-departamento-historial')
        departamento_user.groups.add(Group.objects.get_or_create(name='Departamento')[0])
        UsuarioDepartamento.objects.create(usuario=departamento_user, departamento=self.departamento)
        self.client.force_login(departamento_user)
        bandeja = self.client.get(reverse('almacen:bandeja_solicitudes_requerimiento'))
        self.assertCountEqual(bandeja.context['solicitudes'], [self.historica, pendiente])
        detalle = self.client.get(self.solicitud_url('detalle_solicitud_requerimiento', pendiente))
        self.assertTrue(detalle.context['puede_procesar_solicitud'])

    def test_no_se_puede_borrar_el_autor_o_su_departamento(self):
        self.client.force_login(self.admin)
        respuesta = self.client.post(reverse('almacen:user_delete', args=[self.salida.pk]))
        self.assertContains(respuesta, 'registros vinculados que deben conservarse', status_code=409)
        with self.assertRaises(ProtectedError):
            self.departamento.delete()
        self.historica.refresh_from_db()
        self.assertEqual(self.historica.usuario_solicitante_id, self.salida.pk)
        self.assertEqual(self.historica.departamento_id, self.departamento.pk)
        self.assertEqual(self.historica.requerimiento_id, self.req.pk)
