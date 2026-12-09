from __future__ import annotations

from dataclasses import dataclass

from rest_framework.authentication import SessionAuthentication

from app.exceptions import APIError
from app.models import TeamMember
from app.teams import TEAM_CATALOG


ADMIN_USERNAME = "admin"


@dataclass(frozen=True)
class Principal:
    subject: str
    groups: frozenset[str]
    team_ids: frozenset[str]
    is_admin: bool = False
    name: str = ""
    email: str = ""
    username: str = ""

    @property
    def is_authenticated(self) -> bool:
        return True


class LocalAdminAuthentication(SessionAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None:
            return None
        user, _ = result
        if user.username != ADMIN_USERNAME or not user.is_superuser:
            return None
        return Principal(
            subject=user.username,
            groups=frozenset(),
            team_ids=frozenset(TEAM_CATALOG),
            is_admin=True,
            name=user.username,
            username=user.username,
        ), None

    def authenticate_header(self, request) -> str:
        return "Session"


def require_team_access(team_id: str, principal: Principal) -> None:
    if team_id not in TEAM_CATALOG:
        raise APIError(404, "تیم پیدا نشد.")
    if not principal.is_admin and team_id not in principal.team_ids:
        raise APIError(403, "به این تیم دسترسی ندارید.")


def normalize_email(value: str) -> str:
    return value.strip().lower()


def team_admin_ids(principal: Principal) -> frozenset[str]:
    if principal.is_admin:
        return principal.team_ids
    email = normalize_email(principal.email)
    if not email:
        return frozenset()
    return frozenset(
        TeamMember.objects.filter(
            team_id__in=principal.team_ids,
            is_admin=True,
            email__iexact=email,
        ).values_list("team_id", flat=True)
    )


def is_team_admin(team_id: str, principal: Principal) -> bool:
    require_team_access(team_id, principal)
    return principal.is_admin or team_id in team_admin_ids(principal)


def require_team_admin(team_id: str, principal: Principal) -> None:
    if not is_team_admin(team_id, principal):
        raise APIError(403, "فقط مدیر این تیم می‌تواند این عملیات را انجام دهد.")


def require_any_team_admin(principal: Principal) -> frozenset[str]:
    admin_teams = team_admin_ids(principal)
    if not admin_teams:
        raise APIError(403, "این بخش فقط برای مدیران تیم در دسترس است.")
    return admin_teams
