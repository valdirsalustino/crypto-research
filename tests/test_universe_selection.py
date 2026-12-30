"""Tests for strictly causal dynamic Top-30 trailing 30-day USDT quote-volume universe selection."""

from __future__ import annotations

import numpy as np

from crypto_cs.data.universe import compute_trailing_quote_volume, select_dynamic_top_universe
from tests.conftest import make_synthetic_panel


def test_excludes_newly_listed_coin_with_less_than_30d_history() -> None:
    panel = make_synthetic_panel(num_bars=300, num_symbols=35, seed=19)
    # Make symbol 0 ("BTCUSDT") newly listed starting at bar 150 with MASSIVE volume
    panel.open[:150, 0] = np.nan
    panel.close[:150, 0] = np.nan
    panel.trade_count[:150, 0] = 0
    panel.quote_volume_usdt[:150, 0] = 0.0
    panel.quote_volume_usdt[150:, 0] = 1e12  # #1 volume immediately upon listing

    rolling_vol, eligible = compute_trailing_quote_volume(
        panel, trailing_days=30, min_listing_age_days=30
    )

    # At bar 250 (only 101 bars = 16.8 days since bar 150), symbol 0 MUST be excluded
    assert not eligible[250, 0]
    univ_early = select_dynamic_top_universe(rolling_vol, eligible, panel.symbols, 250, top_n=30)
    assert 0 not in univ_early
    assert len(univ_early) == 30

    # At bar 329? Wait, num_bars=300; let's test bar 150 + 180 - 1 = 329? Use shorter age or test exact boundary!
    # Re-check with listing at bar 60 -> eligible starting at bar 60 + 180 - 1 = 239!
    panel2 = make_synthetic_panel(num_bars=300, num_symbols=35, seed=19)
    panel2.open[:60, 0] = np.nan
    panel2.close[:60, 0] = np.nan
    panel2.trade_count[:60, 0] = 0
    panel2.quote_volume_usdt[:60, 0] = 0.0
    panel2.quote_volume_usdt[60:, 0] = 1e12

    rv2, el2 = compute_trailing_quote_volume(panel2, trailing_days=30, min_listing_age_days=30)
    assert not el2[238, 0]  # 179 bars -> still ineligible
    assert el2[239, 0]  # 180 bars = exact 30 days -> eligible!
    univ_at_239 = select_dynamic_top_universe(rv2, el2, panel2.symbols, 239, top_n=30)
    assert univ_at_239[0] == 0  # Rank #1 immediately once 30d history completes


def test_dynamic_universe_ignores_future_volume_surge() -> None:
    panel = make_synthetic_panel(num_bars=260, num_symbols=35, seed=21)
    # Give symbol 34 (lowest volume) a 1000x surge strictly AFTER bar 200
    panel.quote_volume_usdt[:201, 34] = 100.0
    panel.quote_volume_usdt[201:, 34] = 1e13

    rv, el = compute_trailing_quote_volume(panel, trailing_days=30, min_listing_age_days=30)
    univ_200 = select_dynamic_top_universe(rv, el, panel.symbols, 200, top_n=30)
    assert 34 not in univ_200

    # After the surge accumulates by bar 220, symbol 34 enters Top-30 causally
    univ_220 = select_dynamic_top_universe(rv, el, panel.symbols, 220, top_n=30)
    assert 34 in univ_220
