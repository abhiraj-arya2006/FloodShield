"""Compute-device selection.

``preferred`` is one of:

- ``"auto"``: the first available of CUDA (NVIDIA GPU), MPS (Apple GPU), then
  ``fallback``.
- ``"cuda"`` or ``"mps"``: that GPU if available, else ``fallback``.
- anything else (e.g. ``"cpu"``): used as given.

Falling back from a requested GPU always logs a WARNING; never silently.
Use float32 only (no float64; avoid float16/bfloat16), as on MPS.
``PYTORCH_ENABLE_MPS_FALLBACK=1`` (see .env.example) lets individual ops that
MPS does not support run on CPU instead of crashing.
"""

import logging

import torch

log = logging.getLogger(__name__)


def _cuda_ok() -> bool:
    return torch.cuda.is_available()


def _mps_ok() -> bool:
    return torch.backends.mps.is_built() and torch.backends.mps.is_available()


def get_device(preferred: str = "auto", fallback: str = "cpu") -> torch.device:
    if preferred == "auto":
        if _cuda_ok():
            return torch.device("cuda")
        if _mps_ok():
            return torch.device("mps")
        available = False
    elif preferred == "cuda":
        available = _cuda_ok()
    elif preferred == "mps":
        available = _mps_ok()
    else:
        return torch.device(preferred)
    if available:
        return torch.device(preferred)
    message = f"WARNING: no GPU available for '{preferred}'; running on {fallback}. Training will be slow."
    log.warning(message)
    print(message, flush=True)
    return torch.device(fallback)
