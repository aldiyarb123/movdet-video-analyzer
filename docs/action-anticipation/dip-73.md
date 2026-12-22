# DIP-73: send configurable Telegram alerts with a frame and clip link

Issue: [DIP-73](https://movdet-video-analyzer.youtrack.cloud/issue/DIP-73). Owner: Alikhan.
Parent: DIP-66. Related: [DIP-60](dip-60.md) (alerts API, history and evidence clips),
[DIP-62](dip-62.md) (alert page in the UI). Depends on: DIP-70.

## Behavior

```text
forecast -> AlertStore.ingest (DIP-60) -> {"alert", "created"}
                 │ created == True only for the FIRST forecast of an alert group
                 ▼
AlertSession._notify -> TelegramNotifier.submit(alert, frame)      non-blocking queue
                 ▼ background thread "telegram-alerts"
   filtered?      disabled | action | object class | score < min_score  -> log "filtered"
   rate limited?  >= N sends in the last 60 s (sliding window)          -> log "rate_limited"
   send           sendPhoto (frame JPEG <= 1280 px + caption) or sendMessage (no frame)
                  -> log "sent" | "failed" (error code)
```

Code: `src/backend/telegram.py` (settings, transport, delivery log, notifier),
`src/backend/notification_api.py` (router, tag `notifications`), hook in
`src/vision/alert_evidence.py` (`AlertSession.feed`, where `created` and the frame are known).

- **Once per new alert.** Forecasts merged into an existing alert (same group within
  `grouping_window_s`) never notify again.
- **Never blocking.** `submit` only puts the alert into a bounded queue (32 entries). Processing
  and alert ingestion never wait for Telegram. If the queue is full the delivery is logged as
  `failed / queue_full`. Any notifier error is caught, so the alert is always stored first.
- **Frame.** The frame that produced the alert: the evidence JPEG when clips are recorded, otherwise
  the current BGR frame. It is resized to a maximum edge of 1280 px and re-encoded on the
  background thread. If no frame is available or it cannot be decoded, a text message is sent and
  logged as `sent / frame_unavailable`.
- **Message (plain text).** It contains:
  - action and object class;
  - source: file job ID and video time, or camera source;
  - issue timestamp;
  - **model score**, explicitly "not a probability", and the horizon;
  - model version;
  - a link `<public_base_url>/#/alerts/<alert_id>` to the DIP-62 alert page.

  The clip may still be encoding, and the alert page shows its state.
- **Transport.** `BotApiTransport` calls `sendPhoto` / `sendMessage` with a 5 s timeout. It retries
  **once** only on network errors (connection/timeout). HTTP 4xx and 5xx are not retried and are
  logged as `http_<status>`. Tests use a fake transport with the same interface.
- **Camera workers.** Live cameras run in a separate process with their own notifier. It reads the
  same `telegram.json` and token environment variable. The rate limit is counted in SQLite inside
  one `BEGIN IMMEDIATE` transaction, so file jobs and cameras share one limit.

## Settings

`<alerts_root>/telegram.json` (`<MOVDET_DATA_DIR>/alerts/telegram.json`), written atomically
(temporary file + `os.replace`):

| Field | Default | Validation |
|---|---|---|
| `enabled` | `false` | `chat_id` required when `true` |
| `chat_id` | `null` | numeric chat ID (may be negative) or `@channel` name: the test recipient |
| `actions` | `["pickup", "handover"]` | unique, non-empty subset |
| `object_classes` | `["laptop", "backpack", "suitcase"]` | unique, non-empty subset |
| `min_score` | `0.0` | 0..1, applied to the alert's first forecast score |
| `max_per_minute` | `5` | 1..60 (N) |
| `public_base_url` | `null` | http(s) UI origin without credentials/query/fragment, e.g. `http://127.0.0.1:5173`; without it the message contains the alert ID instead of a link |

Telegram filters apply **after** the DIP-60 alert policy (which already requires a trained model,
the model threshold and clean data quality). They only decide whether a stored alert is sent.

**Bot token:** read only from `MOVDET_TELEGRAM_BOT_TOKEN` at send time. It is not a settings
field, so `PUT` with an extra `bot_token` is rejected with 422. The API returns only
`token_configured: true/false`. HTTP errors from urllib carry the token in their URL; they are
mapped to codes and never logged or stored.

## Endpoints

| Method and path | Success | Errors |
|---|---|---|
| `GET /api/notifications/telegram` | 200; settings + `token_configured` | none |
| `PUT /api/notifications/telegram` | 200; saved settings + `token_configured` | 422 invalid settings; 503 `notification_settings_unavailable` |
| `POST /api/notifications/telegram/test` | 200 `{"status": "sent"}`; works while alerts are disabled; counts towards N | 409 `token_missing` / `chat_id_missing`; 429 `rate_limited`; 502 `http_<status>`, `network_error`, `transport_error` |
| `GET /api/notifications/telegram/deliveries?alert_id=&status=&limit=` | 200; newest first, `limit` 1..200 (default 50) | 422 invalid `alert_id`; 503 `delivery_log_unavailable` |

The alert detail response (`GET /api/alerts/{id}`) is unchanged. `AlertResource` is the
stored, schema-validated alert body, so delivery state is read from the delivery log with
`?alert_id=` instead.

### Delivery log

Table `telegram_deliveries` in `<alerts_root>/history.sqlite3`: `seq`, `alert_id` (null for test
messages), `kind` (`alert` | `test`), `status`, `reason`, `method`, `attempts`, `attempted_at`.
It holds no token, no API URL and no message text.

| Status | Reason / error code |
|---|---|
| `sent` | `null`, or `frame_unavailable` (text only) |
| `filtered` | `disabled`, `action_not_selected`, `object_class_not_selected`, `score_below_min` |
| `rate_limited` | `limit_<N>_per_minute` |
| `failed` | `token_missing`, `network_error` (after 1 retry), `http_400`/`http_403`/`http_429`/`http_5xx`, `transport_error`, `queue_full`, `notifier_error` |
| `sending` | transient: slot reserved, request in progress |

## Privacy

- Frames show people. Send them only to a **configured test recipient** you control (your own
  chat or a private test group), never to a public channel.
- Telegram stores delivered photos on its servers; deleting an alert in MotionScope does not
  delete the Telegram message.
- Delivery is off by default (`enabled: false`) and needs both a token in the environment and
  an explicit `chat_id`.
- The token lives only in the environment (`.env` is git-ignored). Rotate it with @BotFather
  (`/revoke`) if it leaks.

## Acceptance criteria

| # | Criterion | Implementation | Tests (`tests/test_telegram_alerts.py`) |
|---|---|---|---|
| 1 | Frame and alert/clip link for eligible alerts to the configured test recipient | `AlertSession._notify` on `created` alerts → `sendPhoto` with caption and `#/alerts/<id>` link | `test_allowed_new_alert_sends_one_photo_with_caption_and_link`, `test_camera_alert_names_the_camera_source`, `test_grouped_forecasts_do_not_send_again`, `test_missing_frame_sends_text_and_records_it` |
| 2 | Configure recipient, action filters and N per minute | `TelegramSettings`, `PUT /api/notifications/telegram`, atomic `telegram.json` | `test_settings_endpoint_round_trip_without_token`, `test_settings_validation` |
| 3 | Allowed delivery tested | as above; log `sent` | `test_allowed_new_alert_sends_one_photo_with_caption_and_link`, `test_test_endpoint_uses_transport_and_reports_errors` |
| 4 | Filtered delivery tested | `filter_reason` | `test_filtered_alerts_send_nothing_and_record_the_reason` (disabled, action, object class, score) |
| 5 | Rate-limited delivery tested | SQLite sliding window, fake clock | `test_rate_limit_is_a_sliding_minute_and_resumes`, `test_rate_limit_is_thread_safe`, `test_test_endpoint_is_rate_limited` |
| 6 | Failed delivery tested; alerts unaffected | retry policy in `_call`; errors caught in `submit`/`_notify` | `test_failed_delivery_is_logged_and_alert_processing_continues` (network ×2, network + OK, 400, 403, 500, exception), `test_token_missing_is_a_failed_delivery_without_sending`, `test_notifier_crash_does_not_break_alert_creation`, `test_ingestion_never_waits_for_telegram` |
| 7 | Token never exposed | environment only; error codes only | `test_bot_api_transport_hides_token_on_http_and_network_errors`, `test_deliveries_endpoint_filters_and_never_contains_the_token` (API responses, OpenAPI, logs, every file in the alerts directory) |

## Demo with your own bot

1. In Telegram, open **@BotFather**, send `/newbot` and choose a name and a username ending in `bot`.
   Copy the token it returns. Treat it like a password.
2. Open your new bot and press **Start** (a bot cannot message you first). To get your chat ID,
   open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and read
   `"chat":{"id":...}`. Do not paste that URL anywhere: it contains the token.
3. Start the API with the token only in the environment:
   ```bash
   export MOVDET_TELEGRAM_BOT_TOKEN='<TOKEN>'
   MOVDET_PROCESSOR=pipeline uvicorn src.backend.app:app      # API on :8000
   cd frontend && npm run dev                                  # UI on :5173
   ```
4. Configure and test:
   ```bash
   API=http://127.0.0.1:8000/api/notifications/telegram
   curl -s $API                                  # "token_configured": true, "enabled": false
   curl -s -X PUT $API -H 'Content-Type: application/json' -d '{
     "enabled": true, "chat_id": "<CHAT_ID>", "actions": ["pickup", "handover"],
     "object_classes": ["laptop", "backpack", "suitcase"], "min_score": 0.0,
     "max_per_minute": 5, "public_base_url": "http://127.0.0.1:5173"}'
   curl -s -X POST $API/test                     # {"status":"sent"}: the test message arrives
   ```
5. Run a file job that produces an alert. It needs the active trained GRU model ([DIP-69](dip-69.md))
   and a recording with a pickup or handover:
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/jobs -F video=@demo.mp4 -F 'settings={
     "classes": ["person", "backpack", "laptop", "suitcase"],
     "features": {"enabled": true}, "anticipation": {"enabled": true},
     "alerts": {"enabled": true}}'
   ```
   The photo with caption arrives within seconds of the alert. Open the link to see the alert
   page and its clip state.
6. Show the log and the filters:
   ```bash
   curl -s "$API/deliveries?limit=10"            # sent / filtered / rate_limited / failed
   # Set "max_per_minute": 1 and run again to show rate_limited, or "actions": ["handover"] for filtered.
   ```

Without a trained model or a suitable recording, run `python -m pytest -q tests/test_telegram_alerts.py`.
It exercises the same paths with a fake transport.

## Limitations

- One test recipient; no per-user subscriptions, Telegram commands or inline buttons.
- At-most-once, best effort: a delivery queued in a camera worker process is lost if the worker
  is stopped before the background thread sends it (logged as `sending` if already in flight).
  A server restart does not resend.
- The alert-page link works only where the UI address in `public_base_url` is reachable (e.g. the
  same machine or LAN); Telegram does not fetch it.
- 5xx responses are not retried (only network errors, once), as specified.
- The rate limit counts successful and in-flight sends; failed sends do not consume the budget.
- Settings have no UI yet; they are configured through the API.

## Follow-up

- Settings panel and delivery status on the alert page in the frontend (UI).
- Pass the token as a Docker secret in the release (DIP-72); `docker-compose.yml` already forwards
  `MOVDET_TELEGRAM_BOT_TOKEN` from the host environment (empty = off).
