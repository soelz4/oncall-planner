import json
from datetime import UTC, datetime

import pytest
from rest_framework.test import APIClient

from app import mattermost
from app.auth import Principal
from app.models import OncallRequest, RequestEvent
from app.teams import team_roles, team_users


TEAM = "3djpm6semj8ctp4xewk6cyfo3e"
ONCALL = "m1qcom1f4fd63mwcphaki8kswa"
CHANNELS = {"ims-team": TEAM, "ims-on-call": ONCALL}
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("MATTERMOST_CHANNELS", json.dumps(CHANNELS))
    monkeypatch.setenv("MATTERMOST_CHANNEL_ID", ONCALL)
    monkeypatch.setenv("MATTERMOST_URL", "https://mattermost.example")
    monkeypatch.setenv("MATTERMOST_TOKEN", "test-token")
    monkeypatch.setattr("app.services.availability_today", lambda: (1405, 7, 20))
    result = APIClient()
    result.force_authenticate(user=Principal("system", frozenset(), frozenset(), is_admin=True))
    return result


@pytest.fixture
def item(client):
    users = team_users("cbs")
    plan = {"team_id": "cbs", "year": 1405, "month": 7, "day": 16, "count": 30, "users": users,
            "holidays": [], "assignments": {role: [users[role][0]] * 30 for role in team_roles("cbs")}}
    response = client.post("/api/requests", plan, format="json")
    assert response.status_code == 201, response.content
    item_id = response.json()["id"]
    assert client.post(f"/api/requests/{item_id}/review", {"status": "approved"}, format="json").status_code == 200
    return OncallRequest.objects.get(pk=item_id)


@pytest.fixture
def calls(monkeypatch):
    result = []
    def fake_request(method, url, token, body, content_type):
        result.append((url, body))
        if "/files?" in url:
            assert b"%PDF" in body
            return b'{"file_infos":[{"id":"pdf-file"}]}'
        return b'{"id":"post-id"}'
    monkeypatch.setattr(mattermost, "_request", fake_request)
    return result


def send(client, item, channel=None):
    body = {"request_ids": [item.id]}
    if channel is not None:
        body["channel_id"] = channel
    return client.post("/api/mattermost/send", body, format="json")


def test_channels_are_admin_only_and_do_not_expose_credentials(client):
    config = client.get("/api/requests").json()["mattermost"]
    assert config == {"channels": [{"name": name, "id": value} for name, value in CHANNELS.items()], "default_channel_id": ONCALL}
    assert "test-token" not in json.dumps(config)
    client.force_authenticate(user=Principal("member", frozenset(), frozenset({"cbs"})))
    assert "mattermost" not in client.get("/api/requests").json()
    assert client.post("/api/mattermost/send", {"request_ids": [1], "channel_id": TEAM}, format="json").status_code == 403


def test_each_destination_and_resend_preserve_independent_status(client, item, calls):
    for channel in (TEAM, ONCALL, TEAM):
        response = send(client, item, channel)
        assert response.status_code == 200, response.content
        assert response.json()["channel_id"] == channel
        assert calls[-2][0].endswith(f"/files?channel_id={channel}")
        assert json.loads(calls[-1][1])["channel_id"] == channel
        assert json.loads(calls[-1][1])["file_ids"] == ["pdf-file"]
        item.refresh_from_db()
        assert item.mattermost_sent_channels[channel] == response.json()["mattermost_sent_at"]
    assert set(item.mattermost_sent_channels) == {TEAM, ONCALL}
    result = client.get("/api/requests").json()["items"][0]
    assert result["mattermost_sent_channels"] == item.mattermost_sent_channels
    notes = list(item.events.filter(event_type="mattermost_sent").order_by("id").values_list("note", flat=True))
    assert "ims-team" in notes[0] and "ims-on-call" in notes[1] and "ims-team" in notes[2]
    assert len(calls) == 6


def test_legacy_status_belongs_only_to_old_channel_and_is_preserved(client, item, calls):
    old_time = datetime(2026, 10, 20, tzinfo=UTC)
    item.mattermost_sent_at = old_time
    item.save(update_fields=["mattermost_sent_at"])
    result = client.get("/api/requests").json()["items"][0]
    assert result["mattermost_sent_channels"] == {ONCALL: old_time.isoformat()}
    assert send(client, item, TEAM).status_code == 200
    item.refresh_from_db()
    assert item.mattermost_sent_channels[ONCALL] == old_time.isoformat()
    assert TEAM in item.mattermost_sent_channels
    assert send(client, item).json()["channel_id"] == ONCALL  # Older clients use the legacy default.


def test_invalid_destination_and_transport_failure_do_not_mark_sent(client, item, calls, monkeypatch):
    events = RequestEvent.objects.count()
    assert send(client, item, "unknown-channel").status_code == 422
    assert calls == []
    def fail(*args):
        calls.append(args)
        raise mattermost.MattermostError("upload failed")
    monkeypatch.setattr(mattermost, "_request", fail)
    assert send(client, item, TEAM).status_code == 502
    assert len(calls) == 1  # No automatic repeat of a write.
    item.refresh_from_db()
    assert item.mattermost_sent_channels == {} and item.mattermost_sent_at is None
    assert RequestEvent.objects.count() == events


@pytest.mark.parametrize("value", ['broken json', '[]', '{}', '{"team":""}', '{"a":"same","b":"same"}'])
def test_invalid_configuration_keeps_requests_readable_and_blocks_send(client, item, calls, monkeypatch, value):
    monkeypatch.setenv("MATTERMOST_CHANNELS", value)
    response = client.get("/api/requests")
    assert response.status_code == 200 and response.json()["items"]
    assert response.json()["mattermost"]["channels"] == []
    assert response.json()["mattermost"]["error"]
    assert send(client, item, TEAM).status_code == 503
    assert calls == []


def test_legacy_configuration_and_missing_configuration(client, monkeypatch):
    monkeypatch.delenv("MATTERMOST_CHANNELS")
    assert mattermost.channel_options() == {"channels": [{"name": "Mattermost", "id": ONCALL}], "default_channel_id": ONCALL}
    monkeypatch.delenv("MATTERMOST_CHANNEL_ID")
    assert mattermost.channel_options() == {"channels": [], "default_channel_id": ""}


def test_low_level_sender_rejects_unconfigured_channel(client, calls):
    with pytest.raises(mattermost.MattermostConfigurationError):
        mattermost.send_final_export(pdf_bytes=b"pdf", period_label="test", request_count=1, filename_stem="test", channel_id="unknown")
    assert calls == []


def test_concurrent_channels_keep_both_deliveries(client, item, calls):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from django.db import connection, connections
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL period locking")
    barrier = Barrier(2)
    def deliver(channel):
        try:
            actor = APIClient()
            actor.force_authenticate(user=Principal("system", frozenset(), frozenset(), is_admin=True))
            barrier.wait(timeout=10)
            return send(actor, item, channel).status_code
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(deliver, (TEAM, ONCALL))) == [200, 200]
    item.refresh_from_db()
    assert set(item.mattermost_sent_channels) == {TEAM, ONCALL}
    assert item.events.filter(event_type="mattermost_sent").count() == 2


def test_previous_backend_can_insert_during_rolling_upgrade(client):
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    old_apps = MigrationExecutor(connection).loader.project_state([("app", "0010_data_revisions")]).apps
    PreviousRequest = old_apps.get_model("app", "OncallRequest")
    old = PreviousRequest.objects.create(team_id="cbs", year=1405, month=7, day=16, count=30,
                                         period_year=1405, period_month=8, title="legacy client", requester_subject="legacy")
    assert OncallRequest.objects.get(pk=old.pk).mattermost_sent_channels == {}
