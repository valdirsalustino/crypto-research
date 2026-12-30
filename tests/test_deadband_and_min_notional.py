"""Tests for $10 rebalance deadband, $10 minimum order floor, reduceOnly exits, and lot filters."""

from __future__ import annotations

import numpy as np
import pytest

from crypto_cs.config import VenueConfig
from crypto_cs.data.portal import ExchangeFilter
from crypto_cs.engine.rebalance import compute_rebalance_orders


def test_deadband_skips_under_10_and_executes_over_10(default_venue: VenueConfig) -> None:
    symbols = ("AAAUSDT", "BBBUSDT")
    prices = np.array([10.0, 10.0])
    tradable = np.array([True, True])
    # Current notional: AAA = $40.00, BBB = $40.00
    current_qty = np.array([4.0, 4.0])
    # Target notional: AAA = $49.99 (delta=$9.99 < $10 -> SKIP), BBB = $50.01 (delta=$10.01 >= $10 -> TRADE)
    target_notional = np.array([49.99, 50.01])

    dec = compute_rebalance_orders(
        current_qty=current_qty,
        target_notional=target_notional,
        exec_open_prices=prices,
        tradable_at_exec=tradable,
        symbols=symbols,
        venue=default_venue,
    )
    assert dec.delta_qty[0] == 0.0
    assert dec.new_qty[0] == 4.0
    assert dec.skipped_deadband_count == 1

    assert dec.delta_qty[1] == pytest.approx(1.001)
    assert dec.new_qty[1] == pytest.approx(5.001)
    assert dec.orders_executed == 1
    assert dec.traded_notional_usd == pytest.approx(10.01)


def test_reduce_only_closes_sub_10_shrunken_leg_preventing_zombies(default_venue: VenueConfig) -> None:
    symbols = ("CRASHUSDT", "TINYENTRYUSDT")
    prices = np.array([1.0, 10.0])
    tradable = np.array([True, True])
    # CRASHUSDT fell from $30 to $6.50 and exits Top-10 (target = 0)
    # TINYENTRYUSDT is a new entry with target $8.50 (< $10 min order -> BLOCKED)
    current_qty = np.array([6.5, 0.0])
    target_notional = np.array([0.0, 8.5])

    dec = compute_rebalance_orders(
        current_qty=current_qty,
        target_notional=target_notional,
        exec_open_prices=prices,
        tradable_at_exec=tradable,
        symbols=symbols,
        venue=default_venue,
    )
    assert dec.new_qty[0] == 0.0
    assert dec.delta_qty[0] == pytest.approx(-6.5)
    assert dec.reduce_only_small_exits == 1

    assert dec.new_qty[1] == 0.0
    assert dec.skipped_min_notional_count == 1
    assert dec.orders_executed == 1


def test_exchange_lot_filter_quantization_for_btcusdt(default_venue: VenueConfig) -> None:
    venue_lots = default_venue.with_overrides(enforce_exchange_lot_filters=True)
    symbols = ("BTCUSDT",)
    prices = np.array([95_000.0])  # 0.001 BTC lot step = $95!
    tradable = np.array([True])
    filters = {
        "BTCUSDT": ExchangeFilter(
            symbol="BTCUSDT",
            price_tick_size=0.1,
            qty_step_size=0.001,
            exchange_min_notional_usd=50.0,
            tier1_maint_margin_rate=0.004,
        )
    }

    # Target $60 < 0.001 BTC ($95) -> quantizes to 0.0 -> cleanly skipped
    dec_small = compute_rebalance_orders(
        current_qty=np.array([0.0]),
        target_notional=np.array([60.0]),
        exec_open_prices=prices,
        tradable_at_exec=tradable,
        symbols=symbols,
        venue=venue_lots,
        exchange_filters=filters,
    )
    assert dec_small.new_qty[0] == 0.0
    assert dec_small.skipped_min_notional_count == 1

    # Target $110 -> quantizes to exactly 0.001 BTC ($95 >= $50 min)
    dec_ok = compute_rebalance_orders(
        current_qty=np.array([0.0]),
        target_notional=np.array([110.0]),
        exec_open_prices=prices,
        tradable_at_exec=tradable,
        symbols=symbols,
        venue=venue_lots,
        exchange_filters=filters,
    )
    assert dec_ok.new_qty[0] == pytest.approx(0.001)
    assert dec_ok.orders_executed == 1
