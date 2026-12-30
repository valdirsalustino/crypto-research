"""Tests for inverse-volatility water-filling weight cap and exact dollar neutrality."""

from __future__ import annotations

import numpy as np
import pytest

from crypto_cs.config import VenueConfig
from crypto_cs.engine.weights import (
    allocate_market_neutral_targets,
    compute_inverse_vol_side_weights,
)


def test_water_filling_caps_low_vol_outliers_at_15pct() -> None:
    # 1 ultra-low-vol coin + 9 higher-vol coins
    vols = np.array([0.002, 0.02, 0.03, 0.035, 0.04, 0.045, 0.05, 0.055, 0.06, 0.07])
    w = compute_inverse_vol_side_weights(vols, max_weight=0.15)
    assert w.shape == (10,)
    assert float(w.sum()) == pytest.approx(1.0, abs=1e-12)
    assert np.all(w <= 0.15 + 1e-12)
    assert np.all(w > 0.0)
    # Lowest-vol coin must be pinned right at the 15% cap
    assert w[0] == pytest.approx(0.15, abs=1e-12)
    # Monotonically non-increasing with volatility
    assert np.all(np.diff(w) <= 1e-12)


def test_market_neutral_allocation_exact_dollar_symmetry(default_venue: VenueConfig) -> None:
    vols = np.linspace(0.01, 0.08, 30)
    longs = list(range(0, 10))
    shorts = list(range(20, 30))
    targets = allocate_market_neutral_targets(
        long_indices=longs,
        short_indices=shorts,
        vols_row=vols,
        equity_usd=800.0,
        venue=default_venue,
        num_symbols=30,
    )
    long_sum = float(targets[targets > 0].sum())
    short_sum = float(np.abs(targets[targets < 0]).sum())
    assert long_sum == pytest.approx(400.0, abs=1e-10)
    assert short_sum == pytest.approx(400.0, abs=1e-10)
    assert float(targets.sum()) == pytest.approx(0.0, abs=1e-10)
    # Max single leg = 15% of $400 = $60.00
    assert float(np.max(np.abs(targets))) <= 60.0 + 1e-9
    # Middle 10 coins are strictly flat
    assert np.all(targets[10:20] == 0.0)
