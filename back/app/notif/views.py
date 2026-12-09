import logging
import os

import psycopg
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response

from app.exceptions import APIError
from app.notif.dashboard import dashboard_data, send_test
from app.notif.planning import TEAMS
from app.notif.storage import Store, connect
from app.notif.worker import sending_enabled

logger = logging.getLogger(__name__)


class IsSystemAdmin(BasePermission):
    message = "این بخش فقط برای مدیر سامانه در دسترس است."

    def has_permission(self, request, view):
        return bool(getattr(request.user, 'is_admin', False))


def unavailable(error):
    logger.warning('Notification database unavailable: %s', type(error).__name__)
    raise APIError(503, "دریافت وضعیت اعلان‌ها انجام نشد؛ اتصال PostgreSQL را بررسی کنید.")


@api_view(['GET'])
@permission_classes([IsAuthenticated, IsSystemAdmin])
def dashboard_view(request):
    team = request.query_params.get('team', '')
    if team and team not in TEAMS:
        raise APIError(400, "تیم نامعتبر است.")
    try:
        with connect() as connection:
            store = Store(connection)
            store.initialize()
            data = dashboard_data(store, team)
    except (psycopg.Error, ValueError) as error:
        unavailable(error)
    return Response({**data, 'teams': TEAMS, 'live': sending_enabled(),
                     'reminder_time': os.getenv('REMINDER_TIME', '11:00')},
                    headers={'Cache-Control': 'no-store, private'})


@api_view(['POST'])
@permission_classes([IsAuthenticated, IsSystemAdmin])
def test_view(request):
    email = request.data.get('email', '') if isinstance(request.data, dict) else ''
    if not isinstance(email, str):
        raise APIError(400, "ایمیل معتبر نیست.")
    try:
        result = send_test(email.strip().lower())
    except (psycopg.Error, ValueError) as error:
        unavailable(error)
    return Response(result, status=200 if result['ok'] else 502,
                    headers={'Cache-Control': 'no-store, private'})
