"""Phase 1 analysis on the validation years (2009-2012) only. No retraining.

Reads the saved ensemble forecasts (outputs/<run>_val_predictions.parquet, written
by scripts/evaluate.py) and rebuilds the two reference baselines from the
processed data. The test years are never loaded.

Writes to metrics/phase1/:
  margin_curves.csv       POD, FAR, CSI, F1, PSS, bias for alert margins -0.5..0.9,
                          model and both baselines, leads 2-4, common days
  skill_summary.json      ROC AUC, best-CSI margin, block-bootstrap 95% CIs
  per_gauge_margin_cv.json  per-gauge vs global alert margins, leave-one-year-out
  per_gauge.csv           per-gauge scores joined with catchment attributes
  failure_correlations.csv  Spearman correlation of per-gauge NSE with attributes

Usage:
    python scripts/phase1_validation_analysis.py [--run ens_perlead_hf5] [--n-boot 1000]
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from scipy.stats import spearmanr
from sklearn.metrics import roc_auc_score

from floodshield.data.sequence_dataset import load_split
from floodshield.evaluation.bootstrap import contingency_ci, median_nse_ci, month_blocks
from floodshield.evaluation.evaluator import (
    climatology_forecast,
    fit_climatology,
    persistence_forecast,
    target_matrix,
)
from floodshield.evaluation.metrics import categorical_scores, kge, nse
from floodshield.inference.risk_thresholds import headline_lead_days

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = REPO_ROOT / "metrics" / "phase1"
MARGINS = np.round(np.arange(-0.5, 0.9001, 0.01), 2)
CURRENT_MARGIN = 0.10           # configs/river_alert_policy.yaml
MIN_GAUGE_FLOOD_DAYS = 10       # per-gauge margin only when the fitting years have this many


def counts(pred: np.ndarray, obs: np.ndarray, thr: np.ndarray, margin: float) -> tuple[int, int, int, int]:
    alert, flood = pred >= thr * (1.0 - margin), obs > thr
    return (int(np.sum(flood & alert)), int(np.sum(flood & ~alert)),
            int(np.sum(~flood & alert)), int(np.sum(~flood & ~alert)))


def long_frame(arrays: dict, obs: np.ndarray, thresholds: np.ndarray, ids: list, target_dates: np.ndarray,
               leads: list, keep: np.ndarray) -> pd.DataFrame:
    """One row per (forecast, lead, sample, gauge) where ``keep`` is true."""
    parts = []
    n, _, N = obs.shape
    for name, pred in arrays.items():
        for lead in leads:
            k = lead - 1
            m = keep[:, k, :]
            si, gi = np.nonzero(m)
            parts.append(pd.DataFrame({
                "forecast": name, "lead_day": lead, "gauge_id": np.array(ids, dtype=object)[gi],
                "target_date": target_dates[si, k], "pred": pred[si, k, gi], "obs": obs[si, k, gi],
                "threshold": thresholds[gi]}))
    f = pd.concat(parts, ignore_index=True)
    f["block"] = month_blocks(f["target_date"])
    f["year"] = pd.to_datetime(f["target_date"]).dt.year
    return f


def best_csi_margin(frame: pd.DataFrame) -> float:
    p, o, t = frame["pred"].to_numpy(), frame["obs"].to_numpy(), frame["threshold"].to_numpy()
    csi = [categorical_scores(*counts(p, o, t, m))["csi"] for m in MARGINS]
    csi = np.nan_to_num(np.array(csi), nan=-1.0)
    return float(MARGINS[int(np.argmax(csi))])   # ties: smallest margin


def per_gauge_margin_cv(model: pd.DataFrame) -> dict:
    """Leave-one-validation-year-out: choose margins on 3 years, score the 4th, sum counts."""
    years = sorted(model["year"].unique())
    totals = {"fixed_0.10": np.zeros(4, int), "global_cv": np.zeros(4, int), "per_gauge_cv": np.zeros(4, int)}
    chosen = []
    for held in years:
        fit, test = model[model["year"] != held], model[model["year"] == held]
        g_margin = best_csi_margin(fit)
        margins = {}
        for gid, gfit in fit.groupby("gauge_id"):
            enough = int((gfit["obs"] > gfit["threshold"]).sum()) >= MIN_GAUGE_FLOOD_DAYS
            margins[gid] = best_csi_margin(gfit) if enough else g_margin
        chosen.append({"held_out_year": int(held), "global_margin": g_margin,
                       "gauges_with_own_margin": int(sum(
                           int((g["obs"] > g["threshold"]).sum()) >= MIN_GAUGE_FLOOD_DAYS
                           for _, g in fit.groupby("gauge_id")))})
        p, o, t = test["pred"].to_numpy(), test["obs"].to_numpy(), test["threshold"].to_numpy()
        totals["fixed_0.10"] += counts(p, o, t, CURRENT_MARGIN)
        totals["global_cv"] += counts(p, o, t, g_margin)
        gm = test["gauge_id"].map(margins).to_numpy()
        alert, flood = p >= t * (1.0 - gm), o > t
        totals["per_gauge_cv"] += (int(np.sum(flood & alert)), int(np.sum(flood & ~alert)),
                                   int(np.sum(~flood & alert)), int(np.sum(~flood & ~alert)))
    result = {name: {**{k: round(v, 4) for k, v in categorical_scores(*c.tolist()).items()},
                     "hits": int(c[0]), "misses": int(c[1]), "false_alarms": int(c[2])}
              for name, c in totals.items()}
    return {"objective": "maximise CSI pooled over leads 2-4 on the 3 fitting years",
            "min_gauge_flood_days": MIN_GAUGE_FLOOD_DAYS, "folds": chosen, "scores_on_held_out_years": result}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", default="ens_perlead_hf5")
    parser.add_argument("--n-boot", type=int, default=1000)
    args = parser.parse_args()

    train_cfg = yaml.safe_load((REPO_ROOT / "configs" / "training.yaml").read_text())
    processed = REPO_ROOT / train_cfg["processed_dir"]
    data = load_split(processed, "validation")
    q, dates, ids, t_index, H = (data["q_m3s"], data["dates"], data["gauge_ids"], data["t_index"],
                                 data["horizon_days"])
    n, N = len(t_index), len(ids)

    frame = pd.read_parquet(REPO_ROOT / "outputs" / f"{args.run}_val_predictions.parquet")
    pred = frame["predicted_m3s"].to_numpy().reshape(n, H, N)
    obs = target_matrix(q, t_index, H)
    if not np.allclose(np.nan_to_num(frame["observed_m3s"].to_numpy().reshape(n, H, N), nan=-1),
                       np.nan_to_num(obs, nan=-1)):
        raise ValueError("saved forecasts do not line up with the processed validation data")
    if list(frame["gauge_id"].iloc[:N]) != ids:
        raise ValueError("gauge order differs between the saved forecasts and the data")

    tr = train_cfg["split"]["train"]
    clim = climatology_forecast(fit_climatology(q, dates, tr["start"], tr["end"],
                                                train_cfg["baselines"]["climatology_window_days"]),
                                dates, t_index, H)
    pers = persistence_forecast(q, t_index, H)

    w = train_cfg["warning"]
    thr_table = pd.read_csv(REPO_ROOT / "configs" / "flow_thresholds.csv", dtype={"gauge_id": str})
    thresholds = thr_table.set_index("gauge_id").loc[ids, f"q{round(w['threshold_quantile'] * 100):d}"].to_numpy()
    leads = headline_lead_days(w["assumed_data_lag_days"], H)
    target_dates = np.stack([dates[t_index + k + 1].to_numpy() for k in range(H)], axis=1)

    common = np.isfinite(obs) & np.isfinite(pers) & np.isfinite(clim)
    arrays = {"model": pred, "seasonal_average": clim, "same_as_yesterday": pers}
    cf = long_frame(arrays, obs, thresholds, ids, target_dates, leads, common)
    own = long_frame({"model": pred}, obs, thresholds, ids, target_dates, leads, np.isfinite(obs))

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Margin curves (common days).
    rows = []
    for (name, lead), g in cf.groupby(["forecast", "lead_day"]):
        p, o, t = g["pred"].to_numpy(), g["obs"].to_numpy(), g["threshold"].to_numpy()
        for m in MARGINS:
            c = counts(p, o, t, m)
            rows.append({"forecast": name, "lead_day": lead, "margin": m, "hits": c[0], "misses": c[1],
                         "false_alarms": c[2], "correct_negatives": c[3], **categorical_scores(*c)})
    curves = pd.DataFrame(rows)
    curves.round(6).to_csv(OUT_DIR / "margin_curves.csv", index=False)

    # 2. Threshold-free skill and CIs.
    summary = {"run": args.run, "split": "validation 2009-2012", "leads": leads,
               "note": "future_rain mode observed: real IMD rain for the forecast days, so optimistic.",
               "roc_auc_common_days": {}, "best_csi_common_days": {}, "at_margin_0.10_common_days": {},
               "bootstrap_95ci_model_own_days": {}}
    for (name, lead), g in cf.groupby(["forecast", "lead_day"]):
        label = (g["obs"] > g["threshold"]).to_numpy()
        summary["roc_auc_common_days"].setdefault(name, {})[int(lead)] = round(
            float(roc_auc_score(label, (g["pred"] / g["threshold"]).to_numpy())), 4)
        c = curves[(curves["forecast"] == name) & (curves["lead_day"] == lead)]
        best = c.loc[c["csi"].idxmax()]
        summary["best_csi_common_days"].setdefault(name, {})[int(lead)] = {
            "margin": float(best["margin"]), "csi": round(float(best["csi"]), 4),
            "pod": round(float(best["pod"]), 4), "far": round(float(best["far"]), 4)}
        at = c[np.isclose(c["margin"], CURRENT_MARGIN)].iloc[0]
        summary["at_margin_0.10_common_days"].setdefault(name, {})[int(lead)] = {
            k: round(float(at[k]), 4) for k in ("pod", "far", "csi", "f1", "pss", "bias")}
    for lead, g in own.groupby("lead_day"):
        summary["bootstrap_95ci_model_own_days"][int(lead)] = {
            "block": "calendar month, all gauges together", "n_boot": args.n_boot,
            "flood_scores_margin_0.10": contingency_ci(g, CURRENT_MARGIN, n_boot=args.n_boot),
            "median_nse": median_nse_ci(g, n_boot=args.n_boot)[int(lead)]}
    pooled = own.copy()
    summary["bootstrap_95ci_model_own_days"]["leads_2_4_pooled"] = {
        "flood_scores_margin_0.10": contingency_ci(pooled, CURRENT_MARGIN, n_boot=args.n_boot)}
    (OUT_DIR / "skill_summary.json").write_text(json.dumps(summary, indent=1))

    # 3. Per-gauge alert margins, honestly cross-validated.
    cv = per_gauge_margin_cv(own)
    (OUT_DIR / "per_gauge_margin_cv.json").write_text(json.dumps(cv, indent=1))

    # 4. Per-gauge table and failure analysis.
    static = pd.read_csv(processed / "static_features.csv", header=[0, 1], index_col=0)["raw"]
    static.index = static.index.astype(str).str.zfill(5)
    prow = []
    for gid, g in own.groupby("gauge_id"):
        per_lead = [(nse(x["pred"].to_numpy(), x["obs"].to_numpy()), kge(x["pred"].to_numpy(), x["obs"].to_numpy()))
                    for _, x in g.groupby("lead_day")]
        c = counts(g["pred"].to_numpy(), g["obs"].to_numpy(), g["threshold"].to_numpy(), CURRENT_MARGIN)
        s = categorical_scores(*c)
        prow.append({"gauge_id": gid, "basin": "godavari" if gid.startswith("03") else "mahanadi",
                     "nse_leads_2_4": float(np.mean([a for a, _ in per_lead])),
                     "kge_leads_2_4": float(np.mean([b for _, b in per_lead])),
                     "scored_days": int(len(g) / len(leads)), "flood_days": int(c[0] + c[1]),
                     "pod": s["pod"], "far": s["far"], "csi": s["csi"]})
    per_gauge = pd.DataFrame(prow).set_index("gauge_id").join(static)
    per_gauge.sort_values("nse_leads_2_4").round(4).to_csv(OUT_DIR / "per_gauge.csv")
    corr = []
    for col in static.columns:
        rho, p = spearmanr(per_gauge["nse_leads_2_4"], per_gauge[col], nan_policy="omit")
        corr.append({"attribute": col, "spearman_rho": round(float(rho), 3), "p_value": round(float(p), 4)})
    pd.DataFrame(corr).sort_values("p_value").to_csv(OUT_DIR / "failure_correlations.csv", index=False)

    print(json.dumps({k: summary[k] for k in ("roc_auc_common_days", "best_csi_common_days",
                                              "at_margin_0.10_common_days")}, indent=1))
    print(json.dumps(cv["scores_on_held_out_years"], indent=1))
    print(per_gauge.sort_values("nse_leads_2_4").head(6)[["basin", "nse_leads_2_4", "csi", "num_dams",
                                                          "total_storage_m3", "log10_area_km2"]].round(3))
    print(pd.DataFrame(corr).sort_values("p_value").head(6).to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
