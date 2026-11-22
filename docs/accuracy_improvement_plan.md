# Accuracy improvement plan (for the research paper)

Goal: build a better model, "v2", and a paper that holds up to review. The paper
should report v1 (today) and v2 side by side, with baselines, ablations and
honest limitations.

## Where we start (v1, test years 2013–2018, lead days 2–4)

| Metric | v1 |
|---|---|
| Flood days caught (POD) | 0.74 |
| Alerts false (FAR) | 0.38 |
| CSI | 0.51 |
| F1 | 0.68 |
| Median NSE / KGE | 0.62 / 0.63 |

Source: `metrics/final_test_results.csv`. Plain accuracy (0.97) is not a
headline metric, because 95% of days are non-flood days.

---

## Progress log

**Phase 0 (done, 2026-11-23).**
- CUDA PyTorch 2.14.1+cu130 is running on the RTX 3050. `device: auto` picks
  CUDA, then MPS, then CPU.
- Training data rebuilt from the CAMELS-IND zip.
- Parity: re-scoring the v1 ensemble on validation reproduced every flood
  count exactly. The largest numeric difference was 1.2e-6.
- Speed: 176 s per epoch on the RTX 3050, about 40 minutes per run. A
  vectorised scan was tried and was 3x slower, so it was not kept.

**Phase 1 (done).** `scripts/phase1_validation_analysis.py` writes to
`metrics/phase1/`. Validation 2009�2012, leads 2�4:
- CSI 0.525 (95% CI 0.45�0.58), POD 0.80, FAR 0.39, median NSE 0.67
  (CI 0.57�0.73). ROC AUC 0.981, vs 0.92�0.94 for the two baselines.
- The intervals are wide because there are only 4 years. Compare models with
  `paired_csi_difference_ci` in `src/floodshield/evaluation/bootstrap.py`,
  not by checking whether their intervals overlap.
- **Per-gauge alert margins: no gain.** Leave-one-year-out CSI was 0.5251,
  vs 0.5236 for a cross-validated global margin and 0.5246 for the fixed 0.10.
  They only trade caught floods for fewer false alarms. The 0.10 margin is
  already close to the best-CSI setting (0.04�0.07), so further gains must
  come from the model.
- **Failure analysis:** per-gauge NSE rises strongly with catchment area
  (Spearman 0.64, p < 0.001). Small, fast catchments are the weak spot. Dam
  counts also correlate positively, but only because larger catchments have
  more dams.

**Phase 2 and 3a:** queued (`configs/experiments/phase2.yaml`,
`configs/experiments/phase3a_seeds.yaml`). Results go to
`metrics/experiments.csv`.

---

## Rules for every experiment (decide these before running anything)

1. **Make choices on validation data only (2009–2012).** The 2013–2018 test
   years are touched once more, in Phase 5, for the frozen v2 model.
2. **Pick the selection metric in advance:** mean CSI over lead days 2–4 on
   validation. Median NSE is the tie-breaker. Write this in the paper.
3. **Seeds:** screen a setting with 1 seed. Confirm the top candidates with 3
   seeds and report mean ± std.
4. **Log every run, including the failures**, in `metrics/experiments.csv`:
   run name, config diff, seed, val CSI, POD, FAR, NSE, KGE, epochs, minutes.
   Reviewers trust a complete log.
5. **Change one thing at a time**, then combine the winners in Phase 3g.

---

## Phase 0: Set up this Windows machine (about half a day)

The laptop has an RTX 3050 (6 GB), but the installed PyTorch is CPU-only
(`2.14.1+cpu`). The code also only picks between MPS and CPU.

- [ ] Install a CUDA build of PyTorch and confirm `torch.cuda.is_available()`.
- [ ] `python -m pip install -e .`, because `scripts/train.py` cannot import
      `floodshield` right now.
- [ ] Add CUDA to `src/floodshield/utils/device.py` (`get_device`) and to
      `utils/reproducibility.py` (seeding). Allow `device: cuda` in
      `configs/model.yaml` and `configs/training.yaml`, and add a test.
- [ ] Rebuild the processed data: `data/processed/` is empty. Only the
      CAMELS-IND zip is present. Run `download_data.py` (verifies it),
      `build_forcing_table.py` and `build_training_data.py`.
      HydroRIVERS is only needed to rebuild the graph, and
      `configs/graph_edges.csv` is already tracked.
- [ ] **Parity gate:** run `scripts/evaluate.py` on the three existing
      checkpoints. The validation metrics must match
      `metrics/ens_perlead_hf5_val_metrics.json`. Don't continue until they do.
- [ ] Retrain one v1 seed on CUDA and record the time per epoch (v1 took about
      150 s per epoch on MPS and stopped at epoch 14, best epoch 6). Check that
      validation scores land within seed noise of the MPS run.

## Phase 1: Better evaluation, no retraining (1–2 days)

- [ ] Add CSI, F1 and the Peirce skill score to
      `src/floodshield/evaluation/metrics.py`, with tests.
- [ ] Add **block-bootstrap confidence intervals** (resampling whole years or
      monsoon seasons) for CSI and NSE, so v1 and v2 differences can be called
      significant or not.
- [ ] **POD-vs-FAR curve:** extend `scripts/sweep_alert_margin.py` to cover
      margins from −0.3 to +0.3 and plot the curve for the model and both
      baselines. Report the area under it as a threshold-free skill score.
- [ ] **Per-gauge alert margins**, tuned on validation (fall back to the global
      0.10 for gauges with fewer than about 5 validation flood days). This is
      cheap and directly lowers FAR.
- [ ] Per-gauge NSE map and a failure analysis of the gauges below zero NSE:
      dams (`num_dams`, `total_storage`), catchment size, data gaps.

## Phase 2: Baselines and ablations reviewers expect (3–5 days, mostly compute)

Most of these are already config flags.

| Experiment | How |
|---|---|
| No river graph | `graph.enabled: false` |
| Last-step vs per-lead decoder | `decoder: last_step` / `per_lead` (runs exist) |
| High-flow weight 1 / 5 / 10 | `--high-flow-weight` (hf5 and hf10 runs exist) |
| No static features | new flag that zeroes the static projection |
| **LSTM baseline** (Kratzert-style, same inputs, same loss) | new `models/lstm.py`, about the same parameter count |
| Persistence and seasonal average | already in `evaluator.py` |
| XGBoost residual | already reported (`metrics/xgb_residual_2012_summary.md`) |

## Phase 3: Improvements (validation only; ordered cheapest first)

### 3a. Larger ensemble
- [ ] Train seeds until there are 10. Plot validation CSI and NSE against
      ensemble size (1 to 10) to show where the gain levels off.

### 3b. Training schedule
- v1 peaks at epoch 6 and then stops improving, which suggests the learning
  rate is too high or the model overfits early.
- [ ] Try learning rate 3e-4 with a cosine schedule plus warm-up, dropout
      0.1 / 0.2, and weight decay 1e-4 / 1e-3.

### 3c. Model size and window length
- [ ] `d_model` ∈ {32, 64, 128}, `num_layers` ∈ {2, 3, 4}, `d_state` ∈ {8, 16}.
- [ ] `window_days` ∈ {90, 180, 365}, for slow groundwater and reservoir memory.
- Watch GPU memory (6 GB): lower `batch_size` if needed and note it in the log.

### 3d. More weather inputs
`configs/model.yaml` already lists every CAMELS-IND forcing column
(`feature_list_all_camels`).
- [ ] Add groups one at a time: `pet`; soil moisture `sm_lvl1–4`; `rel_hum`;
      `srad_sw`.
- **Caveat for the paper:** these have **no live source**. Report them as an
  offline result and keep the live model on rain and temperature only (or use
  ERA5-Land soil moisture, which can be fetched live).

### 3e. Loss
- [ ] Basin-normalised NSE loss (NSE*), instead of or added to the Huber loss.
- [ ] A **flood-probability output** (a second head trained with
      cross-entropy on "flow above q95"), trained together with the flow
      forecast. Alerts then use a calibrated probability, and the paper gets a
      Brier score and a reliability diagram.

### 3f. Recent river readings as input (biggest expected gain, biggest code change)
- [ ] New variant: add observed flow up to day t−1 (matching the one-day data
      lag) as an input channel plus a "missing" mask channel. Missing days
      stay missing; nothing is filled in.
- [ ] Touches `models/stg_mamba.py` (the `forward` inputs),
      `scripts/build_training_data.py`, and `tests/test_leakage.py`. The
      leakage tests must prove no target-day flow is ever seen.
- Keep the weather-only model too. The paper compares the two:
  "weather-only (works at ungauged or late-reporting sites)" vs
  "weather + recent flow".

### 3g. Pre-train on more catchments
- [ ] Build forcings for all 242 CAMELS-IND gauges. Pre-train the Mamba part
      (graph off) on all of them, then fine-tune the full model on the 46
      gauges.
- Most compute. Do it only after 3a–3e show which setup to scale.

### 3h. Combine
- [ ] Stack the winning settings. Confirm with 3 seeds and then the full
      ensemble. Freeze the config as `configs/v2/` and write
      `docs/v2_decision_log.md` (every choice, with the validation numbers
      behind it).

## Phase 4: Make the scores realistic (2–3 days)

The headline scores feed in recorded rain for the four forecast days, which is
optimistic. Bracket the truth:
- [ ] **Upper bound:** recorded future rain (as now).
- [ ] **Lower bound:** no future rain at all (future rain masked).
- [ ] **In between:** noisy future rain (`future_rain.mode: noisy`, the hook
      already exists). Fit the error model by comparing archived
      Open-Meteo/GFS forecasts with IMD rain for 2010 only.
- [ ] Live gap: refit `scripts/fit_weather_correction.py` on more years than
      2010, and repeat the 2012 Open-Meteo check.

## Phase 5: The one-time v2 test

- [ ] Freeze code at a tagged commit (`v2-final`) and record the config hash.
- [ ] Give `scripts/run_final_test.py` a new lock path for v2
      (`once_lock.py` never deletes the v1 lock), run it **once**, and commit
      the outputs.
- [ ] Report v1 and v2 together with bootstrap confidence intervals. If v2 is
      not better, report that too.

## Phase 6: Paper material

Tables:
1. Data and splits.
2. Main results (v1, v2 and baselines; POD, FAR, CSI, F1, NSE, KGE; leads 2–4).
3. Ablations.
4. Future-rain bracket.
5. Live vs IMD weather.

Figures:
1. River graph map.
2. Architecture diagram.
3. POD-vs-FAR curves.
4. Per-gauge NSE map.
5. Hydrographs of 2–3 major test floods.
6. Skill vs lead day.
7. Ensemble-size curve.
8. Reliability diagram (if 3e lands).

Limitations to state:
- Split chosen after looking at data coverage.
- Recorded rain stands in for forecast rain.
- Only 46 gauges in two basins.
- Dams are not modelled explicitly.
- The model is daily, so it gives the day of a flood, not the hour.

---

## Compute estimate

On this RTX 3050, expect roughly 10–30 minutes per training run (to be
confirmed in Phase 0).

| Phase | Runs | Approx. GPU time |
|---|---|---|
| 0 (parity + one retrain) | 1 | < 1 h |
| 2 (ablations, 3 seeds) | ~15 | 5–8 h |
| 3a–3e (screen 1 seed, confirm 3) | ~40 | 12–20 h |
| 3f flow input | ~6 | 2–3 h |
| 3g pre-training | ~4 (longer runs) | 8–15 h |

Runs can go overnight in the background. Phases 1, 2 and 3a–3b can start
together once Phase 0 passes.

## Suggested order

Phase 0 → Phase 1 → (Phase 2 and 3a–3b together) → 3c–3e → 3f → 3g →
3h → Phase 4 → Phase 5 → Phase 6.
