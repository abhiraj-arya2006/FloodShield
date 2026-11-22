"""Run a queue of training experiments, score each on VALIDATION, and log every run.

Queue files live in configs/experiments/. Each group trains one config with
several seeds (run name <group>_s<seed>), scores every member, then scores the
mean of the members as <group>_ens. Groups may instead list existing runs
(``existing_runs``) to score without training.

Resumable: a run whose checkpoint and validation metrics already exist is not
retrained. Every scored run appends one row to metrics/experiments.csv,
including failures, so the log is complete.

Scores (leads 2-4 pooled, days with observed flow, validation 2009-2012 only):
  csi, pod, far at the queue's alert margin; best_csi over margins -0.5..0.9;
  roc_auc of forecast/threshold; median NSE and KGE (mean over leads 2-4).

Usage:
    python scripts/run_experiments.py configs/experiments/phase2.yaml [--dry-run]
"""

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from sklearn.metrics import roc_auc_score

from floodshield.evaluation.metrics import categorical_scores

REPO_ROOT = Path(__file__).resolve().parents[1]
LOG = REPO_ROOT / "metrics" / "experiments.csv"
LEADS = [2, 3, 4]
MARGINS = np.round(np.arange(-0.5, 0.9001, 0.01), 2)


def score_run(run: str, margin: float) -> dict:
    """Validation scores of a run from its saved predictions and metrics JSON."""
    frame = pd.read_parquet(REPO_ROOT / "outputs" / f"{run}_val_predictions.parquet",
                            columns=["gauge_id", "lead_day", "predicted_m3s", "observed_m3s", "mask"])
    thr = pd.read_csv(REPO_ROOT / "configs" / "flow_thresholds.csv", dtype={"gauge_id": str}).set_index("gauge_id")["q95"]
    f = frame[(frame["mask"] == 1) & frame["lead_day"].isin(LEADS)]
    p, o, t = f["predicted_m3s"].to_numpy(), f["observed_m3s"].to_numpy(), f["gauge_id"].map(thr).to_numpy()
    flood = o > t

    def at(m: float) -> dict:
        alert = p >= t * (1.0 - m)
        return categorical_scores(int(np.sum(flood & alert)), int(np.sum(flood & ~alert)),
                                  int(np.sum(~flood & alert)), int(np.sum(~flood & ~alert)))

    main = at(margin)
    best = max((at(m)["csi"], m) for m in MARGINS)
    metrics = json.loads((REPO_ROOT / "metrics" / f"{run}_val_metrics.json").read_text())
    return {"csi": main["csi"], "pod": main["pod"], "far": main["far"], "f1": main["f1"],
            "best_csi": best[0], "best_csi_margin": best[1], "roc_auc": float(roc_auc_score(flood, p / t)),
            "median_nse": float(np.mean([metrics["scores"][str(k)]["median_nse"] for k in LEADS])),
            "median_kge": float(np.mean([metrics["scores"][str(k)]["median_kge"] for k in LEADS]))}


def log_row(row: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame([row])
    if LOG.exists():
        frame = pd.concat([pd.read_csv(LOG), frame], ignore_index=True)
    frame.round(5).to_csv(LOG, index=False)


def run(cmd: list[str], log_path: Path) -> int:
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"\n$ {' '.join(cmd)}\n")
        fh.flush()
        return subprocess.run(cmd, cwd=REPO_ROOT, stdout=fh, stderr=subprocess.STDOUT).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("queue", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    queue = yaml.safe_load(args.queue.read_text())
    margin = float(queue.get("margin", 0.10))
    py = sys.executable
    logs = REPO_ROOT / "outputs" / "experiment_logs"
    logs.mkdir(parents=True, exist_ok=True)
    done = set(pd.read_csv(LOG)["run"]) if LOG.exists() else set()

    for group in queue["experiments"]:
        name, train_args = group["group"], [str(a) for a in group.get("args", [])]
        members = list(group.get("existing_runs", [])) or [f"{name}_s{s}" for s in group["seeds"]]
        for member, seed in zip(members, group.get("seeds", [None] * len(members))):
            ckpt = REPO_ROOT / "checkpoints" / f"{member}_best.pt"
            cmd_train = [py, "scripts/train.py", *train_args, "--seed", str(seed), "--run-name", member]
            cmd_eval = [py, "scripts/evaluate.py", "--run-name", member]
            print(f"[{datetime.now():%H:%M}] {member}", flush=True)
            if args.dry_run:
                print("   ", " ".join(cmd_train if not ckpt.exists() else cmd_eval))
                continue
            if member in done:
                print("    already logged, skipping", flush=True)
                continue
            start, status = time.time(), "ok"
            if not ckpt.exists():
                if group.get("existing_runs"):
                    raise FileNotFoundError(ckpt)
                status = "ok" if run(cmd_train, logs / f"{member}.log") == 0 else "train_failed"
            if status == "ok" and run(cmd_eval, logs / f"{member}.log") != 0:
                status = "eval_failed"
            row = {"time": f"{datetime.now():%Y-%m-%d %H:%M}", "queue": args.queue.stem, "group": name,
                   "run": member, "kind": "member", "seed": seed, "args": " ".join(train_args),
                   "status": status, "minutes": round((time.time() - start) / 60, 1)}
            if status == "ok":
                training = REPO_ROOT / "metrics" / f"{member}_training.json"
                if training.exists():
                    t = json.loads(training.read_text())
                    row.update(parameters=t.get("parameters"), best_epoch=t.get("best_epoch"),
                               epochs=t.get("epochs_trained"))
                row.update(score_run(member, margin))
            log_row(row)
            done.add(member)
            print(f"    {status}  csi {row.get('csi', float('nan')):.4f}  nse {row.get('median_nse', float('nan')):.4f}",
                  flush=True)

        ens = f"{name}_ens"
        if args.dry_run or ens in done or len(members) < 2:
            continue
        ok = all((REPO_ROOT / "checkpoints" / f"{m}_best.pt").exists() for m in members)
        status = "ok" if ok and run([py, "scripts/evaluate.py", "--run-name", ens, "--members", *members],
                                    logs / f"{ens}.log") == 0 else "eval_failed"
        row = {"time": f"{datetime.now():%Y-%m-%d %H:%M}", "queue": args.queue.stem, "group": name, "run": ens,
               "kind": f"ensemble_of_{len(members)}", "args": " ".join(train_args), "status": status}
        if status == "ok":
            row.update(score_run(ens, margin))
        log_row(row)
        done.add(ens)
        print(f"[{datetime.now():%H:%M}] {ens}  {status}  csi {row.get('csi', float('nan')):.4f}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
