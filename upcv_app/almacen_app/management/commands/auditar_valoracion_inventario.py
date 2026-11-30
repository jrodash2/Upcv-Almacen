from django.core.management.base import BaseCommand

from almacen_app.models import Articulo
from almacen_app.valoracion_inventario import diagnosticar, reconstruir, registrar_diferencia


class Command(BaseCommand):
    help = 'Audita diferencias sin modificar inventario. Por defecto, solo consulta.'

    def add_arguments(self, parser):
        parser.add_argument('--codigo')
        parser.add_argument('--registrar', action='store_true',
                            help='Registra las incidencias en auditoría sin aplicar ajustes.')

    def handle(self, *, codigo, registrar, **options):
        articulos = Articulo.objects.order_by('pk')
        if codigo:
            articulos = articulos.filter(codigo=codigo)
        revisados = diferencias = 0
        for articulo in articulos.iterator():
            revisados += 1
            _, totales = reconstruir(articulo.pk)
            tipo, fisico = diagnosticar(articulo.pk, totales)
            if not tipo:
                continue
            diferencias += 1
            valor = totales['saldo_final_costo']
            unidades = totales['saldo_final_unidades']
            self.stdout.write(f'{articulo.codigo}\t{tipo}\tfísico={fisico}\tkardex={unidades}\tQ{valor:,.2f}')
            if registrar:
                registrar_diferencia(articulo.pk)
        self.stdout.write(f'Artículos revisados: {revisados}. Diferencias: {diferencias}.')
