"""Yes/no forecast scores against hand-computed values (v1 test, lead day 2)."""

import math

import pytest

from floodshield.evaluation.metrics import categorical_scores


def test_v1_lead2_values():
    s = categorical_scores(hits=3056, misses=1049, false_alarms=1875, correct_negatives=84093)
    assert s["pod"] == pytest.approx(0.744458, abs=1e-6)
    assert s["far"] == pytest.approx(0.380247, abs=1e-6)
    assert s["csi"] == pytest.approx(3056 / 5980)
    assert s["f1"] == pytest.approx(6112 / 9036)
    assert s["bias"] == pytest.approx(4931 / 4105)
    assert s["pss"] == pytest.approx(3056 / 4105 - 1875 / 85968)


def test_perfect_and_empty():
    perfect = categorical_scores(10, 0, 0, 90)
    assert perfect["csi"] == 1 and perfect["far"] == 0 and perfect["pss"] == 1
    empty = categorical_scores(0, 0, 0)
    assert all(math.isnan(v) for v in empty.values())


def test_pss_needs_correct_negatives():
    assert math.isnan(categorical_scores(5, 5, 5)["pss"])
