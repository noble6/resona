"""Continuous graphic-EQ response shared by every band layout.

The engine only accepts band gains, and switching layouts changes both the band
centres and their Q.  Keeping one continuous response and fitting it back onto
the new bands avoids cumulative loss when layouts are switched back and forth.
"""
from __future__ import annotations

import numpy as np

from . import correction, presets

FS = 48000.0
CURVE_FREQS = np.geomspace(20, 20000, presets.EQ_CURVE_POINTS)
_RIDGE = 1e-4


def peaking_db(freqs, f0, gain, q=1.1, fs=FS):
    return correction.response_db([{"type": "PK", "freq": f0, "gain": gain, "q": q}], freqs, fs)


def response(mode: int, gains) -> np.ndarray:
    """Summed EQ response (dB) of one band layout on the shared curve grid."""
    mode = mode if 0 <= int(mode) < len(presets.EQ_MODES) else 0
    spec = presets.EQ_MODES[int(mode)]
    total = np.zeros_like(CURVE_FREQS)
    for f, g in zip(spec["freqs"], gains):
        g = float(g)
        if abs(g) > 1e-9:
            total += peaking_db(CURVE_FREQS, f, g, spec["q"])
    return total


def fit_bands(curve, mode: int) -> list[float]:
    """Band gains whose summed response approximates `curve` on `mode`."""
    mode = mode if 0 <= int(mode) < len(presets.EQ_MODES) else 0
    spec = presets.EQ_MODES[int(mode)]
    freqs, q = spec["freqs"], spec["q"]
    basis = np.stack([peaking_db(CURVE_FREQS, f, 1.0, q) for f in freqs], axis=1)
    normal = basis.T @ basis + _RIDGE * np.eye(len(freqs))
    target = np.asarray(curve, dtype=float)
    if target.shape != CURVE_FREQS.shape:
        raise ValueError("EQ curve does not match the shared grid")
    gains = np.zeros(len(freqs))
    # The filter response is not perfectly linear in gain, so refine the fit.
    for _ in range(3):
        residual = target - response(mode, gains)
        gains = np.clip(gains + np.linalg.solve(normal, basis.T @ residual), -15.0, 15.0)
    return [round(float(g), 2) for g in gains]
