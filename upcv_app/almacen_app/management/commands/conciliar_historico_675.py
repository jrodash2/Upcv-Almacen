from getpass import getpass

from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection, transaction

from almacen_app.cierre_historico_675 import CODIGO, RESIDUO, ejecutar, estado_esquema, inspeccionar
from almacen_app.models import Articulo


class Command(BaseCommand):
    help = 'Simula o registra el cierre monetario del caso histórico 675.'

    def add_arguments(self, parser):
        parser.add_argument('--ejecutar', action='store_true')
        parser.add_argument('--huella')
        parser.add_argument('--usuario')
        parser.add_argument('--documento')
        parser.add_argument('--justificacion')
        parser.add_argument('--fisico-verificado', action='store_true', help='Confirma el conteo físico actual.')
        parser.add_argument('--conteo-fisico', type=int, default=0,
                            help='Unidades contadas actualmente (0 para el caso original).')

    def handle(self, **opciones):
        if connection.vendor != 'postgresql':
            raise CommandError('Este procedimiento requiere PostgreSQL.')
        try:
            if opciones['ejecutar']:
                if not all(opciones[campo] for campo in (
                    'huella', 'usuario', 'documento', 'justificacion', 'fisico_verificado',
                )):
                    raise CommandError('Proporcione huella, usuario, documento, justificación y --fisico-verificado.')
                usuario = authenticate(username=opciones['usuario'], password=getpass('Contraseña de Administrador: '))
                if not usuario:
                    raise CommandError('Credenciales inválidas.')
                resultado = ejecutar(
                    usuario, opciones['documento'], opciones['justificacion'],
                    opciones['huella'], opciones['fisico_verificado'],
                    conteo_fisico=opciones['conteo_fisico'],
                )
            else:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                    aplicadas, tablas = estado_esquema()
                    self.stdout.write('Migraciones de valoración previas: ' + (', '.join(aplicadas) or 'ninguna'))
                    resultado = inspeccionar(Articulo.objects.get(codigo=CODIGO), tablas)
        except Articulo.DoesNotExist as error:
            raise CommandError('No existe el artículo 675 en esta base de datos.') from error
        except ValidationError as error:
            raise CommandError('; '.join(error.messages)) from error
        except DatabaseError as error:
            raise CommandError('No se pudo verificar o registrar el cierre. Revise las migraciones y los bloqueos de PostgreSQL.') from error

        if 'legado' in resultado:
            for pk, importe, saldo, documento, usuario_id, fecha in resultado['legado']:
                self.stdout.write(f'Ajuste previo #{pk}: Q{importe:,.2f}, saldo Q{saldo:,.2f}, '
                                  f'documento {documento}, usuario #{usuario_id}, fecha {fecha}.')
            return
        if cierre := resultado.get('existente') or resultado.get('creado'):
            accion = 'registrado' if 'creado' in resultado else 'existente'
            self.stdout.write(f'Cierre {accion} #{cierre.pk}: Q{cierre.saldo_anterior:,.2f} '
                              f'+ (Q{cierre.importe:,.2f}) = Q{cierre.saldo_posterior:,.2f}. '
                              f'Documento {cierre.documento}, usuario #{cierre.usuario_id}, fecha {cierre.fecha}.')
            return
        if 'fisico' in resultado:
            self.stdout.write(f"Existencia según sistema: {resultado['fisico']:,}. Kardex: {resultado['unidades']:,}. "
                              f"Saldo monetario: Q{resultado['saldo']:,.2f}.")
        if 'bloqueo' in resultado:
            raise CommandError(resultado['bloqueo'])
        self.stdout.write(f"Saldo en la reversión: Q{resultado['saldo_reversion']:,.2f} − Q{RESIDUO:,.2f} = Q0.00. "
                          "Unidades antes y después: 0.")
        if resultado['documento_posterior']:
            self.stdout.write(f"Ingreso posterior confirmado: 1H {resultado['documento_posterior']}.")
        self.stdout.write(f"Saldo actual proyectado: Q{resultado['saldo']:,.2f} − Q{RESIDUO:,.2f} = "
                          f"Q{resultado['saldo_proyectado']:,.2f}. Unidades antes y después: {resultado['unidades']:,}.")
        self.stdout.write(f"Huella de evidencia: {resultado['huella']}")
