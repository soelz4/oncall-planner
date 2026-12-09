import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from rest_framework.test import APIClient

from app.auth import Principal, is_team_admin, team_admin_ids
from app.models import TeamMember
from app.teams import TEAM_CATALOG


pytestmark = pytest.mark.django_db


@pytest.fixture
def admin_account(monkeypatch):
    monkeypatch.setenv("ONCALL_ADMIN_PASSWORD", "test-password")
    call_command("ensure_admin")
    call_command("ensure_admin")
    return get_user_model().objects.get()


def test_single_admin_can_sign_in_and_out(admin_account):
    client = APIClient(enforce_csrf_checks=True)
    assert admin_account.username == "admin"
    assert admin_account.is_superuser and admin_account.is_staff
    assert admin_account.check_password("test-password")
    assert client.get("/api/profile").status_code == 401
    assert not TeamMember.objects.exists()

    assert client.get("/api/auth/session").json() == {"authenticated": False}
    csrf = client.cookies["csrftoken"].value
    credentials = {"username": "admin", "password": "test-password"}
    assert client.post("/api/auth/session", credentials, format="json").status_code == 403
    response = client.post("/api/auth/session", credentials, format="json", HTTP_X_CSRFTOKEN=csrf,
                           HTTP_ORIGIN="https://other.example.test")
    assert response.status_code == 403
    response = client.post("/api/auth/session", credentials, format="json", HTTP_X_CSRFTOKEN=csrf)
    assert response.status_code == 200
    assert response.cookies["sessionid"]["httponly"]
    assert client.get("/api/auth/session").json() == {"authenticated": True}
    profile = client.get("/api/profile").json()
    assert profile["subject"] == "admin" and profile["is_admin"]
    assert profile["admin_teams"] == sorted(TEAM_CATALOG)
    assert client.put("/api/calendar", {"date": "1499/01/01", "is_holiday": True}, format="json").status_code == 403

    assert client.post("/api/auth/logout", HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value).status_code == 200
    assert client.get("/api/profile").status_code == 401


@pytest.mark.parametrize("username,password", [("admin", "bad-password"), ("another-admin", "test-password")])
def test_bad_password_and_other_accounts_are_rejected(admin_account, username, password):
    get_user_model().objects.create_superuser("another-admin", password="test-password")
    client = APIClient()
    response = client.post("/api/auth/session", {"username": username, "password": password}, format="json")
    assert response.status_code == 401
    assert client.get("/api/profile").status_code == 401


def test_team_admin_is_matched_by_normalized_email():
    TeamMember.objects.create(
        team_id="cm",
        role="l1",
        first_name="Team",
        last_name="Permission Test",
        email="Team.Admin@Test.Example",
        is_admin=True,
    )
    principal = Principal(
        subject="team-admin-test",
        groups=frozenset({"G-C&M-IMS"}),
        team_ids=frozenset({"cm"}),
        name="نام فارسی",
        email="team.admin@test.example",
    )

    assert team_admin_ids(principal) == frozenset({"cm"})
    assert is_team_admin("cm", principal)
