# Action Anticipation

Documentation and data contracts for the Action Anticipation component.

## Documentation

- [Event Definitions](event-definitions.md)
- [Annotation Protocol](annotation-protocol.md)
- [Evaluation Protocol](evaluation-protocol.md)

## Data Schemas

- [Annotation Schema](../schemas/action-anticipation/annotation.schema.json)
- [Observation Schema](../schemas/action-anticipation/observation.schema.json)
- [Forecast Schema](../schemas/action-anticipation/forecast.schema.json)
- [Latency Measurement Schema](../schemas/action-anticipation/latency-measurement.schema.json)

## Tests

- `tests/test_action_anticipation_schemas.py`
- `tests/test_action_anticipation_data_contracts.py`

Run all tests:

```bash
python -m pytest -q
