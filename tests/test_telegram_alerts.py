"""DIP-73: Telegram alert delivery with a fake transport, fake clock and no network."""
from __future__ import annotations

import io
import json
import logging
import threading
import time
import urllib.error

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from src.backend.alert_models import AlertSettings
from src.backend.alerts import AlertStore
from src.backend.app import create_app
from src.backend.config import Settings
from src.backend.telegram import (BotApiTransport, TelegramNotifier, TelegramSettings, TransportNetworkError,
                                  save_settings)
from src.vision.alert_evidence import AlertSession

from test_alerts import forecast

TOKEN = "123456789:SECRET-test-token-value"
BASE = "http://127.0.0.1:5176"
POLICY = AlertSettings(enabled=True, save_clips=False)


class FakeTransport:
    """Records calls; ``outcomes`` is consumed per call: int status, or an exception instance."""

    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def call(self, token, method, fields, photo, timeout):
        assert token == TOKEN and timeout <= 10
        self.calls.append({"method": method, "fields": dict(fields), "photo": photo})
        outcome = self.outcomes.pop(0) if self.outcomes else 200
        if isinstance(outcome, Exception):
            raise outcome
        return outcome, {"ok": 200 <= outcome < 300}


class Clock:
    def __init__(self, start=1_800_000_000.0):
        self.now = start

    def __call__(self):
        return self.now


def make_notifier(root, transport=None, *, token=TOKEN, clock=None, **settings):
    save_settings(root, TelegramSettings(**{"enabled": True, "chat_id": "424242", "public_base_url": BASE, **settings}))
    return TelegramNotifier(root, transport=transport or FakeTransport(), clock=clock or Clock(),
                            token_provider=lambda: token)


def session(root, notifier):
    return AlertSession(AlertStore(root), POLICY, "file", "job-1", "recording-1",
                        notifier=notifier, _allow_test_fixture=True)


def image():
    frame = np.zeros((1080, 1920, 3), np.uint8)
    frame[100:300, 200:600] = (0, 0, 255)
    return frame


def new_alert(store, t, **changes):
    return store.ingest(forecast(t, **changes), POLICY, "file", "job-1", _allow_test_fixture=True)["alert"]


def log(notifier, **filters):
    return notifier.log.list(**filters)


def test_allowed_new_alert_sends_one_photo_with_caption_and_link(tmp_path):
    notifier = make_notifier(tmp_path)
    with session(tmp_path, notifier) as evidence:
        (alert_id,) = evidence.feed(30, 3.0, [forecast(3.0)], image=image())
    assert notifier.drain()
    (call,) = notifier.transport.calls
    assert call["method"] == "sendPhoto" and call["fields"]["chat_id"] == "424242"
    caption = call["fields"]["caption"]
    for text in ("pickup", "backpack", "file job job-1", "video time 3.0 s", "Model score: 0.80 (not a probability)",
                 "diagnostic-v1", f"{BASE}/#/alerts/{alert_id}"):
        assert text in caption
    photo = cv2.imdecode(np.frombuffer(call["photo"], np.uint8), cv2.IMREAD_COLOR)
    assert photo is not None and max(photo.shape[:2]) == 1280  # resized from 1920 px
    (entry,) = log(notifier)
    assert entry["alert_id"] == alert_id and entry["status"] == "sent" and entry["method"] == "sendPhoto"
    assert entry["reason"] is None and entry["attempts"] == 1


def test_camera_alert_names_the_camera_source(tmp_path):
    notifier = make_notifier(tmp_path)
    store = AlertStore(tmp_path)
    record = forecast(3.0, source="cam-1/connection-1")
    alert = store.ingest(record, POLICY, "camera", "cam-1", _allow_test_fixture=True)["alert"]
    notifier.submit(alert, None)
    assert notifier.drain()
    assert "camera cam-1/connection-1" in notifier.transport.calls[0]["fields"]["text"]


@pytest.mark.parametrize("settings,reason", [
    ({"enabled": False}, "disabled"),
    ({"actions": ["handover"]}, "action_not_selected"),
    ({"object_classes": ["laptop"]}, "object_class_not_selected"),
    ({"min_score": 0.9}, "score_below_min"),
])
def test_filtered_alerts_send_nothing_and_record_the_reason(tmp_path, settings, reason):
    notifier = make_notifier(tmp_path, **settings)
    with session(tmp_path, notifier) as evidence:
        (alert_id,) = evidence.feed(30, 3.0, [forecast(3.0)], image=image())
    assert notifier.drain()
    assert notifier.transport.calls == []
    (entry,) = log(notifier)
    assert (entry["alert_id"], entry["status"], entry["reason"]) == (alert_id, "filtered", reason)


def test_rate_limit_is_a_sliding_minute_and_resumes(tmp_path):
    clock = Clock()
    notifier = make_notifier(tmp_path, clock=clock, max_per_minute=2)
    store = AlertStore(tmp_path)
    alerts = [new_alert(store, t) for t in (3.0, 5.0, 7.0, 9.0)]
    for alert in alerts[:3]:
        clock.now += 1
        notifier.submit(alert, None)
        assert notifier.drain()
    assert len(notifier.transport.calls) == 2
    assert [e["status"] for e in reversed(log(notifier))] == ["sent", "sent", "rate_limited"]
    assert log(notifier, status="rate_limited")[0]["reason"] == "limit_2_per_minute"
    start = clock.now - 3  # sends at start+1 and start+2, rate-limited at start+3
    clock.now = start + 61.5  # only the first send has left the 60 s window
    notifier.submit(alerts[3], None)
    assert notifier.drain()
    assert len(notifier.transport.calls) == 3 and log(notifier)[0]["status"] == "sent"
    alert = new_alert(store, 11.0)
    notifier.submit(alert, None)  # the window again holds 2 sends (start+2, start+61.5)
    assert notifier.drain()
    assert len(notifier.transport.calls) == 3 and log(notifier)[0]["status"] == "rate_limited"


def test_rate_limit_is_thread_safe(tmp_path):
    notifier = make_notifier(tmp_path, max_per_minute=3)
    notifier.background = False
    store = AlertStore(tmp_path)
    alerts = [new_alert(store, 3.0 + 2 * i) for i in range(8)]
    threads = [threading.Thread(target=notifier.submit, args=(a, None)) for a in alerts]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(notifier.transport.calls) == 3
    assert len(log(notifier, status="sent")) == 3 and len(log(notifier, status="rate_limited")) == 5


@pytest.mark.parametrize("outcomes,status,reason,attempts,calls", [
    ([TransportNetworkError(), TransportNetworkError()], "failed", "network_error", 2, 2),
    ([TransportNetworkError(), 200], "sent", None, 2, 2),
    ([400], "failed", "http_400", 1, 1),
    ([403], "failed", "http_403", 1, 1),
    ([500], "failed", "http_500", 1, 1),
    ([RuntimeError("boom")], "failed", "transport_error", 1, 1),
])
def test_failed_delivery_is_logged_and_alert_processing_continues(tmp_path, outcomes, status, reason, attempts, calls):
    notifier = make_notifier(tmp_path, FakeTransport(*outcomes))
    store = AlertStore(tmp_path)
    with session(tmp_path, notifier) as evidence:
        (first,) = evidence.feed(30, 3.0, [forecast(3.0)], image=image())
        assert notifier.drain()
        (second,) = evidence.feed(60, 6.0, [forecast(6.0)], image=image())  # processing continues
    assert notifier.drain()
    assert store.get(first) is not None and store.get(second) is not None
    entry = log(notifier, alert_id=first)[0]
    assert (entry["status"], entry["reason"], entry["attempts"]) == (status, reason, attempts)
    assert len(notifier.transport.calls) == calls + 1


def test_grouped_forecasts_do_not_send_again(tmp_path):
    notifier = make_notifier(tmp_path)
    with session(tmp_path, notifier) as evidence:
        ids = [evidence.feed(round(t * 10), t, [forecast(t)], image=image()) for t in (3.0, 3.2, 3.5, 4.0)]
    assert notifier.drain()
    assert len({i for group in ids for i in group}) == 1  # one alert, four forecasts
    assert len(notifier.transport.calls) == 1 and len(log(notifier)) == 1


@pytest.mark.parametrize("frame", [None, b"not a jpeg"])
def test_missing_frame_sends_text_and_records_it(tmp_path, frame):
    notifier = make_notifier(tmp_path)
    alert = new_alert(AlertStore(tmp_path), 3.0)
    notifier.submit(alert, frame)
    assert notifier.drain()
    (call,) = notifier.transport.calls
    assert call["method"] == "sendMessage" and call["photo"] is None and "pickup" in call["fields"]["text"]
    entry = log(notifier)[0]
    assert (entry["status"], entry["reason"], entry["method"]) == ("sent", "frame_unavailable", "sendMessage")


def test_token_missing_is_a_failed_delivery_without_sending(tmp_path):
    notifier = make_notifier(tmp_path, token=None)
    notifier.submit(new_alert(AlertStore(tmp_path), 3.0), None)
    assert notifier.drain()
    assert notifier.transport.calls == [] and log(notifier)[0]["reason"] == "token_missing"


def test_ingestion_never_waits_for_telegram(tmp_path):
    release = threading.Event()

    class Blocking(FakeTransport):
        def call(self, *args):
            release.wait(5)
            return super().call(*args)

    notifier = make_notifier(tmp_path, Blocking())
    with session(tmp_path, notifier) as evidence:
        started = time.monotonic()
        evidence.feed(30, 3.0, [forecast(3.0)], image=image())
        evidence.feed(60, 6.0, [forecast(6.0)], image=image())
        assert time.monotonic() - started < 1.0
    release.set()
    assert notifier.drain() and len(notifier.transport.calls) == 2


def test_notifier_crash_does_not_break_alert_creation(tmp_path):
    class Broken:
        def submit(self, alert, frame):
            raise RuntimeError("notifier down")

    with AlertSession(AlertStore(tmp_path), POLICY, "file", "job-1", "recording-1",
                      notifier=Broken(), _allow_test_fixture=True) as evidence:
        (alert_id,) = evidence.feed(30, 3.0, [forecast(3.0)], image=image())
    assert AlertStore(tmp_path).get(alert_id) is not None


def test_bot_api_transport_hides_token_on_http_and_network_errors(monkeypatch):
    def http_error(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"ok":false}'))

    monkeypatch.setattr("urllib.request.urlopen", http_error)
    assert BotApiTransport().call(TOKEN, "sendMessage", {"chat_id": "1", "text": "x"}, None, 1) == (401, {"ok": False})

    def network_error(request, timeout):
        raise urllib.error.URLError(f"failed {request.full_url}")

    monkeypatch.setattr("urllib.request.urlopen", network_error)
    with pytest.raises(TransportNetworkError) as error:
        BotApiTransport().call(TOKEN, "sendPhoto", {"chat_id": "1", "caption": "x"}, b"jpeg", 1)
    assert TOKEN not in str(error.value) and error.value.__cause__ is None


# ---- API -----------------------------------------------------------------------------------
@pytest.fixture
def api(tmp_path):
    transport = FakeTransport()
    notifier = TelegramNotifier(tmp_path / "data" / "alerts", transport=transport, clock=Clock(),
                                token_provider=lambda: TOKEN)
    app = create_app(Settings(data_dir=tmp_path / "data", camera_sources_path=tmp_path / "cameras.local.json"),
                     telegram=notifier)
    with TestClient(app) as client:
        yield client, notifier, transport


def test_settings_endpoint_round_trip_without_token(api):
    client, notifier, _ = api
    current = client.get("/api/notifications/telegram").json()
    assert current["enabled"] is False and current["max_per_minute"] == 5 and current["token_configured"] is True
    body = {"enabled": True, "chat_id": "-100123", "actions": ["pickup"], "object_classes": ["backpack", "laptop"],
            "min_score": 0.7, "max_per_minute": 3, "public_base_url": BASE + "/"}
    response = client.put("/api/notifications/telegram", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["public_base_url"] == BASE and response.json()["token_configured"] is True
    saved = json.loads((notifier.root / "telegram.json").read_text())
    assert saved["chat_id"] == "-100123" and "token" not in json.dumps(saved).lower()
    assert client.get("/api/notifications/telegram").json()["min_score"] == 0.7


@pytest.mark.parametrize("body", [
    {"enabled": True},  # no recipient
    {"chat_id": "not a chat"},
    {"max_per_minute": 0}, {"max_per_minute": 61},
    {"actions": ["none"]}, {"actions": ["pickup", "pickup"]}, {"object_classes": ["car"]},
    {"min_score": 1.5},
    {"public_base_url": "ftp://host"}, {"public_base_url": "http://user:pass@host"},
    {"bot_token": TOKEN},  # the token cannot be stored through the API
])
def test_settings_validation(api, body):
    client, notifier, _ = api
    assert client.put("/api/notifications/telegram", json=body).status_code == 422
    assert not (notifier.root / "telegram.json").exists()


def test_test_endpoint_uses_transport_and_reports_errors(api):
    client, notifier, transport = api
    response = client.post("/api/notifications/telegram/test")
    assert response.status_code == 409 and response.json()["detail"]["code"] == "chat_id_missing"
    client.put("/api/notifications/telegram", json={"chat_id": "424242"})  # alerts still disabled
    response = client.post("/api/notifications/telegram/test")
    assert response.status_code == 200 and response.json()["status"] == "sent"
    assert transport.calls[-1]["method"] == "sendMessage" and transport.calls[-1]["fields"]["chat_id"] == "424242"
    transport.outcomes.append(403)
    response = client.post("/api/notifications/telegram/test")
    assert response.status_code == 502 and response.json()["detail"]["code"] == "http_403"
    notifier.token_provider = lambda: None
    response = client.post("/api/notifications/telegram/test")
    assert response.status_code == 409 and response.json()["detail"]["code"] == "token_missing"
    assert client.get("/api/notifications/telegram").json()["token_configured"] is False
    kinds = [(e["kind"], e["status"]) for e in client.get("/api/notifications/telegram/deliveries").json()["deliveries"]]
    assert kinds == [("test", "failed"), ("test", "sent")]


def test_test_endpoint_is_rate_limited(api):
    client, _, _ = api
    client.put("/api/notifications/telegram", json={"chat_id": "424242", "max_per_minute": 1})
    assert client.post("/api/notifications/telegram/test").status_code == 200
    response = client.post("/api/notifications/telegram/test")
    assert response.status_code == 429 and response.json()["detail"]["status"] == "rate_limited"


def test_deliveries_endpoint_filters_and_never_contains_the_token(api, caplog):
    caplog.set_level(logging.DEBUG)
    client, notifier, transport = api
    client.put("/api/notifications/telegram", json={"enabled": True, "chat_id": "424242", "public_base_url": BASE})
    store = AlertStore(notifier.root)
    sent = new_alert(store, 3.0)
    filtered = new_alert(store, 5.0, object_class="laptop")
    client.put("/api/notifications/telegram", json={"enabled": True, "chat_id": "424242",
                                                    "object_classes": ["backpack"]})
    transport.outcomes.append(TransportNetworkError())
    for alert in (sent, filtered):
        notifier.submit(alert, None)
    assert notifier.drain()
    response = client.get("/api/notifications/telegram/deliveries", params={"alert_id": sent["id"]})
    assert [e["status"] for e in response.json()["deliveries"]] == ["sent"]
    response = client.get("/api/notifications/telegram/deliveries", params={"status": "filtered"})
    assert [e["alert_id"] for e in response.json()["deliveries"]] == [filtered["id"]]
    assert client.get("/api/notifications/telegram/deliveries", params={"alert_id": "../x"}).status_code == 422
    texts = [client.get(path).text for path in ("/api/notifications/telegram", "/api/notifications/telegram/deliveries",
                                                "/openapi.json")]
    stored = [p.read_bytes() for p in notifier.root.iterdir() if p.is_file()]
    secret = TOKEN.split(":")[1]
    assert all(secret not in t for t in texts) and secret not in caplog.text
    assert all(secret.encode() not in b for b in stored)
