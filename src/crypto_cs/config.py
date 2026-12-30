"""Immutable configuration objects for venues, friction profiles, vault bounds, and strategies."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

IS_START_UTC = datetime(2022, 1, 1, 0, 0, 0, tzinfo=UTC)
IS_END_UTC = datetime(2025, 1, 1, 0, 0, 0, tzinfo=UTC)
WARMUP_START_UTC = datetime(2021, 11, 25, 0, 0, 0, tzinfo=UTC)
OOS_START_UTC = datetime(2025, 1, 1, 0, 0, 0, tzinfo=UTC)
OOS_END_UTC = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)


def parse_utc_iso(ts: str) -> datetime:
    """Parse an ISO-8601 UTC timestamp string into a timezone-aware UTC datetime."""
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class FrictionProfile:
    """Per-side fee and slippage assumptions for execution modeling."""

    name: str
    maker_fee_bps: float
    taker_fee_bps: float
    slippage_bps: float
    assumed_execution: Literal["taker", "maker"] = "taker"

    @property
    def active_fee_bps(self) -> float:
        return self.taker_fee_bps if self.assumed_execution == "taker" else self.maker_fee_bps

    @property
    def fee_rate(self) -> float:
        return self.active_fee_bps * 1e-4

    @property
    def slippage_rate(self) -> float:
        return self.slippage_bps * 1e-4

    def zero_friction(self) -> FrictionProfile:
        return FrictionProfile(
            name=f"{self.name}_zero",
            maker_fee_bps=0.0,
            taker_fee_bps=0.0,
            slippage_bps=0.0,
            assumed_execution=self.assumed_execution,
        )


@dataclass(frozen=True, slots=True)
class VenueConfig:
    """Parameterized perpetual futures venue physics (default: Binance USDT-M Regular Tier)."""

    venue_id: str = "binance_usdtm"
    initial_capital_usd: float = 800.0
    target_gross_leverage: float = 1.0
    long_leg_count: int = 10
    short_leg_count: int = 10
    top_universe_size: int = 30
    trailing_volume_days: int = 30
    min_listing_age_days: int = 30
    max_single_coin_side_weight: float = 0.15
    min_order_notional_usd: float = 10.0
    rebalance_deadband_usd: float = 10.0
    reduce_only_exempts_min_notional: bool = True
    enforce_exchange_lot_filters: bool = False
    maint_margin_rate_floor: float = 0.05
    delist_settlement_slippage_mult: float = 2.0
    baseline_friction: FrictionProfile = field(
        default_factory=lambda: FrictionProfile(
            name="baseline_regular",
            maker_fee_bps=2.0,
            taker_fee_bps=5.0,
            slippage_bps=3.0,
            assumed_execution="taker",
        )
    )
    stress_2x_friction: FrictionProfile = field(
        default_factory=lambda: FrictionProfile(
            name="stress_2x",
            maker_fee_bps=4.0,
            taker_fee_bps=10.0,
            slippage_bps=6.0,
            assumed_execution="taker",
        )
    )

    def __post_init__(self) -> None:
        if self.initial_capital_usd <= 0:
            raise ValueError("initial_capital_usd must be positive")
        if self.target_gross_leverage <= 0:
            raise ValueError("target_gross_leverage must be positive")
        if self.long_leg_count <= 0 or self.short_leg_count <= 0:
            raise ValueError("long_leg_count and short_leg_count must be positive")
        if self.long_leg_count + self.short_leg_count > self.top_universe_size:
            raise ValueError("long_leg_count + short_leg_count cannot exceed top_universe_size")
        if not (0.0 < self.max_single_coin_side_weight <= 1.0):
            raise ValueError("max_single_coin_side_weight must be in (0, 1]")
        if self.max_single_coin_side_weight * self.long_leg_count < 1.0 - 1e-12:
            raise ValueError(
                "max_single_coin_side_weight * long_leg_count must be >= 1.0 to allocate 100% of side"
            )
        if self.max_single_coin_side_weight * self.short_leg_count < 1.0 - 1e-12:
            raise ValueError(
                "max_single_coin_side_weight * short_leg_count must be >= 1.0 to allocate 100% of side"
            )
        if self.min_order_notional_usd < 0 or self.rebalance_deadband_usd < 0:
            raise ValueError("min_order_notional_usd and rebalance_deadband_usd must be >= 0")

    def with_overrides(self, **kwargs: Any) -> VenueConfig:
        data = {
            "venue_id": self.venue_id,
            "initial_capital_usd": self.initial_capital_usd,
            "target_gross_leverage": self.target_gross_leverage,
            "long_leg_count": self.long_leg_count,
            "short_leg_count": self.short_leg_count,
            "top_universe_size": self.top_universe_size,
            "trailing_volume_days": self.trailing_volume_days,
            "min_listing_age_days": self.min_listing_age_days,
            "max_single_coin_side_weight": self.max_single_coin_side_weight,
            "min_order_notional_usd": self.min_order_notional_usd,
            "rebalance_deadband_usd": self.rebalance_deadband_usd,
            "reduce_only_exempts_min_notional": self.reduce_only_exempts_min_notional,
            "enforce_exchange_lot_filters": self.enforce_exchange_lot_filters,
            "maint_margin_rate_floor": self.maint_margin_rate_floor,
            "delist_settlement_slippage_mult": self.delist_settlement_slippage_mult,
            "baseline_friction": self.baseline_friction,
            "stress_2x_friction": self.stress_2x_friction,
        }
        data.update(kwargs)
        return VenueConfig(**data)

    @classmethod
    def from_toml(cls, path: Path | str) -> VenueConfig:
        with Path(path).open("rb") as fh:
            raw = tomllib.load(fh)
        baseline = FrictionProfile(**raw.pop("baseline_friction"))
        stress = FrictionProfile(**raw.pop("stress_2x_friction"))
        return cls(**raw, baseline_friction=baseline, stress_2x_friction=stress)


@dataclass(frozen=True, slots=True)
class GateConfig:
    """Hard In-Sample pass/fail gate thresholds."""

    required_positive_is_years: tuple[int, ...] = (2022, 2023, 2024)
    min_stress_2x_sharpe: float = 1.0
    min_stress_2x_pf: float = 1.20
    max_stress_2x_drawdown_pct: float = 0.15
    min_stress_2x_t_stat: float = 2.0
    max_abs_btc_daily_corr: float = 0.25
    require_zero_liquidations: bool = True
    random_placebo_seeds: tuple[int, ...] = (101, 202, 303, 404, 505)
    cumulative_trials: int = 6


@dataclass(frozen=True, slots=True)
class StrategySpec:
    """Immutable pre-registered strategy parameter specification."""

    id: str
    kind: Literal[
        "funding_carry",
        "vol_adj_momentum",
        "multi_horizon_momentum",
        "short_term_reversal",
        "carry_mom_blend",
        "idio_momentum",
        "taker_flow_surge",
        "unclamped_basis_carry",
        "orthogonal_composite",
    ]
    role: str
    vol_lookback_days: int = 14
    rebalance_hours: int = 24
    lookback_days: int | None = None
    lookback_days_list: tuple[int, ...] | None = None
    short_window_days: int | None = None
    long_window_days: int | None = None
    basis_lookback_days: int | None = None
    components: tuple[str, ...] | None = None
    carry_lookback_days: int | None = None
    momentum_lookback_days: int | None = None
    carry_weight: float = 0.5
    momentum_weight: float = 0.5
    hold_buffer_rank: int | None = None
    vol_target_ann: float | None = None
    vol_target_min_scale: float = 0.55
    vol_target_max_scale: float = 1.00

    def __post_init__(self) -> None:
        if self.rebalance_hours <= 0 or self.rebalance_hours % 4 != 0:
            raise ValueError("rebalance_hours must be a positive multiple of 4")
        if self.vol_lookback_days <= 0:
            raise ValueError("vol_lookback_days must be positive")
        if self.hold_buffer_rank is not None and self.hold_buffer_rank <= 0:
            raise ValueError("hold_buffer_rank must be positive when set")
        if self.vol_target_ann is not None and self.vol_target_ann <= 0.0:
            raise ValueError("vol_target_ann must be positive when set")
        if not (0.0 < self.vol_target_min_scale <= self.vol_target_max_scale <= 1.0):
            raise ValueError("vol_target scale bounds must satisfy 0 < min <= max <= 1.0")


@dataclass(frozen=True, slots=True)
class WaveConfig:
    """Full pre-registered wave configuration loaded from TOML."""

    warmup_start_utc: datetime
    is_start_utc: datetime
    is_end_utc: datetime
    oos_start_utc: datetime
    oos_end_utc: datetime
    gates: GateConfig
    strategies: tuple[StrategySpec, ...]

    @classmethod
    def from_toml(cls, path: Path | str) -> WaveConfig:
        with Path(path).open("rb") as fh:
            raw = tomllib.load(fh)
        vault_raw = raw["vault"]
        gates_raw = dict(raw["gates"])
        gates_raw["required_positive_is_years"] = tuple(gates_raw["required_positive_is_years"])
        gates_raw["random_placebo_seeds"] = tuple(gates_raw["random_placebo_seeds"])
        strategies_parsed: list[StrategySpec] = []
        for s in raw["strategies"]:
            s_dict = dict(s)
            if "lookback_days_list" in s_dict and s_dict["lookback_days_list"] is not None:
                s_dict["lookback_days_list"] = tuple(int(x) for x in s_dict["lookback_days_list"])
            if "components" in s_dict and s_dict["components"] is not None:
                s_dict["components"] = tuple(str(x) for x in s_dict["components"])
            strategies_parsed.append(StrategySpec(**s_dict))
        strategies = tuple(strategies_parsed)
        return cls(
            warmup_start_utc=parse_utc_iso(vault_raw["warmup_start_utc"]),
            is_start_utc=parse_utc_iso(vault_raw["is_start_utc"]),
            is_end_utc=parse_utc_iso(vault_raw["is_end_utc"]),
            oos_start_utc=parse_utc_iso(vault_raw["oos_start_utc"]),
            oos_end_utc=parse_utc_iso(vault_raw["oos_end_utc"]),
            gates=GateConfig(**gates_raw),
            strategies=strategies,
        )
