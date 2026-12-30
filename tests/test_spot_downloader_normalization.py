"""Unit tests for Binance Spot 2025+ microsecond timestamps and 1000x bundle normalization."""

from __future__ import annotations

import io
import zipfile

import pytest

from crypto_cs.data.spot_downloader import (
    map_perp_to_spot_symbol,
    normalize_binance_timestamp_ms,
    parse_spot_kline_zip,
)


def test_normalize_binance_timestamp_ms_handles_ms_and_2025_microseconds() -> None:
    ms_2024 = 1_704_067_200_000  # 2024-01-01T00:00:00Z in ms
    us_2025 = 1_735_689_600_000_000  # 2025-01-01T00:00:00Z in microseconds
    assert normalize_binance_timestamp_ms(ms_2024) == ms_2024
    assert normalize_binance_timestamp_ms(us_2025) == 1_735_689_600_000


def test_map_perp_to_spot_symbol_distinguishes_multiplier_vs_native_1000_tickers() -> None:
    live_spot = {"BTCUSDT", "SHIBUSDT", "PEPEUSDT", "BONKUSDT", "1000SATSUSDT"}
    assert map_perp_to_spot_symbol("BTCUSDT", live_spot) == ("BTCUSDT", 1.0)
    assert map_perp_to_spot_symbol("1000SHIBUSDT", live_spot) == ("SHIBUSDT", 1000.0)
    assert map_perp_to_spot_symbol("1000PEPEUSDT", live_spot) == ("PEPEUSDT", 1000.0)
    assert map_perp_to_spot_symbol("1000SATSUSDT", live_spot) == ("1000SATSUSDT", 1.0)
    # Delisted fallback when not in live_spot
    assert map_perp_to_spot_symbol("LUNAUSDT", live_spot) == ("LUNAUSDT", 1.0)
    assert map_perp_to_spot_symbol("1000LUNCUSDT", live_spot) == ("LUNCUSDT", 1000.0)


def test_parse_spot_kline_zip_normalizes_microseconds_and_1000x_bundle_prices() -> None:
    # Row 1: pre-2025 ms timestamp; Row 2: 2025+ microsecond timestamp
    csv_body = (
        "1704067200000,0.000010,0.000012,0.000009,0.000011,50000000.0,1704081599999,550.0,120,25000000.0,275.0,0\n"
        "1735689600000000,0.000020,0.000022,0.000019,0.000021,80000000.0,1735703999999999,1680.0,340,40000000.0,840.0,0\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("SHIBUSDT-4h-2025-01.csv", csv_body)

    rows = parse_spot_kline_zip(buf.getvalue(), base_multiplier=1000.0)
    assert len(rows) == 2

    # Check row 1 (ms preserved, prices * 1000, base_vol / 1000, quote_vol unchanged)
    ts1, o1, h1, l1, c1, bv1, qv1, tc1, tbq1 = rows[0]
    assert ts1 == 1_704_067_200_000
    assert o1 == pytest.approx(0.010)
    assert h1 == pytest.approx(0.012)
    assert l1 == pytest.approx(0.009)
    assert c1 == pytest.approx(0.011)
    assert bv1 == pytest.approx(50_000.0)
    assert qv1 == pytest.approx(550.0)
    assert tc1 == 120
    assert tbq1 == pytest.approx(275.0)

    # Check row 2 (us converted to ms)
    ts2, o2, _, _, c2, bv2, qv2, _, _ = rows[1]
    assert ts2 == 1_735_689_600_000
    assert o2 == pytest.approx(0.020)
    assert c2 == pytest.approx(0.021)
    assert bv2 == pytest.approx(80_000.0)
    assert qv2 == pytest.approx(1680.0)
