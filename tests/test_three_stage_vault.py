"""Unit tests enforcing the double-locked 3-Stage Temporal Vault (Train / Validation / Holdout)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from crypto_cs.config import TRAIN_END_UTC, VAL_END_UTC
from crypto_cs.data.portal import MarketDataPortal
from crypto_cs.data.schemas import FUNDING_RATE_SCHEMA, KLINE_SCHEMA, MARK_KLINE_SCHEMA, MS_PER_4H
from crypto_cs.vault import (
    VaultLockError,
    authorize_oos_vault,
    authorize_stage_vault,
    write_is_gate_certificate,
)


def _write_multiyear_spot_perp_lake(data_root: Path) -> None:
    """Create a tiny synthetic Parquet lake with bars spanning 2023-12 -> 2025-07-10."""
    curated = data_root / "curated"
    meta = data_root / "metadata"
    curated.mkdir(parents=True, exist_ok=True)
    meta.mkdir(parents=True, exist_ok=True)

    # Sparse bars strictly at key boundary dates (all valid 4h bars)
    timestamps = [
        datetime(2023, 12, 28, 0, 0, tzinfo=UTC),
        datetime(2023, 12, 31, 20, 0, tzinfo=UTC),  # decision_ts == 2024-01-01 00:00 (TRAIN_END_UTC)
        datetime(2024, 1, 1, 0, 0, tzinfo=UTC),     # Validation bar
        datetime(2025, 6, 30, 20, 0, tzinfo=UTC),   # decision_ts == 2025-07-01 00:00 (VAL_END_UTC)
        datetime(2025, 7, 1, 0, 0, tzinfo=UTC),     # Final Holdout bar
    ]
    k_rows: dict[str, list] = {c: [] for c in KLINE_SCHEMA.names}
    m_rows: dict[str, list] = {c: [] for c in MARK_KLINE_SCHEMA.names}
    f_rows: dict[str, list] = {c: [] for c in FUNDING_RATE_SCHEMA.names}

    for dt_open in timestamps:
        ot = int(dt_open.timestamp() * 1000)
        dec = ot + MS_PER_4H
        for sym, px in (("BTCUSDT", 40_000.0), ("ETHUSDT", 2_500.0)):
            k_rows["symbol"].append(sym)
            k_rows["open_ts"].append(ot)
            k_rows["decision_ts"].append(dec)
            k_rows["open"].append(px)
            k_rows["high"].append(px * 1.005)
            k_rows["low"].append(px * 0.995)
            k_rows["close"].append(px)
            k_rows["base_volume"].append(10.0)
            k_rows["quote_volume_usdt"].append(10.0 * px)
            k_rows["trade_count"].append(100)
            k_rows["taker_buy_quote_usdt"].append(5.0 * px)

            m_rows["symbol"].append(sym)
            m_rows["open_ts"].append(ot)
            m_rows["decision_ts"].append(dec)
            m_rows["mark_open"].append(px)
            m_rows["mark_high"].append(px * 1.002)
            m_rows["mark_low"].append(px * 0.998)
            m_rows["mark_close"].append(px)

            f_rows["symbol"].append(sym)
            f_rows["funding_ts"].append(dec)
            f_rows["raw_calc_time_ms"].append(dec)
            f_rows["funding_interval_hours"].append(8)
            f_rows["funding_rate"].append(0.0001)

    k_tbl = pa.table(
        {
            "symbol": pa.array(k_rows["symbol"], type=pa.string()),
            "open_ts": pa.array(k_rows["open_ts"], type=pa.timestamp("ms", tz="UTC")),
            "decision_ts": pa.array(k_rows["decision_ts"], type=pa.timestamp("ms", tz="UTC")),
            "open": pa.array(k_rows["open"], type=pa.float64()),
            "high": pa.array(k_rows["high"], type=pa.float64()),
            "low": pa.array(k_rows["low"], type=pa.float64()),
            "close": pa.array(k_rows["close"], type=pa.float64()),
            "base_volume": pa.array(k_rows["base_volume"], type=pa.float64()),
            "quote_volume_usdt": pa.array(k_rows["quote_volume_usdt"], type=pa.float64()),
            "trade_count": pa.array(k_rows["trade_count"], type=pa.int64()),
            "taker_buy_quote_usdt": pa.array(k_rows["taker_buy_quote_usdt"], type=pa.float64()),
        },
        schema=KLINE_SCHEMA,
    )
    pq.write_table(k_tbl, curated / "klines_4h.parquet")
    pq.write_table(k_tbl, curated / "spot_klines_4h.parquet")
    pq.write_table(
        pa.table(
            {
                "symbol": pa.array(m_rows["symbol"], type=pa.string()),
                "open_ts": pa.array(m_rows["open_ts"], type=pa.timestamp("ms", tz="UTC")),
                "decision_ts": pa.array(m_rows["decision_ts"], type=pa.timestamp("ms", tz="UTC")),
                "mark_open": pa.array(m_rows["mark_open"], type=pa.float64()),
                "mark_high": pa.array(m_rows["mark_high"], type=pa.float64()),
                "mark_low": pa.array(m_rows["mark_low"], type=pa.float64()),
                "mark_close": pa.array(m_rows["mark_close"], type=pa.float64()),
            },
            schema=MARK_KLINE_SCHEMA,
        ),
        curated / "mark_klines_4h.parquet",
    )
    pq.write_table(
        pa.table(
            {
                "symbol": pa.array(f_rows["symbol"], type=pa.string()),
                "funding_ts": pa.array(f_rows["funding_ts"], type=pa.timestamp("ms", tz="UTC")),
                "raw_calc_time_ms": pa.array(f_rows["raw_calc_time_ms"], type=pa.int64()),
                "funding_interval_hours": pa.array(f_rows["funding_interval_hours"], type=pa.int16()),
                "funding_rate": pa.array(f_rows["funding_rate"], type=pa.float64()),
            },
            schema=FUNDING_RATE_SCHEMA,
        ),
        curated / "funding_rates.parquet",
    )


def test_three_stage_vault_blocks_validation_and_holdout_strictly(tmp_path: Path) -> None:
    _write_multiyear_spot_perp_lake(tmp_path)
    portal = MarketDataPortal(tmp_path)

    # 1. Train load (<= 2024-01-01) works without token
    train_panel = portal.load_spot_perp_panel(
        start_ts=datetime(2023, 12, 27, 0, 0, tzinfo=UTC),
        end_ts=TRAIN_END_UTC,
        vault_token=None,
    )
    assert int(train_panel.decision_ts_ms[-1]) <= int(TRAIN_END_UTC.timestamp() * 1000)

    # 2. Reading past TRAIN_END_UTC without token raises VaultLockError
    with pytest.raises(VaultLockError):
        portal.load_spot_perp_panel(
            start_ts=datetime(2023, 12, 27, 0, 0, tzinfo=UTC),
            end_ts=datetime(2024, 1, 2, 0, 0, tzinfo=UTC),
            vault_token=None,
        )

    # 3. Legacy OOS token is NOT accepted for 3-stage validation/holdout
    legacy_cert = tmp_path / "is_gate_certificate.json"
    audit_path = tmp_path / "vault_audit.jsonl"
    write_is_gate_certificate(legacy_cert, "w4_sp_top15_hyst_k2", "hash1", True, {})
    legacy_tok = authorize_oos_vault(
        allow_vault_oos=True,
        certificate_path=legacy_cert,
        strategy_id="w4_sp_top15_hyst_k2",
        audit_log_path=audit_path,
        expected_code_sha256="hash1",
    )
    with pytest.raises(VaultLockError):
        portal.load_spot_perp_panel(
            start_ts=datetime(2023, 12, 27, 0, 0, tzinfo=UTC),
            end_ts=VAL_END_UTC,
            vault_token=legacy_tok,
        )

    # 4. Validation token unlocks 2024-01..2025-07-01, but STILL blocks 2025-07-02 (Holdout!)
    train_cert = tmp_path / "train_gate_certificate.json"
    val_cert = tmp_path / "validation_gate_certificate.json"
    write_is_gate_certificate(train_cert, "w4_sp_top15_hyst_k2", "sha_frozen", True, {})

    val_tok = authorize_stage_vault(
        stage="validation",
        allow_unlock=True,
        strategy_id="w4_sp_top15_hyst_k2",
        train_certificate_path=train_cert,
        audit_log_path=audit_path,
        expected_code_sha256="sha_frozen",
    )
    val_panel = portal.load_spot_perp_panel(
        start_ts=datetime(2023, 12, 27, 0, 0, tzinfo=UTC),
        end_ts=VAL_END_UTC,
        vault_token=val_tok,
    )
    assert int(val_panel.decision_ts_ms[-1]) <= int(VAL_END_UTC.timestamp() * 1000)

    with pytest.raises(VaultLockError):
        portal.load_spot_perp_panel(
            start_ts=datetime(2023, 12, 27, 0, 0, tzinfo=UTC),
            end_ts=datetime(2025, 7, 2, 0, 0, tzinfo=UTC),
            vault_token=val_tok,
        )

    # 5. Holdout requires BOTH Train AND Validation passing certs with matching hash
    with pytest.raises(VaultLockError):
        authorize_stage_vault(
            stage="holdout",
            allow_unlock=True,
            strategy_id="w4_sp_top15_hyst_k2",
            train_certificate_path=train_cert,
            validation_certificate_path=val_cert,  # missing!
            audit_log_path=audit_path,
            expected_code_sha256="sha_frozen",
        )

    write_is_gate_certificate(val_cert, "w4_sp_top15_hyst_k2", "sha_frozen", True, {})
    hold_tok = authorize_stage_vault(
        stage="holdout",
        allow_unlock=True,
        strategy_id="w4_sp_top15_hyst_k2",
        train_certificate_path=train_cert,
        validation_certificate_path=val_cert,
        audit_log_path=audit_path,
        expected_code_sha256="sha_frozen",
    )
    hold_panel = portal.load_spot_perp_panel(
        start_ts=datetime(2023, 12, 27, 0, 0, tzinfo=UTC),
        end_ts=datetime(2025, 7, 2, 0, 0, tzinfo=UTC),
        vault_token=hold_tok,
    )
    assert int(hold_panel.decision_ts_ms[-1]) > int(VAL_END_UTC.timestamp() * 1000)

    events = [json.loads(line)["event"] for line in audit_path.read_text(encoding="utf-8").splitlines()]
    assert events[-2:] == ["VALIDATION_VAULT_UNLOCKED", "HOLDOUT_VAULT_UNLOCKED"]
