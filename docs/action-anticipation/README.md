# Action Anticipation

Documentation and data contracts for the Action Anticipation component.

## Documentation

- [Event Definitions](event-definitions.md)
- [Annotation Protocol](annotation-protocol.md)
- [Evaluation Protocol](evaluation-protocol.md)
- [Recording to training: team handoff](recording-to-training.md)
- [GRU training](dip-57.md)
- [File/camera GRU integration](dip-58.md)
- [Model upload, activation and rollback API](dip-69.md)
- [Persistent alerts, history and evidence API](dip-60.md)
- [Forecast log, evidence review and UX check](dip-62.md)
- [Frame-to-forecast and frame-to-alert latency benchmark](dip-79.md)
- [Frame-accurate annotation and independent-label comparison](dip-76.md)
- [Recovery under capture, decoding and queue failures](dip-80.md)
- [Searchable object-event timeline](dip-74.md)
- [Review of missed events and false alerts](dip-77.md)

- [Usability test: forecast log](usability-test.md)
- [Search-time study: basic player vs MotionScope](search-time-study.md)
- [Operator questionnaire and repeated SUS](dip-78-interviews-sus.md)
- [Defense scenario](defense-scenario.md)

## Data Schemas

- [Annotation Schema](../schemas/action-anticipation/annotation.schema.json)
- [Observation Schema](../schemas/action-anticipation/observation.schema.json)
- [Runtime forecast schema](../schemas/action-anticipation/runtime-forecast.schema.json) — implemented file/camera output
- [Alert resource schema](../schemas/action-anticipation/alert.schema.json) — persistent history and manual review
- [Initial forecast proposal](../schemas/action-anticipation/forecast.schema.json) — request-oriented examples
- [Latency Measurement Schema](../schemas/action-anticipation/latency-measurement.schema.json)

## Tests

- `tests/test_action_anticipation_schemas.py`
- `tests/test_action_anticipation_data_contracts.py`

Run all tests:

```bash
python -m pytest -q
