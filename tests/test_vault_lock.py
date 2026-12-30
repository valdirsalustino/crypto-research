"""Unit tests enforcing the hard 2025-2026 OOS Temporal Vault Lock."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from crypto_cs.config import IS_END_UTC
from crypto_cs.data.portal import MarketDataPortal
from crypto_cs.vault import (
    VaultLockError,
    VaultToken,
    authorize_oos_vault,
    write_is_gate_certificate,
)
from tests.conftest import write_synthetic_parquet_lake


def test_portal_blocks_oos_without_token(tmp_path: Path) -> None:
    write_synthetic_parquet_lake(tmp_path)
    portal = MarketDataPortal(tmp_path)

    # IS load up to IS_END_UTC succeeds and returns zero rows after 2025-01-01 00:00 UTC
    is_panel = portal.load_panel(
        start_ts=datetime(2024, 12, 20, 0, 0, tzinfo=UTC),
        end_ts=IS_END_UTC,
        vault_token=None,
    )
    assert int(is_panel.decision_ts_ms[-1]) <= int(IS_END_UTC.timestamp() * 1000)

    # Any query past IS_END_UTC without token raises VaultLockError
    with pytest.raises(VaultLockError):
        portal.load_panel(
            start_ts=datetime(2024, 12, 20, 0, 0, tzinfo=UTC),
            end_ts=datetime(2025, 1, 2, 0, 0, tzinfo=UTC),
            vault_token=None,
        )


def test_forged_vault_token_rejected(tmp_path: Path) -> None:
    write_synthetic_parquet_lake(tmp_path)
    portal = MarketDataPortal(tmp_path)
    forged = VaultToken(
        strategy_id="cs_funding_carry_3d_24h",
        code_sha256="deadbeef",
        certificate_path=tmp_path / "fake.json",
        issued_at_utc=datetime.now(UTC),
        _sentinel=object(),
    )
    with pytest.raises(VaultLockError):
        portal.load_panel(
            start_ts=datetime(2024, 12, 20, 0, 0, tzinfo=UTC),
            end_ts=datetime(2025, 1, 5, 0, 0, tzinfo=UTC),
            vault_token=forged,
        )


def test_authorize_oos_requires_flag_cert_and_matching_hash(tmp_path: Path) -> None:
    write_synthetic_parquet_lake(tmp_path)
    cert_path = tmp_path / "is_gate_certificate.json"
    audit_path = tmp_path / "vault_access_audit.jsonl"

    # 1. Missing --allow-vault-oos flag
    with pytest.raises(VaultLockError):
        authorize_oos_vault(
            allow_vault_oos=False,
            certificate_path=cert_path,
            strategy_id="cs_funding_carry_3d_24h",
            audit_log_path=audit_path,
            expected_code_sha256="abc123",
        )

    # 2. Failed IS certificate rejected
    write_is_gate_certificate(cert_path, "cs_funding_carry_3d_24h", "abc123", False, {"ok": False})
    with pytest.raises(VaultLockError):
        authorize_oos_vault(
            allow_vault_oos=True,
            certificate_path=cert_path,
            strategy_id="cs_funding_carry_3d_24h",
            audit_log_path=audit_path,
            expected_code_sha256="abc123",
        )

    # 3. Code hash mismatch rejected
    write_is_gate_certificate(cert_path, "cs_funding_carry_3d_24h", "abc123", True, {"ok": True})
    with pytest.raises(VaultLockError):
        authorize_oos_vault(
            allow_vault_oos=True,
            certificate_path=cert_path,
            strategy_id="cs_funding_carry_3d_24h",
            audit_log_path=audit_path,
            expected_code_sha256="different_hash",
        )

    # 4. Valid flag + passed cert + matching hash unlocks portal and writes audit log
    token = authorize_oos_vault(
        allow_vault_oos=True,
        certificate_path=cert_path,
        strategy_id="cs_funding_carry_3d_24h",
        audit_log_path=audit_path,
        expected_code_sha256="abc123",
    )
    portal = MarketDataPortal(tmp_path)
    oos_panel = portal.load_panel(
        start_ts=datetime(2024, 12, 20, 0, 0, tzinfo=UTC),
        end_ts=datetime(2025, 1, 5, 0, 0, tzinfo=UTC),
        vault_token=token,
    )
    assert int(oos_panel.decision_ts_ms[-1]) > int(IS_END_UTC.timestamp() * 1000)

    log_lines = audit_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(log_lines) == 1
    assert json.loads(log_lines[0])["event"] == "OOS_VAULT_UNLOCKED"


def test_human_override_requires_allow_flag_and_emits_audit_entry(tmp_path: Path) -> None:
    audit_path = tmp_path / "vault_access_audit.jsonl"
    cert_path = tmp_path / "missing_cert.json"

    with pytest.raises(VaultLockError):
        authorize_oos_vault(
            allow_vault_oos=False,
            certificate_path=cert_path,
            strategy_id="w3_idio_mom_14d_168h",
            audit_log_path=audit_path,
            human_override_reason="Explicit user request",
        )

    token = authorize_oos_vault(
        allow_vault_oos=True,
        certificate_path=cert_path,
        strategy_id="w3_idio_mom_14d_168h",
        audit_log_path=audit_path,
        expected_code_sha256="deadbeef",
        human_override_reason="Explicit user one-shot OOS check",
    )
    assert token.is_valid()
    entry = json.loads(audit_path.read_text(encoding="utf-8").strip())
    assert entry["event"] == "OOS_VAULT_UNLOCKED_WITH_HUMAN_OVERRIDE"
    assert entry["is_gates_passed"] is False
