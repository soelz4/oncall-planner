"""Bot-to-user DMs. Retry ownership belongs to the periodic job."""

import json
import os
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


class MattermostError(RuntimeError):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class Mattermost:
    def __init__(self):
        base = os.getenv("MATTERMOST_URL", "").strip().rstrip("/")
        self.token = os.getenv("MATTERMOST_TOKEN", "").strip()
        if not base or not self.token:
            raise ValueError("MATTERMOST_URL and MATTERMOST_TOKEN are required for --send")
        self.root = base if base.endswith("/api/v4") else base + "/api/v4"
        self.context = ssl.create_default_context(cafile=os.getenv("MATTERMOST_CA_BUNDLE") or None)
        self.last_status = None
        self.bot_id = self.request("GET", "/users/me")["id"]

    def request(self, method, path, payload=None):
        self.last_status = None
        body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        request = Request(self.root + path, data=body, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urlopen(request, context=self.context, timeout=20) as response:
                self.last_status = response.status
                return json.loads(response.read())
        except HTTPError as error:
            raise MattermostError(f"Mattermost {method} failed (HTTP {error.code})", error.code) from error
        except (URLError, OSError, ValueError) as error:
            raise MattermostError(f"Mattermost {method} failed ({type(error).__name__})") from error

    def direct_channel(self, email):
        user = self.request("GET", "/users/email/" + quote(email, safe=""))
        if user.get("delete_at", 0) or user["id"] == self.bot_id:
            raise MattermostError("Recipient is deactivated or is the bot itself", self.last_status)
        if user.get("email") and user["email"].strip().lower() != email:
            raise MattermostError("Mattermost email does not match the roster", self.last_status)
        return self.request("POST", "/channels/direct", [self.bot_id, user["id"]])["id"]

    def recover(self, record):
        """Find a post accepted before a lost response or a database failure."""
        since = int(record["created_at"].timestamp() * 1000) - 60_000
        for page in range(10):
            result = self.request("GET", f"/channels/{quote(record['channel_id'], safe='')}/posts?per_page=200&page={page}")
            posts = [result["posts"][key] for key in result["order"]]
            for post in posts:
                if (post.get("user_id") == self.bot_id and
                        post.get("props", {}).get("oncall_reminder_id") == record["delivery_id"]):
                    return post["id"]
            if len(posts) < 200 or min(post["create_at"] for post in posts) <= since:
                return None
        raise MattermostError("Cannot verify previous delivery within recent DM history; retry will check again", self.last_status)

    def send(self, record, message):
        result = self.request("POST", "/posts", {
            "channel_id": record["channel_id"], "message": message,
            "pending_post_id": record["delivery_id"],
            "props": {"oncall_reminder_id": record["delivery_id"]},
        })
        if not result.get("id"):
            raise MattermostError("Mattermost did not return a post ID; next run will verify DM history", self.last_status)
        return result["id"]
