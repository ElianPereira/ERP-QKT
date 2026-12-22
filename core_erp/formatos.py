"""Los enteros se muestran sin separador de miles: un año es «2026», nunca «2,026».

`USE_THOUSAND_SEPARATOR` pone comas a los montos, pero Django se las pone también a todo entero: años, folios e ids
(un `<option value="1,250">` ya no encuentra su registro). Corregirlo pantalla por pantalla dejó volver el error, así que
se corrige donde nace, para plantillas, listas y fichas del admin. Los montos (`Decimal`) no cambian. Una cantidad entera
que sí necesite comas las pide con `|intcomma` o `force_grouping=True`.
"""
from functools import wraps

from django.utils import formats


def enteros_sin_separador():
    """Envuelve `django.utils.formats.number_format`. Se llama una vez al arrancar (`core_erp.apps`); es idempotente."""
    original = formats.number_format
    if getattr(original, 'enteros_sin_separador', False):
        return

    @wraps(original)
    def number_format(value, decimal_pos=None, use_l10n=None, force_grouping=False):
        if isinstance(value, int) and not decimal_pos and not force_grouping:
            return str(value)
        return original(value, decimal_pos, use_l10n, force_grouping)

    number_format.enteros_sin_separador = True
    formats.number_format = number_format
