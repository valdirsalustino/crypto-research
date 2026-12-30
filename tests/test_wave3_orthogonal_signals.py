"""Unit tests for Wave-3 BTC-residual momentum, taker flow surge, and unclamped signed basis."""

from __future__ import annotations

import numpy as np
import pyarrow as pa
import pytest

from crypto_cs.config import VenueConfig
from crypto_cs.data.schemas import MS_PER_4H, PREMIUM_KLINE_SCHEMA, validate_premium_kline_table
from crypto_cs.engine.simulator import build_strategy_context
from crypto_cs.strategies.idio_momentum import IdioMomentumStrategy
from crypto_cs.strategies.taker_flow import TakerFlowSurgeStrategy
from crypto_cs.strategies.unclamped_basis import UnclampedBasisCarryStrategy
from crypto_cs.strategies.vol_adj_momentum import VolAdjMomentumStrategy
from tests.conftest import make_synthetic_panel


def test_idio_momentum_strips_high_beta_rally_and_scores_btc_zero() -> None:
    """High-beta zero-alpha coin beats raw momentum in a BTC rally, but IdioMom ranks true alpha #1."""
    panel = make_synthetic_panel(num_bars=260, num_symbols=4, seed=13)
    rng = np.random.default_rng(13)

    # Construct BTC rally over 260 bars (+0.3%/bar drift, 1.5% vol)
    r_btc = 0.003 + rng.normal(0.0, 0.015, size=259)
    # Symbol 1 (high beta=2.2, zero alpha, tiny noise): huge raw return purely from BTC beta!
    r_high_beta = 2.2 * r_btc + rng.normal(0.0, 0.002, size=259)
    # Symbol 2 (low beta=0.4, TRUE positive alpha +0.25%/bar, tiny residual noise): lower raw return than high_beta
    r_true_alpha = 0.0025 + 0.4 * r_btc + rng.normal(0.0, 0.002, size=259)
    # Symbol 3 (negative alpha -0.2%/bar)
    r_neg_alpha = -0.002 + 1.0 * r_btc + rng.normal(0.0, 0.002, size=259)

    for s_idx, rets in enumerate((r_btc, r_high_beta, r_true_alpha, r_neg_alpha)):
        prices = 100.0 * np.exp(np.concatenate(([0.0], np.cumsum(rets))))
        panel.close[:, s_idx] = prices
        panel.open[:, s_idx] = prices

    venue = VenueConfig(long_leg_count=1, short_leg_count=1, top_universe_size=4, max_single_coin_side_weight=1.0)
    ctx = build_strategy_context(panel, venue)
    sig_bar = 220

    raw_mom = VolAdjMomentumStrategy("raw_14d", lookback_days=14, rebalance_hours=168).score_universe(
        ctx, sig_bar, [0, 1, 2, 3]
    )
    idio_mom = IdioMomentumStrategy("idio_14d", lookback_days=14, rebalance_hours=168).score_universe(
        ctx, sig_bar, [0, 1, 2, 3]
    )

    # BTCUSDT must have exact 0.0 residual score
    assert idio_mom[0] == pytest.approx(0.0, abs=1e-12)
    # True alpha coin (idx 2) must decisively outrank pure high-beta coin (idx 1) under IdioMom
    assert idio_mom[2] > idio_mom[1] + 5.0
    assert idio_mom[3] < 0.0
    # Sanity: raw momentum favored high-beta or didn't zero-center BTC
    assert raw_mom[0] > 0.0


def test_taker_flow_self_demeaning_eliminates_static_market_maker_skew() -> None:
    """Permanent 54% taker-buy skew (7d == 30d) scores ~0.0, while a 49%->57% 7d surge ranks #1."""
    panel = make_synthetic_panel(num_bars=260, num_symbols=4, seed=27)
    rng = np.random.default_rng(27)
    panel.quote_volume_usdt[:, :] = 1_000_000.0

    sig_bar = 220
    # Symbol 0: permanent 54% taker-buy skew across all 30d (zero abnormal surge!)
    panel.taker_buy_quote_usdt[:, 0] = 1_000_000.0 * (0.54 + rng.normal(0.0, 0.01, size=260))
    # Symbol 1: baseline 49% for days 1..23, surges to 57% over trailing 7d (42 bars)
    ratios_1 = np.full(260, 0.49) + rng.normal(0.0, 0.01, size=260)
    ratios_1[sig_bar - 41 : sig_bar + 1] = 0.57 + rng.normal(0.0, 0.01, size=42)
    panel.taker_buy_quote_usdt[:, 1] = 1_000_000.0 * ratios_1
    # Symbol 2: drops from 51% to 43% over trailing 7d (selling surge)
    ratios_2 = np.full(260, 0.51) + rng.normal(0.0, 0.01, size=260)
    ratios_2[sig_bar - 41 : sig_bar + 1] = 0.43 + rng.normal(0.0, 0.01, size=42)
    panel.taker_buy_quote_usdt[:, 2] = 1_000_000.0 * ratios_2

    venue = VenueConfig(long_leg_count=1, short_leg_count=1, top_universe_size=4, max_single_coin_side_weight=1.0)
    ctx = build_strategy_context(panel, venue)
    scores = TakerFlowSurgeStrategy("tfi_test", short_window_days=7, long_window_days=30).score_universe(
        ctx, sig_bar, [0, 1, 2]
    )

    assert abs(scores[0]) < 0.25  # Static skew cancelled by 30d self-demeaning
    assert scores[1] > 1.2  # Strong abnormal buying surge ranks #1 LONG
    assert scores[2] < -1.2  # Strong abnormal selling surge ranks LAST SHORT
    assert scores[1] > scores[0] > scores[2]


def test_signed_premium_schema_and_unclamped_basis_ranking() -> None:
    """Negative and positive basis values validate cleanly and resolve ties inside [-4bp, +6bp]."""
    tbl = pa.table(
        {
            "symbol": pa.array(["BTCUSDT", "ETHUSDT"], type=pa.string()),
            "open_ts": pa.array([1_704_067_200_000, 1_704_067_200_000], type=pa.timestamp("ms", tz="UTC")),
            "decision_ts": pa.array(
                [1_704_067_200_000 + MS_PER_4H, 1_704_067_200_000 + MS_PER_4H],
                type=pa.timestamp("ms", tz="UTC"),
            ),
            "premium_open": pa.array([-0.0003, 0.0004], type=pa.float64()),
            "premium_high": pa.array([0.0001, 0.0006], type=pa.float64()),
            "premium_low": pa.array([-0.0005, 0.0002], type=pa.float64()),
            "premium_close": pa.array([-0.0004, 0.0005], type=pa.float64()),
        },
        schema=PREMIUM_KLINE_SCHEMA,
    )
    validate_premium_kline_table(tbl, MS_PER_4H)

    panel = make_synthetic_panel(num_bars=260, num_symbols=4, seed=33)
    # Both coins sit inside Binance's [-4bp, +6bp] funding clamp deadzone (where fundingRate == +0.0001)
    panel.premium_close[:, 0] = -0.00035  # perp discount -> should rank LONG
    panel.premium_close[:, 1] = +0.00045  # perp premium -> should rank SHORT
    venue = VenueConfig(long_leg_count=1, short_leg_count=1, top_universe_size=4, max_single_coin_side_weight=1.0)
    ctx = build_strategy_context(panel, venue)
    scores = UnclampedBasisCarryStrategy("basis_test", lookback_days=7).score_universe(ctx, 220, [0, 1])
    assert scores[0] == pytest.approx(+0.00035)
    assert scores[1] == pytest.approx(-0.00045)
    assert scores[0] > scores[1]
