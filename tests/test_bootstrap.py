"""Block bootstrap: point values equal direct scores, CIs bracket them, runs repeat."""

import numpy as np
import pandas as pd
import pytest

from floodshield.evaluation.bootstrap import contingency_ci, median_nse_ci, month_blocks
from floodshield.evaluation.metrics import categorical_scores, nse


def _frame(seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2009-01-01", "2010-12-31")
    rows = []
    for g in ("A", "B", "C"):
        obs = rng.gamma(2.0, 50.0, len(dates))
        for lead in (2, 3):
            pred = obs * rng.lognormal(0, 0.3, len(dates))
            rows.append(pd.DataFrame({"gauge_id": g, "lead_day": lead, "target_date": dates,
                                      "pred": pred, "obs": obs, "threshold": np.quantile(obs, 0.95)}))
    f = pd.concat(rows, ignore_index=True)
    f["block"] = month_blocks(f["target_date"])
    return f


def test_contingency_point_matches_direct():
    f = _frame()
    ci = contingency_ci(f, margin=0.1, n_boot=200)
    alert = f["pred"] >= f["threshold"] * 0.9
    flood = f["obs"] > f["threshold"]
    direct = categorical_scores(int((flood & alert).sum()), int((flood & ~alert).sum()),
                                int((~flood & alert).sum()), int((~flood & ~alert).sum()))
    for key in ("pod", "far", "csi", "f1", "pss"):
        assert ci[key]["value"] == pytest.approx(direct[key])
        assert ci[key]["lo"] <= ci[key]["value"] <= ci[key]["hi"]


def test_median_nse_point_matches_direct():
    f = _frame()
    ci = median_nse_ci(f, n_boot=200)
    for lead, g in f.groupby("lead_day"):
        direct = np.median([nse(x["pred"].to_numpy(), x["obs"].to_numpy()) for _, x in g.groupby("gauge_id")])
        assert ci[lead]["value"] == pytest.approx(direct)
        assert ci[lead]["lo"] <= ci[lead]["value"] <= ci[lead]["hi"]


def test_same_seed_same_result():
    f = _frame()
    assert contingency_ci(f, 0.1, n_boot=100, seed=3) == contingency_ci(f, 0.1, n_boot=100, seed=3)


def test_paired_difference():
    from floodshield.evaluation.bootstrap import paired_csi_difference_ci
    a = _frame()
    same = paired_csi_difference_ci(a, a, 0.1, n_boot=200)
    assert same["csi_difference"] == 0 and same["lo"] == 0 and same["hi"] == 0
    better = a.assign(pred=0.5 * a["pred"] + 0.5 * a["obs"])   # closer to the truth
    d = paired_csi_difference_ci(a, better, 0.1, n_boot=200)
    assert d["csi_difference"] > 0 and d["lo"] > 0 and d["share_of_resamples_b_better"] > 0.95
