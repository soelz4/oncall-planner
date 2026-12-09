import json

import pytest

from app import mattermost


def test_mattermost_requires_configuration(monkeypatch):
    for name in ("MATTERMOST_URL", "MATTERMOST_TOKEN", "MATTERMOST_CHANNEL_ID"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(mattermost.MattermostConfigurationError):
        mattermost.send_final_export(
            pdf_bytes=b"pdf",
            period_label="مهر ۱۴۰۵",
            request_count=1,
            filename_stem="oncall-approved-1405-07",
        )


def test_mattermost_uploads_pdf_and_posts(monkeypatch):
    monkeypatch.setenv("MATTERMOST_URL", "https://mattermost.example")
    monkeypatch.setenv("MATTERMOST_TOKEN", "secret-token")
    monkeypatch.setenv("MATTERMOST_CHANNEL_ID", "channel-id")
    calls: list[tuple[str, str, str, bytes, str]] = []

    def fake_request(method: str, url: str, token: str, body: bytes, content_type: str) -> bytes:
        calls.append((method, url, token, body, content_type))
        if url.split("?", 1)[0].endswith("/files"):
            return json.dumps({"file_infos": [{"id": f"file-{len(calls)}"}]}).encode()
        return b"{}"

    monkeypatch.setattr(mattermost, "_request", fake_request)
    result = mattermost.send_final_export(
        pdf_bytes=b"pdf",
        period_label="مهر ۱۴۰۵",
        request_count=2,
        filename_stem="oncall-approved-1405-07",
    )

    assert result == {"file_ids": ["file-1"]}
    assert [call[1] for call in calls] == [
        "https://mattermost.example/api/v4/files?channel_id=channel-id",
        "https://mattermost.example/api/v4/posts",
    ]
    assert all(call[2] == "secret-token" for call in calls)
    assert b"oncall-approved-1405-07.pdf" in calls[0][3]
    assert b"oncall-approved-1405-07.xlsx" not in calls[0][3]
    post = json.loads(calls[1][3].decode())
    assert post["channel_id"] == "channel-id"
    assert post["file_ids"] == ["file-1"]
    assert "تعداد درخواست‌های تأییدشده: 2" in post["message"]
