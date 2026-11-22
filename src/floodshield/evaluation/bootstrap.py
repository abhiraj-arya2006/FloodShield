"""Block-bootstrap confidence intervals for flood scores and median NSE.

Days next to each other are not independent (a flood lasts several days, and
nearby gauges flood together), so whole blocks of calendar time are resampled,
with every gauge kept together inside a block. The default block is one
calendar month.

Inputs are long tables with one row per scored (gauge, lead day, target day):
columns ``gauge_id``, ``lead_day``, ``block``, ``pred``, ``obs`` and, for flood
scores, ``threshold``. Rows with no observed flow must already be removed.
"""

import numpy as np
import pandas as pd

from floodshield.evaluation.metrics import categorical_scores


def month_blocks(target_dates: pd.Series) -> pd.Series:
    """Block label = calendar month of the target day, e.g. '2010-07'."""
    return pd.to_datetime(target_dates).dt.strftime("%Y-%m")


def _resample_weights(n_blocks: int, n_boot: int, rng: np.random.Generator) -> np.ndarray:
    """(n_boot, n_blocks) counts of how often each block is drawn."""
    draws = rng.integers(0, n_blocks, size=(n_boot, n_blocks))
    w = np.zeros((n_boot, n_blocks), dtype=np.int64)
    np.add.at(w, (np.repeat(np.arange(n_boot), n_blocks), draws.ravel()), 1)
    return w


def contingency_ci(frame: pd.DataFrame, margin: float, n_boot: int = 1000, seed: int = 0,
                   level: float = 0.95) -> dict:
    """Point value and percentile CI of pod, far, csi, f1 and pss, pooled over ``frame``.

    Alert: pred >= threshold * (1 - margin). Flood: obs > threshold.
    """
    alert = frame["pred"].to_numpy() >= frame["threshold"].to_numpy() * (1.0 - margin)
    flood = frame["obs"].to_numpy() > frame["threshold"].to_numpy()
    cells = pd.DataFrame({"block": frame["block"].to_numpy(),
                          "h": flood & alert, "m": flood & ~alert, "fa": ~flood & alert, "cn": ~flood & ~alert})
    per_block = cells.groupby("block")[["h", "m", "fa", "cn"]].sum().to_numpy(dtype=np.int64)
    w = _resample_weights(len(per_block), n_boot, np.random.default_rng(seed))
    sums = w @ per_block                                    # (n_boot, 4)
    point = categorical_scores(*per_block.sum(axis=0).tolist())
    boot = [categorical_scores(*row.tolist()) for row in sums]
    lo, hi = (1 - level) / 2, 1 - (1 - level) / 2
    out = {}
    for key in ("pod", "far", "csi", "f1", "pss"):
        values = np.array([b[key] for b in boot], dtype=float)
        out[key] = {"value": point[key], "lo": float(np.nanquantile(values, lo)),
                    "hi": float(np.nanquantile(values, hi))}
    return out


def median_nse_ci(frame: pd.DataFrame, n_boot: int = 1000, seed: int = 0, level: float = 0.95,
                  min_days: int = 30) -> dict:
    """Point value and percentile CI of the median-across-gauges NSE, for each lead day.

    Gauges with fewer than ``min_days`` scored days in a resample, or zero variance,
    are left out of that resample's median.
    """
    f = frame.assign(o2=frame["obs"] ** 2, se=(frame["pred"] - frame["obs"]) ** 2, n=1)
    blocks = np.sort(f["block"].unique())
    w = _resample_weights(len(blocks), n_boot, np.random.default_rng(seed))
    block_pos = {b: i for i, b in enumerate(blocks)}
    lo, hi = (1 - level) / 2, 1 - (1 - level) / 2
    out = {}
    for lead, g in f.groupby("lead_day"):
        stats = g.groupby(["gauge_id", "block"])[["n", "obs", "o2", "se"]].sum()
        gauges = stats.index.get_level_values(0).unique()
        # (gauges, blocks, 4) array of sufficient statistics.
        cube = np.zeros((len(gauges), len(blocks), 4))
        gi = gauges.get_indexer(stats.index.get_level_values(0))
        bi = np.array([block_pos[b] for b in stats.index.get_level_values(1)])
        cube[gi, bi] = stats.to_numpy()

        def median_nse(totals: np.ndarray) -> np.ndarray:
            # totals: (..., gauges, 4)
            n, s, s2, se = (totals[..., i] for i in range(4))
            with np.errstate(divide="ignore", invalid="ignore"):
                var = s2 - s ** 2 / n
                nse = 1.0 - se / var
            nse = np.where((n >= min_days) & (var > 0), nse, np.nan)
            return np.nanmedian(nse, axis=-1)

        point = float(median_nse(cube.sum(axis=1)))
        boot = median_nse(np.einsum("bk,gkf->bgf", w, cube))
        out[int(lead)] = {"value": point, "lo": float(np.nanquantile(boot, lo)),
                          "hi": float(np.nanquantile(boot, hi))}
    return out


def paired_csi_difference_ci(frame_a: pd.DataFrame, frame_b: pd.DataFrame, margin: float,
                             n_boot: int = 2000, seed: int = 0, level: float = 0.95) -> dict:
    """CI of CSI(b) - CSI(a), resampling the SAME blocks for both forecasts.

    Both frames must hold the same scored rows (same gauge, lead and target day),
    so the comparison is not blurred by which days happen to be drawn.
    """
    key = ["gauge_id", "lead_day", "target_date"]
    a, b = frame_a.sort_values(key).reset_index(drop=True), frame_b.sort_values(key).reset_index(drop=True)
    if len(a) != len(b) or not a[key].equals(b[key]):
        raise ValueError("paired comparison needs the same scored rows in both frames")

    def per_block(f: pd.DataFrame) -> np.ndarray:
        alert = f["pred"].to_numpy() >= f["threshold"].to_numpy() * (1.0 - margin)
        flood = f["obs"].to_numpy() > f["threshold"].to_numpy()
        cells = pd.DataFrame({"block": f["block"].to_numpy(), "h": flood & alert, "m": flood & ~alert,
                              "fa": ~flood & alert})
        return cells.groupby("block")[["h", "m", "fa"]].sum().to_numpy(dtype=np.int64)

    ca, cb = per_block(a), per_block(b)
    w = _resample_weights(len(ca), n_boot, np.random.default_rng(seed))

    def csi(c: np.ndarray) -> np.ndarray:
        with np.errstate(divide="ignore", invalid="ignore"):
            return c[..., 0] / c.sum(axis=-1)

    diff = csi(w @ cb) - csi(w @ ca)
    point = float(csi(cb.sum(axis=0)) - csi(ca.sum(axis=0)))
    lo, hi = (1 - level) / 2, 1 - (1 - level) / 2
    return {"csi_difference": point, "lo": float(np.nanquantile(diff, lo)),
            "hi": float(np.nanquantile(diff, hi)), "share_of_resamples_b_better": float(np.mean(diff > 0))}
