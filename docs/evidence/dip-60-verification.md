# DIP-60 verification

Date: 10 December 2026 (Asia/Almaty). Branch: `DIP-60-alerts-history`.
Base: `f18ed48` from the separate evaluation compatibility fix (PR #36),
on top of `main` at `b79f135`. Merge that prerequisite first when reviewing the stack.

## Automated results

```text
python -m pytest -q
299 passed, 1 existing Starlette/httpx deprecation warning, 32.17 s

python -m pytest -q tests/test_alerts.py
12 passed (subsequently included in the full 299-test run)

npm run build
passed
npm run lint
passed
npm test
72 passed

python -m src.backend.export_openapi docs/api/openapi.json
24 HTTP paths
```

The new cases check production rejection of diagnostic forecasts; action/object/
score/quality/expiry selection; inclusive grouping and immutable first issue time;
model/policy/horizon/source isolation; concurrent replay transactions; restart;
insert-stable pagination and filtering; independent versioned human review; page
exports and CSV formula escaping; storage failure, missing clips and pending
recovery; bounded recording capacity; actual H.264 encoding/decoding; and camera
storage without a WebSocket consumer.

The complete file-job test runs actual PyTorch inference with explicitly marked
`test_fixture` weights, controlled detector/pose fixtures and a real video decoder.
A private pytest injection permits those diagnostic forecasts in its temporary
store; no equivalent HTTP/production option exists. It checks job -> repeated GRU
forecasts -> grouped history -> H.264 clip -> HTTP 200/206 byte ranges -> job deletion
with retained evidence. End-of-source post-roll is honestly marked partial.
This verifies integration, not action accuracy.

Environment: Apple M1 Pro, macOS 26.2 arm64, Python 3.12.10, PyTorch 2.15.0,
Ultralytics 8.4.231, Node 24.11.1. Local official YOLO weights were available for
the existing detector smoke test. No weights, recordings or private paths are
committed. The CPU GRU CI job also runs `tests/test_alerts.py` with PyTorch and the
packaged FFmpeg encoder installed.

## Actual HTTP smoke with existing public footage

An isolated loopback server used `MOVDET_PROCESSOR=pipeline` and a private ignored
output directory. The existing H.264 public bus-pan diagnostic was uploaded via
HTTP: **120 frames, 12 FPS, 8 tracks, 7 moving**, completed without processing error.
Alerts/recording were left off, so history correctly remained empty. JSON and CSV
history exports returned 200. An anticipation+alerts request without installed
weights returned 503 `model_not_found` before a forecast job could start.
Raw aggregate receipt: [dip-60-http-smoke.json](dip-60-http-smoke.json).

No synthetic alert was presented as a prediction on this public clip. No webcam
or personal footage was recorded for this verification.

## Limits and remaining work

The alert/history/clip backend is implemented and its interfaces are documented
in [DIP-60](../action-anticipation/dip-60.md). Another member reviews the PR before
merge. The frontend forecast/history screens retain their own tasks; recording
is opt-in through settings. A real trained artifact and independent event-quality
evaluation remain outstanding. Live evidence was checked with a controlled
capture fixture, not a trained-model camera incident. The existing camera/RTSP
transport has its separate DIP-56 checks.

Clips use sampled preview frames and explicitly report partial coverage/gaps;
they do not replace a full-rate CCTV archive. Resource limits and encoder/storage
errors remain visible in history. Run one backend per data directory; keep that
directory on persistent storage. No model probability or action-quality claim
follows from these functional tests.
