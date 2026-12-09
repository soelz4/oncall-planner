"""Small change counters, read with the notification heartbeat."""

from django.db.models import F

from app.models import DataRevision
from app.services import availability_today


TOPICS = ("requests", "history", "members", "availability", "draft", "calendar")


def mark_changed(topic: str, teams=("",)) -> None:
    keys = sorted({f"{topic}:{team}" for team in teams})
    if keys:
        DataRevision.objects.bulk_create([DataRevision(key=key) for key in keys], ignore_conflicts=True)
        DataRevision.objects.filter(key__in=keys).update(version=F("version") + 1)


def data_versions(principal) -> dict[str, str]:
    rows = DataRevision.objects.all()
    if not principal.is_admin:
        keys = [f"{topic}:{team}" for topic in TOPICS for team in principal.team_ids]
        keys += ["calendar:"]
        if principal.team_ids:
            keys.append("history:")  # All team members can read the shared total archive.
        rows = rows.filter(key__in=keys)
    result = {topic: [] for topic in TOPICS}
    for key, version in rows.order_by("key").values_list("key", "version"):
        topic = key.split(":", 1)[0]
        if topic in result:
            result[topic].append(f"{key}={version}")
    return {**{topic: "|".join(values) for topic, values in result.items()},
            "clock": "/".join(map(str, availability_today()))}
