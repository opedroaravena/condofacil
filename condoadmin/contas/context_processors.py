def usuario(request):
    return {"usuario": getattr(request, "usuario", None)}
