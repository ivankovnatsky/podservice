"""Alerts to a Discord-compatible webhook."""

import logging
import socket
import threading
from pathlib import Path

import requests

from .config import NotificationsConfig
from .messaging import DownloadJob

logger = logging.getLogger(__name__)
# At DEBUG, urllib3 logs request paths, which here contain the webhook token.
logging.getLogger("urllib3.connectionpool").setLevel(logging.WARNING)

MAX_CONTENT_LENGTH = 2000
TIMEOUT_SECONDS = 10


class WebhookNotifier:
    """Post a message for each download job that exhausted its retries."""

    def __init__(self, config: NotificationsConfig):
        self.config = config

    def download_dead_lettered(self, job: DownloadJob) -> None:
        if self.config.webhook_file is None:
            return
        host = socket.gethostname().split(".")[0]
        # Posting must not block the RabbitMQ connection thread; non-daemon so
        # a shutdown waits for it.
        threading.Thread(
            target=self._post,
            args=(
                f"[podservice@{host}] Download failed after {job.attempt} "
                f"attempts: {job.url} (job {job.job_id})",
            ),
            name=f"webhook-{job.job_id}",
            daemon=False,
        ).start()

    def _post(self, content: str) -> None:
        # The webhook URL is a credential and requests puts it in exception
        # messages, so only the exception type is logged.
        try:
            url = Path(self.config.webhook_file).read_text().strip()
            response = requests.post(
                url,
                json={
                    "content": content[:MAX_CONTENT_LENGTH],
                    "allowed_mentions": {"parse": []},
                },
                timeout=TIMEOUT_SECONDS,
            )
        except Exception as exc:
            logger.error("Unable to send webhook alert: %s", type(exc).__name__)
            return
        if not response.ok:
            logger.error("Webhook alert rejected: HTTP %s", response.status_code)
