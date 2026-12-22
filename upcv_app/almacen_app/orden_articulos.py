import re

from django.db.models import Case, Value, When
from django.db.models.functions import LPad

from .models import Articulo


CODIGO_NUMERICO = r'\A[0-9]+\Z'
LONGITUD_CODIGO = Articulo._meta.get_field('codigo').max_length


def orden_codigo(campo='codigo'):
    # El relleno permite ordenar por valor numérico sin convertir códigos largos a enteros SQL.
    numero = Case(When(**{f'{campo}__regex': CODIGO_NUMERICO}, then=LPad(campo, LONGITUD_CODIGO, Value('0'))))
    return numero.asc(nulls_last=True), campo


def clave_codigo(codigo):
    if re.fullmatch(CODIGO_NUMERICO, codigo):
        return False, codigo.zfill(LONGITUD_CODIGO), codigo
    return True, '', codigo
