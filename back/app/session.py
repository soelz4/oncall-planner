import json

from django.contrib.auth import authenticate, login, logout
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from app.auth import ADMIN_USERNAME


@never_cache
@require_http_methods(["GET", "POST"])
def session_view(request):
    if request.method == "GET":
        get_token(request)
        return JsonResponse({"authenticated": request.user.is_authenticated})

    try:
        credentials = json.loads(request.body)
        username = credentials["username"]
        password = credentials["password"]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"detail": "اطلاعات ورود نامعتبر است."}, status=400)
    if username != ADMIN_USERNAME or not isinstance(password, str):
        return JsonResponse({"detail": "نام کاربری یا گذرواژه نادرست است."}, status=401)
    user = authenticate(request, username=username, password=password)
    if user is None or not user.is_superuser:
        return JsonResponse({"detail": "نام کاربری یا گذرواژه نادرست است."}, status=401)

    login(request, user)
    return JsonResponse({"authenticated": True})


@never_cache
@require_POST
def logout_view(request):
    logout(request)
    return JsonResponse({"authenticated": False})
