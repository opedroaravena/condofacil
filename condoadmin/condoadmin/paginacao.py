from django.conf import settings
from django.core.paginator import Paginator


def paginar(request, qs, por_pagina=None):
    paginator = Paginator(qs, por_pagina or settings.ITENS_POR_PAGINA)
    pagina = paginator.get_page(request.GET.get("pagina"))
    params = request.GET.copy()
    params.pop("pagina", None)
    pagina.querystring = params.urlencode()
    return pagina
