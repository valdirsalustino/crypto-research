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

# Canonical 3-Stage Temporal Vault boundaries (Wave 4+ Spot-Perp and subsequent families)
TRAIN_WARMUP_UTC = datetime(2020, 11, 15, 0, 0, 0, tzinfo=UTC)
TRAIN_START_UTC = datetime(2021, 1, 1, 0, 0, 0, tzinfo=UTC)
TRAIN_END_UTC = datetime(2024, 1, 1, 0, 0, 0, tzinfo=UTC)
VAL_START_UTC = datetime(2024, 1, 1, 0, 0, 0, tzinfo=UTC)
VAL_END_UTC = datetime(2025, 7, 1, 0, 0, 0, tzinfo=UTC)
HOLDOUT_START_UTC = datetime(2025, 7, 1, 0, 0, 0, tzinfo=UTC)
HOLDOUT_END_UTC = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)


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
    assumed_execution: Literal["taker", "maker", "blended"] = "taker"
    blended_maker_weight: float = 0.0
    adverse_selection_bps: float = 0.0

    @property
    def active_fee_bps(self) -> float:
        if self.assumed_execution == "taker":
            return self.taker_fee_bps
        if self.assumed_execution == "maker":
            return self.maker_fee_bps
        w = self.blended_maker_weight
        return w * self.maker_fee_bps + (1.0 - w) * self.taker_fee_bps

    @property
    def active_slippage_bps(self) -> float:
        if self.assumed_execution == "taker":
            return self.slippage_bps
        if self.assumed_execution == "maker":
            return self.adverse_selection_bps
        w = self.blended_maker_weight
        return w * self.adverse_selection_bps + (1.0 - w) * self.slippage_bps

    @property
    def fee_rate(self) -> float:
        return self.active_fee_bps * 1e-4

    @property
    def slippage_rate(self) -> float:
        return self.active_slippage_bps * 1e-4

    def zero_friction(self) -> FrictionProfile:
        return FrictionProfile(
            name=f"{self.name}_zero",
            maker_fee_bps=0.0,
            taker_fee_bps=0.0,
            slippage_bps=0.0,
            assumed_execution=self.assumed_execution,
            blended_maker_weight=self.blended_maker_weight,
            adverse_selection_bps=0.0,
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


@dataclass(frozen=True, slots=True)
class SpotPerpFrictionPair:
    """Paired Spot and Perp per-side friction profiles for cash-and-carry simulation."""

    name: str
    spot: FrictionProfile
    perp: FrictionProfile


@dataclass(frozen=True, slots=True)
class SpotPerpVenueConfig:
    """Segregated two-wallet ($800 Spot + USDT-M Futures) Binance Spot-Perp venue physics."""

    venue_id: str = "binance_spot_perp"
    initial_capital_usd: float = 800.0
    perp_target_leverage: float = 2.5
    margin_rebal_floor_ratio: float = 0.22
    trailing_volume_days: int = 30
    min_listing_age_days: int = 30
    min_order_notional_usd: float = 10.0
    rebalance_deadband_usd: float = 10.0
    reduce_only_exempts_min_notional: bool = True
    enforce_exchange_lot_filters: bool = True
    maint_margin_rate_floor: float = 0.05
    delist_settlement_slippage_mult: float = 2.0
    idle_cash_apr: float = 0.0
    baseline_friction: SpotPerpFrictionPair = field(
        default_factory=lambda: SpotPerpFrictionPair(
            name="baseline_taker_taker",
            spot=FrictionProfile(
                name="spot_regular_taker",
                maker_fee_bps=10.0,
                taker_fee_bps=10.0,
                slippage_bps=3.0,
                assumed_execution="taker",
            ),
            perp=FrictionProfile(
                name="perp_regular_taker",
                maker_fee_bps=2.0,
                taker_fee_bps=5.0,
                slippage_bps=3.0,
                assumed_execution="taker",
            ),
        )
    )
    stress_2x_friction: SpotPerpFrictionPair = field(
        default_factory=lambda: SpotPerpFrictionPair(
            name="stress_2x_taker_taker",
            spot=FrictionProfile(
                name="spot_stress_2x",
                maker_fee_bps=20.0,
                taker_fee_bps=20.0,
                slippage_bps=6.0,
                assumed_execution="taker",
            ),
            perp=FrictionProfile(
                name="perp_stress_2x",
                maker_fee_bps=4.0,
                taker_fee_bps=10.0,
                slippage_bps=6.0,
                assumed_execution="taker",
            ),
        )
    )
    blended_friction: SpotPerpFrictionPair = field(
        default_factory=lambda: SpotPerpFrictionPair(
            name="blended_bnb_maker_spot",
            spot=FrictionProfile(
                name="spot_bnb_blended",
                maker_fee_bps=7.5,
                taker_fee_bps=7.5,
                slippage_bps=3.0,
                assumed_execution="blended",
                blended_maker_weight=0.5,
                adverse_selection_bps=2.0,
            ),
            perp=FrictionProfile(
                name="perp_regular_taker",
                maker_fee_bps=2.0,
                taker_fee_bps=5.0,
                slippage_bps=3.0,
                assumed_execution="taker",
            ),
        )
    )

    def __post_init__(self) -> None:
        if self.initial_capital_usd <= 0.0:
            raise ValueError("initial_capital_usd must be positive")
        if self.perp_target_leverage <= 0.0:
            raise ValueError("perp_target_leverage must be positive")
        target_margin_ratio = 1.0 / self.perp_target_leverage
        if not (self.maint_margin_rate_floor < self.margin_rebal_floor_ratio < target_margin_ratio):
            raise ValueError(
                f"margin_rebal_floor_ratio ({self.margin_rebal_floor_ratio}) must lie strictly between "
                f"maint_margin_rate_floor ({self.maint_margin_rate_floor}) and "
                f"target_margin_ratio ({target_margin_ratio:.4f})"
            )

    @property
    def max_pair_notional_fraction(self) -> float:
        """Maximum deployable hedged Spot/Perp notional per $1 total equity: L / (L + 1)."""
        return self.perp_target_leverage / (self.perp_target_leverage + 1.0)

    @property
    def target_futures_margin_ratio(self) -> float:
        return 1.0 / self.perp_target_leverage

    @classmethod
    def from_toml(cls, path: Path | str) -> SpotPerpVenueConfig:
        with Path(path).open("rb") as fh:
            raw = tomllib.load(fh)

        def _parse_pair(name: str, d: dict[str, Any]) -> SpotPerpFrictionPair:
            return SpotPerpFrictionPair(
                name=d.get("name", name),
                spot=FrictionProfile(**d["spot"]),
                perp=FrictionProfile(**d["perp"]),
            )

        base = _parse_pair("baseline_friction", raw.pop("baseline_friction"))
        stress = _parse_pair("stress_2x_friction", raw.pop("stress_2x_friction"))
        blended = _parse_pair("blended_friction", raw.pop("blended_friction"))
        return cls(
            **raw,
            baseline_friction=base,
            stress_2x_friction=stress,
            blended_friction=blended,
        )


@dataclass(frozen=True, slots=True)
class SpotPerpGateConfig:
    """Hard Train/Validation pass/fail gates for same-asset Spot-vs-Perp cash-and-carry."""

    required_years: tuple[int, ...] = (2021, 2022, 2023)
    min_positive_years_count: int = 2
    min_active_year_pnl_usd: float = 15.0
    min_baseline_yearly_floor_usd: float = 0.0
    min_stress_2x_yearly_floor_usd: float = -8.0  # -1.0% max bear-year friction bleed on $800
    min_stress_2x_sharpe: float = 1.0
    min_stress_2x_pf: float = 1.20
    max_stress_2x_drawdown_pct: float = 0.06  # Tightened <= 6.0% for same-asset hedged carry
    min_stress_2x_t_stat: float = 2.0
    max_abs_btc_daily_corr: float = 0.20
    max_abs_unit_delta_pct: float = 0.005
    min_futures_margin_buffer_ratio: float = 2.0
    require_zero_liquidations: bool = True
    random_placebo_seeds: tuple[int, ...] = (101, 202, 303, 404, 505)
    family_trials: int = 4
    global_trials: int = 18


@dataclass(frozen=True, slots=True)
class SpotPerpStrategySpec:
    """Immutable pre-registered Spot-Perp carry strategy parameter specification."""

    id: str
    kind: Literal["regime_spot_perp_carry"]
    role: str
    max_pairs: int = 2
    top_universe_size: int = 15
    symbol_whitelist: tuple[str, ...] | None = None
    rebalance_hours: int = 24
    entry_lookback_days: int = 7
    exit_lookback_days: int = 3
    entry_carry_apr: float = 0.20
    exit_carry_apr: float = 0.0
    rotation_hurdle_apr: float = 0.25
    require_basis_confirm: bool = True
    min_entry_basis_bps: float = 0.0
    require_24h_positive_funding: bool = True

    def __post_init__(self) -> None:
        if self.max_pairs <= 0:
            raise ValueError("max_pairs must be positive")
        if self.rebalance_hours <= 0 or self.rebalance_hours % 4 != 0:
            raise ValueError("rebalance_hours must be a positive multiple of 4")
        if self.entry_lookback_days <= 0 or self.exit_lookback_days <= 0:
            raise ValueError("entry_lookback_days and exit_lookback_days must be positive")


@dataclass(frozen=True, slots=True)
class SpotPerpWaveConfig:
    """Pre-registered 3-Stage Spot-Perp wave configuration loaded from TOML."""

    warmup_start_utc: datetime
    train_start_utc: datetime
    train_end_utc: datetime
    val_start_utc: datetime
    val_end_utc: datetime
    holdout_start_utc: datetime
    holdout_end_utc: datetime
    gates: SpotPerpGateConfig
    strategies: tuple[SpotPerpStrategySpec, ...]

    @classmethod
    def from_toml(cls, path: Path | str) -> SpotPerpWaveConfig:
        with Path(path).open("rb") as fh:
            raw = tomllib.load(fh)
        v = raw["vault"]
        g_raw = dict(raw["gates"])
        g_raw["required_years"] = tuple(int(y) for y in g_raw["required_years"])
        g_raw["random_placebo_seeds"] = tuple(int(s) for s in g_raw["random_placebo_seeds"])
        strats: list[SpotPerpStrategySpec] = []
        for s in raw["strategies"]:
            sd = dict(s)
            if "symbol_whitelist" in sd and sd["symbol_whitelist"] is not None:
                sd["symbol_whitelist"] = tuple(str(x) for x in sd["symbol_whitelist"])
            strats.append(SpotPerpStrategySpec(**sd))
        return cls(
            warmup_start_utc=parse_utc_iso(v["warmup_start_utc"]),
            train_start_utc=parse_utc_iso(v["train_start_utc"]),
            train_end_utc=parse_utc_iso(v["train_end_utc"]),
            val_start_utc=parse_utc_iso(v["val_start_utc"]),
            val_end_utc=parse_utc_iso(v["val_end_utc"]),
            holdout_start_utc=parse_utc_iso(v["holdout_start_utc"]),
            holdout_end_utc=parse_utc_iso(v["holdout_end_utc"]),
            gates=SpotPerpGateConfig(**g_raw),
            strategies=tuple(strats),
        )


@dataclass(frozen=True, slots=True)
class CrossVenueFrictionPair:
    """Paired primary (Binance) and secondary (Bybit) perp friction + on-chain transfer fee."""

    name: str
    binance: FrictionProfile
    bybit: FrictionProfile
    transfer_fee_usd: float = 1.0


@dataclass(frozen=True, slots=True)
class CrossVenueVenueConfig:
    """Split-collateral ($400 Binance + $400 Bybit) cross-exchange perp arbitrage physics."""

    venue_id: str = "binance_bybit_perps"
    initial_capital_usd: float = 800.0
    per_venue_target_leverage: float = 1.5
    margin_rebal_floor_ratio: float = 0.30
    transfer_imbalance_threshold: float = 0.25
    min_transfer_amount_usd: float = 25.0
    transfer_cooldown_bars: int = 1  # 1 bar = 4h in-transit escrow cooldown
    min_30d_venue_vol_usd: float = 150_000_000.0  # >= $5M/day on BOTH Binance AND Bybit
    max_entry_abs_basis_bps: float = 150.0  # 1.5% cross-venue de-peg entry block
    emergency_exit_abs_basis_bps: float = 300.0  # 3.0% cross-venue de-peg emergency exit
    trailing_volume_days: int = 30
    min_listing_age_days: int = 30
    vol_lookback_days: int = 14
    vol_cap_sigma: float = 6.0
    vol_cap_tail_risk_frac: float = 0.25  # 6-sigma 4h move <= 25% of weaker venue equity
    min_order_notional_usd: float = 10.0
    rebalance_deadband_usd: float = 10.0
    reduce_only_exempts_min_notional: bool = True
    enforce_exchange_lot_filters: bool = True
    maint_margin_rate_floor: float = 0.05
    delist_settlement_slippage_mult: float = 2.0
    idle_cash_apr: float = 0.0
    baseline_friction: CrossVenueFrictionPair = field(
        default_factory=lambda: CrossVenueFrictionPair(
            name="baseline_taker_taker",
            binance=FrictionProfile(
                name="binance_regular_taker",
                maker_fee_bps=2.0,
                taker_fee_bps=5.0,
                slippage_bps=3.0,
                assumed_execution="taker",
            ),
            bybit=FrictionProfile(
                name="bybit_regular_taker",
                maker_fee_bps=2.0,
                taker_fee_bps=5.5,
                slippage_bps=3.0,
                assumed_execution="taker",
            ),
            transfer_fee_usd=1.0,
        )
    )
    stress_2x_friction: CrossVenueFrictionPair = field(
        default_factory=lambda: CrossVenueFrictionPair(
            name="stress_2x_taker_taker",
            binance=FrictionProfile(
                name="binance_stress_2x",
                maker_fee_bps=4.0,
                taker_fee_bps=10.0,
                slippage_bps=6.0,
                assumed_execution="taker",
            ),
            bybit=FrictionProfile(
                name="bybit_stress_2x",
                maker_fee_bps=4.0,
                taker_fee_bps=11.0,
                slippage_bps=6.0,
                assumed_execution="taker",
            ),
            transfer_fee_usd=2.0,
        )
    )
    blended_friction: CrossVenueFrictionPair = field(
        default_factory=lambda: CrossVenueFrictionPair(
            name="blended_50pct_maker",
            binance=FrictionProfile(
                name="binance_blended",
                maker_fee_bps=2.0,
                taker_fee_bps=5.0,
                slippage_bps=3.0,
                assumed_execution="blended",
                blended_maker_weight=0.5,
                adverse_selection_bps=2.0,
            ),
            bybit=FrictionProfile(
                name="bybit_blended",
                maker_fee_bps=2.0,
                taker_fee_bps=5.5,
                slippage_bps=3.0,
                assumed_execution="blended",
                blended_maker_weight=0.5,
                adverse_selection_bps=2.0,
            ),
            transfer_fee_usd=1.0,
        )
    )

    def __post_init__(self) -> None:
        if self.initial_capital_usd <= 0.0:
            raise ValueError("initial_capital_usd must be positive")
        if self.per_venue_target_leverage <= 0.0:
            raise ValueError("per_venue_target_leverage must be positive")
        target_ratio = 1.0 / self.per_venue_target_leverage
        if not (self.maint_margin_rate_floor < self.margin_rebal_floor_ratio < target_ratio):
            raise ValueError(
                f"margin_rebal_floor_ratio ({self.margin_rebal_floor_ratio}) must lie strictly between "
                f"maint_margin_rate_floor ({self.maint_margin_rate_floor}) and target_ratio ({target_ratio:.4f})"
            )
        if self.transfer_cooldown_bars < 1:
            raise ValueError("transfer_cooldown_bars must be >= 1")
        if self.emergency_exit_abs_basis_bps < self.max_entry_abs_basis_bps:
            raise ValueError("emergency_exit_abs_basis_bps must be >= max_entry_abs_basis_bps")

    @property
    def target_venue_margin_ratio(self) -> float:
        return 1.0 / self.per_venue_target_leverage

    @classmethod
    def from_toml(cls, path: Path | str) -> CrossVenueVenueConfig:
        with Path(path).open("rb") as fh:
            raw = tomllib.load(fh)

        def _parse_pair(name: str, d: dict[str, Any]) -> CrossVenueFrictionPair:
            return CrossVenueFrictionPair(
                name=d.get("name", name),
                binance=FrictionProfile(**d["binance"]),
                bybit=FrictionProfile(**d["bybit"]),
                transfer_fee_usd=float(d.get("transfer_fee_usd", 1.0)),
            )

        base = _parse_pair("baseline_friction", raw.pop("baseline_friction"))
        stress = _parse_pair("stress_2x_friction", raw.pop("stress_2x_friction"))
        blended = _parse_pair("blended_friction", raw.pop("blended_friction"))
        return cls(
            **raw,
            baseline_friction=base,
            stress_2x_friction=stress,
            blended_friction=blended,
        )


@dataclass(frozen=True, slots=True)
class CrossVenueGateConfig:
    """Hard Train/Validation pass/fail gates for split-collateral cross-exchange funding arbitrage."""

    required_years: tuple[int, ...] = (2021, 2022, 2023)
    min_positive_years_count: int = 2
    min_active_year_pnl_usd: float = 15.0
    min_baseline_yearly_floor_usd: float = 0.0
    min_stress_2x_yearly_floor_usd: float = -8.0
    min_stress_2x_sharpe: float = 1.0
    min_stress_2x_pf: float = 1.20
    max_stress_2x_drawdown_pct: float = 0.06
    min_stress_2x_t_stat: float = 2.0
    max_abs_btc_daily_corr: float = 0.20
    max_abs_unit_delta_pct: float = 0.005
    min_venue_margin_buffer_ratio: float = 2.0
    require_zero_liquidations: bool = True
    random_placebo_seeds: tuple[int, ...] = (101, 202, 303, 404, 505)
    family_trials: int = 4
    global_trials: int = 22


@dataclass(frozen=True, slots=True)
class CrossVenueStrategySpec:
    """Immutable pre-registered Wave-5 cross-venue carry strategy specification."""

    id: str
    kind: Literal["regime_cross_venue_carry"]
    role: str
    max_pairs: int = 2
    top_universe_size: int = 30
    symbol_whitelist: tuple[str, ...] | None = None
    rebalance_hours: int = 24
    entry_lookback_days: int = 7
    exit_lookback_days: int = 3
    entry_spread_apr: float = 0.20
    exit_spread_apr: float = 0.02
    rotation_hurdle_apr: float = 0.20
    require_24h_same_sign: bool = True
    require_basis_confirm: bool = True
    min_entry_basis_bps: float = -5.0
    use_vol_cap: bool = True

    def __post_init__(self) -> None:
        if self.max_pairs <= 0:
            raise ValueError("max_pairs must be positive")
        if self.rebalance_hours <= 0 or self.rebalance_hours % 8 != 0:
            raise ValueError(
                f"rebalance_hours={self.rebalance_hours} must be a positive multiple of 8 "
                "to prevent 12h funding-cycle aliasing against 8h settlements."
            )
        if self.entry_lookback_days <= 0 or self.exit_lookback_days <= 0:
            raise ValueError("entry_lookback_days and exit_lookback_days must be positive")


@dataclass(frozen=True, slots=True)
class CrossVenueWaveConfig:
    """Pre-registered 3-Stage Cross-Venue wave configuration loaded from TOML."""

    warmup_start_utc: datetime
    train_start_utc: datetime
    train_end_utc: datetime
    val_start_utc: datetime
    val_end_utc: datetime
    holdout_start_utc: datetime
    holdout_end_utc: datetime
    gates: CrossVenueGateConfig
    strategies: tuple[CrossVenueStrategySpec, ...]

    @classmethod
    def from_toml(cls, path: Path | str) -> CrossVenueWaveConfig:
        with Path(path).open("rb") as fh:
            raw = tomllib.load(fh)
        v = raw["vault"]
        g_raw = dict(raw["gates"])
        g_raw["required_years"] = tuple(int(y) for y in g_raw["required_years"])
        g_raw["random_placebo_seeds"] = tuple(int(s) for s in g_raw["random_placebo_seeds"])
        strats: list[CrossVenueStrategySpec] = []
        for s in raw["strategies"]:
            sd = dict(s)
            if "symbol_whitelist" in sd and sd["symbol_whitelist"] is not None:
                sd["symbol_whitelist"] = tuple(str(x) for x in sd["symbol_whitelist"])
            strats.append(CrossVenueStrategySpec(**sd))
        return cls(
            warmup_start_utc=parse_utc_iso(v["warmup_start_utc"]),
            train_start_utc=parse_utc_iso(v["train_start_utc"]),
            train_end_utc=parse_utc_iso(v["train_end_utc"]),
            val_start_utc=parse_utc_iso(v["val_start_utc"]),
            val_end_utc=parse_utc_iso(v["val_end_utc"]),
            holdout_start_utc=parse_utc_iso(v["holdout_start_utc"]),
            holdout_end_utc=parse_utc_iso(v["holdout_end_utc"]),
            gates=CrossVenueGateConfig(**g_raw),
            strategies=tuple(strats),
        )
