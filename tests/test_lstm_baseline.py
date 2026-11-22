"""The LSTM encoder option: same shapes and the same no-peeking rules as the Mamba encoder."""

import pytest
import torch

from floodshield.models.stg_mamba import config_from_yaml
from test_model import H, IDS, S, affected, make_batch, make_model


def test_lstm_output_shape_both_decoders():
    for decoder in ("last_step", "per_lead"):
        out = make_model(encoder="lstm", decoder=decoder)(*make_batch(b=3))
        assert out.shape == (3, H, len(IDS))


def test_lstm_per_lead_rain_reaches_only_this_gauge_from_that_lead_on():
    m = make_model(encoder="lstm", decoder="per_lead", graph_enabled=False)
    x_past, x_future, static = make_batch()
    base = m(x_past, x_future, static)
    x2 = x_future.clone()
    x2[:, 1, IDS.index("B")] += 5.0
    changed = (m(x_past, x2, static) - base).abs().amax(dim=0) > 0
    expected = torch.zeros(H, len(IDS), dtype=torch.bool)
    expected[1:, IDS.index("B")] = True
    assert torch.equal(changed, expected)


def test_lstm_with_graph_keeps_adjacency():
    m = make_model(encoder="lstm", decoder="per_lead", graph_layers=1)
    assert affected(m, "A") == {"A", "B"}
    assert affected(m, "E") == {"E"}


def test_unknown_encoder_rejected():
    with pytest.raises(ValueError):
        make_model(encoder="transformer")


def test_config_without_encoder_defaults_to_mamba():
    yaml_cfg = {"model": {"d_model": 8, "d_state": 4, "expand": 2, "d_conv": 3, "num_layers": 1, "dropout": 0.0,
                          "head_hidden": 16, "dt_min": 0.001, "dt_max": 0.1},
                "graph": {"enabled": False, "layers": 1, "direction": "downstream", "distance_scale_km": 100.0},
                "input": {"future_features": ["prcp"]}, "output": {"horizon_days": H}}
    assert config_from_yaml(yaml_cfg, ["prcp"], S, len(IDS)).encoder == "mamba"


def test_static_off_ignores_static_features():
    m = make_model(use_static=False)
    x_past, x_future, static = make_batch()
    assert torch.equal(m(x_past, x_future, static), m(x_past, x_future, static + 3.0))
    on = make_model()
    assert not torch.equal(on(x_past, x_future, static), on(x_past, x_future, static + 3.0))
