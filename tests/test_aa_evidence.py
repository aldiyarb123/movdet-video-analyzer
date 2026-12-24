import numpy as np

from src.evaluation.aa_evidence import error_cases, exact_comparison, link_cases, operating_points
from src.evaluation.aa_metrics import Alert, TargetEvent


def test_strict_false_alert_count_and_case_links():
    event = TargetEvent("take", "pickup", 3, frozenset({1}), None, 4.0, True)
    correct = Alert("take", 3, (1,), "pickup", 3.5)
    wrong = Alert("take", 9, (1,), "pickup", 2.0)
    first = operating_points(np.array([0.8, 0.6]),
                             lambda t: ([correct, wrong] if t <= 0.6 else [correct]),
                             [event], 1.0, 1.0, 0.1)
    second = operating_points(np.array([0.8]), lambda _: [wrong], [event], 1.0, 1.0, 0.1)
    equal = exact_comparison({"first": {0: first[0]}, "second": second})
    assert len(equal) == 1 and equal[0]["false_alerts"] == 0
    assert equal[0]["models"]["first"]["true_positive"] == 1
    assert equal[0]["models"]["second"]["alerts_enabled"] is False

    cases = error_cases([wrong], [event], 1.0, 1.0)
    assert [c["kind"] for c in cases] == ["false_alert", "missed_event"]
    report = link_cases({"horizons": {"1": cases}}, {"take": "job1"})
    _, miss = report["horizons"]["1"]
    assert miss["observed_cause"] is None
    assert miss["clip_url"] == "/api/jobs/job1/video#t=2.000,6.000"
    assert miss["viewer_url"] == "/#/jobs/job1?t=4.000"
