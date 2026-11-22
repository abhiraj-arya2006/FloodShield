"""Device selection: auto order, explicit GPUs, and logged fallback."""

import torch

from floodshield.utils import device as dev


def _patch(monkeypatch, cuda: bool, mps: bool) -> None:
    monkeypatch.setattr(dev, "_cuda_ok", lambda: cuda)
    monkeypatch.setattr(dev, "_mps_ok", lambda: mps)


def test_auto_prefers_cuda(monkeypatch):
    _patch(monkeypatch, cuda=True, mps=True)
    assert dev.get_device("auto").type == "cuda"


def test_auto_uses_mps_without_cuda(monkeypatch):
    _patch(monkeypatch, cuda=False, mps=True)
    assert dev.get_device("auto").type == "mps"


def test_auto_falls_back_with_warning(monkeypatch, capsys):
    _patch(monkeypatch, cuda=False, mps=False)
    assert dev.get_device("auto", "cpu") == torch.device("cpu")
    assert "WARNING" in capsys.readouterr().out


def test_requested_gpu_missing_falls_back(monkeypatch, capsys):
    _patch(monkeypatch, cuda=False, mps=False)
    assert dev.get_device("cuda", "cpu") == torch.device("cpu")
    assert dev.get_device("mps", "cpu") == torch.device("cpu")
    assert capsys.readouterr().out.count("WARNING") == 2


def test_requested_gpu_available(monkeypatch):
    _patch(monkeypatch, cuda=True, mps=True)
    assert dev.get_device("cuda").type == "cuda"
    assert dev.get_device("mps").type == "mps"


def test_explicit_cpu():
    assert dev.get_device("cpu") == torch.device("cpu")
