"""Tests for failed-download webhook alerts."""

import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import Mock

import pytest
import requests
import yaml

from podservice import notifications
from podservice.config import (
    NotificationsConfig,
    RabbitMQConfig,
    ServiceConfig,
    load_config,
    save_config,
)
from podservice.daemon import PodService
from podservice.messaging import DownloadJob, RabbitMQConsumer
from podservice.notifications import WebhookNotifier

WEBHOOK_URL = "http://webhook.invalid/secret-token"


def make_job(attempt: int = 0) -> DownloadJob:
    return DownloadJob(
        job_id="job-1",
        url="https://example.com/episode",
        submitted_at="2026-07-20T00:00:00+00:00",
        attempt=attempt,
    )


@pytest.fixture
def webhook_config(tmp_path):
    path = tmp_path / "webhook"
    path.write_text(f"{WEBHOOK_URL}\n")
    return NotificationsConfig(webhook_file=str(path))


def wait_for_posts():
    for thread in threading.enumerate():
        if thread.name.startswith("webhook-"):
            thread.join(timeout=5)


def test_one_alert_per_finally_failed_job(webhook_config, monkeypatch):
    post = Mock(return_value=Mock(ok=True))
    monkeypatch.setattr(notifications.requests, "post", post)
    service = PodService.__new__(PodService)
    service.kafka_publisher = Mock()
    service.notifier = WebhookNotifier(webhook_config)
    consumer = RabbitMQConsumer(
        RabbitMQConfig(retry_delays=(30, 300)),
        handler=Mock(return_value=False),
        lifecycle_handler=service._on_consumer_event,
    )

    for attempt in (0, 1):
        consumer._complete_job(Mock(), 1, make_job(attempt), succeeded=False)
    wait_for_posts()
    post.assert_not_called()

    consumer._complete_job(Mock(), 1, make_job(2), succeeded=False)
    wait_for_posts()

    post.assert_called_once()
    assert post.call_args.args == (WEBHOOK_URL,)
    content = post.call_args.kwargs["json"]["content"]
    assert "failed after 3 attempts: https://example.com/episode" in content


def test_alerts_off_by_default(monkeypatch):
    post = Mock()
    monkeypatch.setattr(notifications.requests, "post", post)

    WebhookNotifier(ServiceConfig().notifications).download_dead_lettered(make_job(4))
    wait_for_posts()

    post.assert_not_called()


@pytest.mark.parametrize(
    "outcome",
    [
        {"side_effect": requests.ConnectionError(f"failed: {WEBHOOK_URL}")},
        {"return_value": Mock(ok=False, status_code=404)},
    ],
)
def test_failed_post_is_logged_without_webhook_url(
    webhook_config, monkeypatch, caplog, outcome
):
    monkeypatch.setattr(notifications.requests, "post", Mock(**outcome))

    WebhookNotifier(webhook_config)._post("message")

    assert "ebhook alert" in caplog.text
    assert "secret-token" not in caplog.text


def test_missing_webhook_file_is_logged(tmp_path, caplog):
    config = NotificationsConfig(webhook_file=str(tmp_path / "missing"))

    WebhookNotifier(config)._post("message")

    assert "FileNotFoundError" in caplog.text


def test_posts_to_local_server_without_logging_token(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        path = tmp_path / "webhook"
        path.write_text(f"http://127.0.0.1:{server.server_port}/hook/fake-token")
        notifier = WebhookNotifier(NotificationsConfig(webhook_file=str(path)))
        notifier.download_dead_lettered(make_job(4))
        wait_for_posts()
    finally:
        server.shutdown()
        thread.join()
        server.server_close()

    assert len(received) == 1
    assert b"after 4 attempts" in received[0]
    assert "fake-token" not in caplog.text


def test_webhook_file_survives_config_round_trip(tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        yaml.safe_dump({"notifications": {"webhook_file": str(tmp_path / "hook")}})
    )

    save_config(load_config(str(config_path)), str(config_path))

    loaded = load_config(str(config_path))
    assert loaded.notifications.webhook_file == str(tmp_path / "hook")
