"""Hard Temporal Vault firewall protecting 2025-2026 OOS data from unauthorized access."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from crypto_cs.config import IS_END_UTC

_VAULT_SENTINEL = object()


class VaultLockError(PermissionError):
    """Raised whenever code attempts to read or simulate OOS data without valid authorization."""


@dataclass(frozen=True, slots=True)
class VaultToken:
    """Non-forgeable authorization token required by MarketDataPortal for OOS queries."""

    strategy_id: str
    code_sha256: str
    certificate_path: Path
    issued_at_utc: datetime
    _sentinel: object

    def is_valid(self) -> bool:
        return self._sentinel is _VAULT_SENTINEL


def compute_codebase_hash(repo_root: Path) -> str:
    """Compute a deterministic SHA-256 digest of strategy code and frozen configs."""
    hasher = hashlib.sha256()
    paths: list[Path] = []
    strategies_dir = repo_root / "src" / "crypto_cs" / "strategies"
    configs_dir = repo_root / "configs"
    for directory in (strategies_dir, configs_dir):
        if directory.exists():
            for p in sorted(directory.rglob("*")):
                if p.is_file() and p.suffix in {".py", ".toml"}:
                    paths.append(p)
    for p in paths:
        rel = p.relative_to(repo_root).as_posix().encode("utf-8")
        hasher.update(rel)
        hasher.update(b"\x00")
        hasher.update(p.read_bytes())
        hasher.update(b"\x00")
    return hasher.hexdigest()


def enforce_vault_boundary(end_ts: datetime, vault_token: VaultToken | None) -> None:
    """Block any read beyond IS_END_UTC unless accompanied by a valid VaultToken."""
    end_utc = end_ts.astimezone(UTC) if end_ts.tzinfo else end_ts.replace(tzinfo=UTC)
    if end_utc <= IS_END_UTC:
        return
    if vault_token is None or not isinstance(vault_token, VaultToken) or not vault_token.is_valid():
        raise VaultLockError(
            f"OOS Temporal Vault is LOCKED beyond {IS_END_UTC.isoformat()}. "
            f"Requested end_ts={end_utc.isoformat()}. "
            "Pass --allow-vault-oos via the unlock-oos CLI only after passing all IS gates."
        )


def write_is_gate_certificate(
    certificate_path: Path,
    strategy_id: str,
    code_sha256: str,
    all_gates_passed: bool,
    gate_details: dict[str, Any],
) -> Path:
    """Persist an IS gate evaluation certificate (OOS unlock requires all_gates_passed=True)."""
    certificate_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "strategy_id": strategy_id,
        "code_sha256": code_sha256,
        "all_gates_passed": bool(all_gates_passed),
        "gate_details": gate_details,
    }
    certificate_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return certificate_path


def authorize_oos_vault(
    *,
    allow_vault_oos: bool,
    certificate_path: Path,
    strategy_id: str,
    audit_log_path: Path,
    expected_code_sha256: str | None = None,
    human_override_reason: str | None = None,
) -> VaultToken:
    """Validate CLI flag, verified IS gate certificate (or explicit human override), and emit audit log."""
    if not allow_vault_oos:
        raise VaultLockError("Explicit --allow-vault-oos flag is required to unlock the OOS vault.")

    now_utc = datetime.now(UTC)

    if human_override_reason is not None:
        reason = human_override_reason.strip()
        if not reason:
            raise VaultLockError("human_override_reason must be a non-empty audit justification.")
        cert_hash = expected_code_sha256 or "UNSPECIFIED"
        token = VaultToken(
            strategy_id=strategy_id,
            code_sha256=cert_hash,
            certificate_path=certificate_path,
            issued_at_utc=now_utc,
            _sentinel=_VAULT_SENTINEL,
        )
        audit_log_path.parent.mkdir(parents=True, exist_ok=True)
        audit_entry = {
            "event": "OOS_VAULT_UNLOCKED_WITH_HUMAN_OVERRIDE",
            "timestamp_utc": now_utc.isoformat(),
            "strategy_id": strategy_id,
            "code_sha256": cert_hash,
            "is_gates_passed": False,
            "override_reason": reason,
        }
        with audit_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(audit_entry, sort_keys=True) + "\n")
        return token

    if not certificate_path.exists():
        raise VaultLockError(
            f"Missing IS gate certificate at {certificate_path}. "
            "Run IS evaluation and pass all hard IS gates before unlocking OOS."
        )

    try:
        cert = json.loads(certificate_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise VaultLockError(f"Corrupt IS gate certificate at {certificate_path}: {exc}") from exc

    if not cert.get("all_gates_passed", False):
        raise VaultLockError(
            f"IS gate certificate for '{cert.get('strategy_id')}' did NOT pass all IS gates."
        )

    if cert.get("strategy_id") != strategy_id:
        raise VaultLockError(
            f"Certificate strategy_id='{cert.get('strategy_id')}' does not match requested '{strategy_id}'."
        )

    cert_hash = str(cert.get("code_sha256", ""))
    if expected_code_sha256 is not None and cert_hash != expected_code_sha256:
        raise VaultLockError(
            f"Codebase hash mismatch: certificate has {cert_hash[:12]}..., "
            f"current codebase has {expected_code_sha256[:12]}.... Re-verify IS on frozen code."
        )

    token = VaultToken(
        strategy_id=strategy_id,
        code_sha256=cert_hash,
        certificate_path=certificate_path,
        issued_at_utc=now_utc,
        _sentinel=_VAULT_SENTINEL,
    )

    audit_log_path.parent.mkdir(parents=True, exist_ok=True)
    audit_entry = {
        "event": "OOS_VAULT_UNLOCKED",
        "timestamp_utc": now_utc.isoformat(),
        "strategy_id": strategy_id,
        "code_sha256": cert_hash,
        "certificate_path": str(certificate_path),
    }
    with audit_log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(audit_entry, sort_keys=True) + "\n")

    return token
