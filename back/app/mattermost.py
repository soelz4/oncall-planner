"""Small Mattermost REST client used for publishing final on-call exports."""

from __future__ import annotations

import json
import os
import ssl
import uuid
from collections.abc import Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


class MattermostError(RuntimeError):
    """A configuration or transport error while publishing to Mattermost."""


class MattermostConfigurationError(MattermostError):
    """Raised when the Mattermost integration is not configured."""


def configured_channels() -> dict[str, str]:
    """An environment-owned allowlist: channel handle -> channel ID."""
    raw = os.getenv("MATTERMOST_CHANNELS", "").strip()
    if not raw:
        legacy = os.getenv("MATTERMOST_CHANNEL_ID", "").strip()
        return {"Mattermost": legacy} if legacy else {}
    try:
        channels = json.loads(raw)
        if (not isinstance(channels, dict) or not channels
                or any(not isinstance(name, str) or not name.strip() or len(name) > 80
                       or not isinstance(value, str) or not value.strip() or len(value) > 128
                       for name, value in channels.items())):
            raise ValueError
        channels = {name.strip(): value.strip() for name, value in channels.items()}
        if len(set(channels.values())) != len(channels):
            raise ValueError
        return channels
    except (ValueError, TypeError) as error:
        raise MattermostConfigurationError("تنظیمات کانال‌های Mattermost معتبر نیست.") from error


def default_channel_id(channels: dict[str, str]) -> str:
    legacy = os.getenv("MATTERMOST_CHANNEL_ID", "").strip()
    return legacy if legacy in channels.values() else next(iter(channels.values()), "")


def channel_options() -> dict:
    """Public configuration metadata, without credentials or a network request."""
    try:
        channels = configured_channels()
        return {"channels": [{"name": name, "id": value} for name, value in channels.items()],
                "default_channel_id": default_channel_id(channels)}
    except MattermostConfigurationError as error:
        return {"channels": [], "default_channel_id": "", "error": str(error)}


def sent_channels(item) -> dict[str, str]:
    # Before channel selection, all sends used this explicitly configured ID.
    sent = dict(item.mattermost_sent_channels)
    legacy = os.getenv("MATTERMOST_CHANNEL_ID", "").strip()
    if not sent and item.mattermost_sent_at and legacy:
        sent[legacy] = item.mattermost_sent_at.isoformat()
    return sent


def _settings(channel_id: str | None = None) -> tuple[str, str, str]:
    base_url = os.getenv("MATTERMOST_URL", "").strip().rstrip("/")
    token = os.getenv("MATTERMOST_TOKEN", "").strip()
    channels = configured_channels()
    channel_id = default_channel_id(channels) if channel_id is None else channel_id
    missing = [
        name
        for name, value in (
            ("MATTERMOST_URL", base_url),
            ("MATTERMOST_TOKEN", token),
            ("MATTERMOST_CHANNELS", channel_id),
        )
        if not value
    ]
    if missing:
        raise MattermostConfigurationError(
            "تنظیمات Mattermost کامل نیست: " + ", ".join(missing)
        )
    if channel_id not in channels.values():
        raise MattermostConfigurationError("کانال انتخاب‌شده برای Mattermost مجاز نیست.")
    api_root = base_url if base_url.endswith("/api/v4") else f"{base_url}/api/v4"
    return api_root, token, channel_id


def _ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    ca_bundle = os.getenv("MATTERMOST_CA_BUNDLE", "").strip()
    if ca_bundle:
        context.load_verify_locations(cafile=ca_bundle)
    if os.getenv("MATTERMOST_VERIFY_TLS", "true").strip().lower() in {"0", "false", "no"}:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


def _response_error(response: bytes, fallback: str) -> str:
    try:
        payload = json.loads(response.decode("utf-8", errors="replace"))
        message = payload.get("message") or payload.get("error") if isinstance(payload, dict) else ""
        if message:
            return str(message)[:240]
    except (TypeError, ValueError, json.JSONDecodeError):
        pass
    return fallback


def _request(
    method: str,
    url: str,
    token: str,
    body: bytes,
    content_type: str,
) -> bytes:
    request = Request(
        url,
        data=body,
        method=method,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "Content-Type": content_type,
        },
    )
    try:
        with urlopen(request, timeout=30, context=_ssl_context()) as response:
            return response.read()
    except HTTPError as error:
        detail = _response_error(error.read(4096), f"HTTP {error.code}")
        raise MattermostError(f"Mattermost: {detail}") from error
    except (OSError, URLError, TimeoutError) as error:
        raise MattermostError("ارتباط با Mattermost برقرار نشد.") from error


def _multipart_form(
    fields: Mapping[str, str],
    filename: str,
    content: bytes,
    content_type: str,
) -> tuple[bytes, str]:
    boundary = f"----oncall-planner-{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    chunks.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="files"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
    )
    chunks.append(content)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _upload_file(
    api_root: str,
    token: str,
    channel_id: str,
    filename: str,
    content: bytes,
    content_type: str,
) -> str:
    body, request_content_type = _multipart_form({}, filename, content, content_type)
    upload_url = f"{api_root}/files?channel_id={quote(channel_id, safe='')}"
    response = _request("POST", upload_url, token, body, request_content_type)
    try:
        payload = json.loads(response.decode("utf-8"))
        file_infos = payload.get("file_infos") or [] if isinstance(payload, dict) else []
        file_id = file_infos[0].get("id") if file_infos else ""
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise MattermostError("پاسخ بارگذاری فایل Mattermost معتبر نیست.") from error
    if not file_id:
        raise MattermostError("Mattermost فایل را دریافت نکرد.")
    return str(file_id)


def send_final_export(
    *,
    pdf_bytes: bytes,
    period_label: str,
    request_count: int,
    filename_stem: str,
    channel_id: str | None = None,
) -> dict[str, list[str]]:
    """Upload the final PDF and publish it in one Mattermost post."""
    api_root, token, channel_id = _settings(channel_id)
    file_ids = [
        _upload_file(api_root, token, channel_id, f"{filename_stem}.pdf", pdf_bytes, "application/pdf"),
    ]
    message = f"برنامه نهایی آنکال {period_label} آماده شد.\nتعداد درخواست‌های تأییدشده: {request_count}"
    post_body = json.dumps(
        {"channel_id": channel_id, "message": message, "file_ids": file_ids},
        ensure_ascii=False,
    ).encode("utf-8")
    _request("POST", f"{api_root}/posts", token, post_body, "application/json")
    return {"file_ids": file_ids}
