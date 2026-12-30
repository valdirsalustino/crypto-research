"""Vault-enforced Parquet loader and aligned 4h master-clock panel builder."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from crypto_cs.data.schemas import MS_PER_4H
from crypto_cs.vault import VaultToken, enforce_three_stage_vault, enforce_vault_boundary


def _dt_to_ms(dt: datetime) -> int:
    utc_dt = dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    return int(round(utc_dt.timestamp() * 1000))


@dataclass(frozen=True, slots=True)
class ExchangeFilter:
    symbol: str
    price_tick_size: float
    qty_step_size: float
    exchange_min_notional_usd: float
    tier1_maint_margin_rate: float


@dataclass(frozen=True, slots=True)
class SpotExchangeFilter:
    symbol: str  # Canonical Perp symbol key
    spot_symbol: str  # Raw Binance Spot ticker
    base_multiplier: float
    price_tick_size: float
    qty_step_size: float
    exchange_min_notional_usd: float
    spot_status: str


@dataclass(frozen=True, slots=True)
class BybitExchangeFilter:
    symbol: str  # Canonical Binance Perp symbol key
    bybit_symbol: str  # Raw Bybit ticker (e.g. SHIB1000USDT, 10000SATSUSDT)
    base_multiplier: float
    price_tick_size: float
    qty_step_size: float
    exchange_min_notional_usd: float
    tier1_maint_margin_rate: float
    funding_interval_min: int
    bybit_status: str


@dataclass(slots=True)
class AlignedPanel:
    """Dense (T, S) aligned 4h master-clock market panel.

    All arrays are indexed strictly by `(bar_idx, symbol_idx)`:
    - Bar `k` covers `[open_ts_ms[k], decision_ts_ms[k])` with `decision_ts_ms[k] = open_ts_ms[k] + 4h`.
    - Signals computed at `decision_ts_ms[k]` may ONLY read indices `<= k`.
    - Funding arrays at index `k` aggregate all settlements `tau in (open_ts_ms[k], decision_ts_ms[k]]`,
      valued at `mark_close[k]` (1ms before boundary) to guarantee exact bitwise truncation invariance
      and prevent newly opened bar `k+1` positions from retroactively collecting bar `k`'s settlement.
    """

    open_ts_ms: np.ndarray  # int64[T]
    decision_ts_ms: np.ndarray  # int64[T]
    symbols: tuple[str, ...]  # length S
    open: np.ndarray  # float64[T, S]
    high: np.ndarray  # float64[T, S]
    low: np.ndarray  # float64[T, S]
    close: np.ndarray  # float64[T, S]
    base_volume: np.ndarray  # float64[T, S]
    quote_volume_usdt: np.ndarray  # float64[T, S]
    taker_buy_quote_usdt: np.ndarray  # float64[T, S]
    trade_count: np.ndarray  # int64[T, S]
    mark_open: np.ndarray  # float64[T, S]
    mark_high: np.ndarray  # float64[T, S]
    mark_low: np.ndarray  # float64[T, S]
    mark_close: np.ndarray  # float64[T, S]
    premium_close: np.ndarray  # float64[T, S]: signed unclamped 4h perp-spot basis (NaN if missing)
    funding_rate_sum: np.ndarray  # float64[T, S]: sum of funding_rate in (open_ts[k], decision_ts[k]]
    funding_mark_rate_sum: np.ndarray  # float64[T, S]: sum of (mark_price * funding_rate) in bar k
    funding_event_count: np.ndarray  # int16[T, S]: number of settlements in bar k
    exchange_filters: dict[str, ExchangeFilter]

    @property
    def num_bars(self) -> int:
        return int(self.open_ts_ms.shape[0])

    @property
    def num_symbols(self) -> int:
        return len(self.symbols)

    def symbol_index(self, symbol: str) -> int:
        return self.symbols.index(symbol)

    def is_tradable_bar(self) -> np.ndarray:
        """Boolean mask [T, S] where a symbol has valid finite positive OHLC and active trades."""
        return (
            np.isfinite(self.open)
            & np.isfinite(self.close)
            & (self.open > 0.0)
            & (self.close > 0.0)
            & (self.trade_count > 0)
        )

    def slice_prefix(self, max_bar_inclusive: int) -> AlignedPanel:
        """Return a strictly truncated prefix panel `[0 .. max_bar_inclusive]` for invariance tests."""
        end = max_bar_inclusive + 1
        return AlignedPanel(
            open_ts_ms=self.open_ts_ms[:end].copy(),
            decision_ts_ms=self.decision_ts_ms[:end].copy(),
            symbols=self.symbols,
            open=self.open[:end].copy(),
            high=self.high[:end].copy(),
            low=self.low[:end].copy(),
            close=self.close[:end].copy(),
            base_volume=self.base_volume[:end].copy(),
            quote_volume_usdt=self.quote_volume_usdt[:end].copy(),
            taker_buy_quote_usdt=self.taker_buy_quote_usdt[:end].copy(),
            trade_count=self.trade_count[:end].copy(),
            mark_open=self.mark_open[:end].copy(),
            mark_high=self.mark_high[:end].copy(),
            mark_low=self.mark_low[:end].copy(),
            mark_close=self.mark_close[:end].copy(),
            premium_close=self.premium_close[:end].copy(),
            funding_rate_sum=self.funding_rate_sum[:end].copy(),
            funding_mark_rate_sum=self.funding_mark_rate_sum[:end].copy(),
            funding_event_count=self.funding_event_count[:end].copy(),
            exchange_filters=dict(self.exchange_filters),
        )


@dataclass(slots=True)
class SpotPerpAlignedPanel:
    """Dense (T, S) 4h master-clock panel pairing USDT-M Perp data with matched Binance Spot OHLCV."""

    perp: AlignedPanel
    spot_open: np.ndarray  # float64[T, S] (normalized to Perp contract units)
    spot_high: np.ndarray  # float64[T, S]
    spot_low: np.ndarray  # float64[T, S]
    spot_close: np.ndarray  # float64[T, S]
    spot_quote_volume_usdt: np.ndarray  # float64[T, S]
    spot_trade_count: np.ndarray  # int64[T, S]
    spot_filters: dict[str, SpotExchangeFilter]

    @property
    def open_ts_ms(self) -> np.ndarray:
        return self.perp.open_ts_ms

    @property
    def decision_ts_ms(self) -> np.ndarray:
        return self.perp.decision_ts_ms

    @property
    def symbols(self) -> tuple[str, ...]:
        return self.perp.symbols

    @property
    def num_bars(self) -> int:
        return self.perp.num_bars

    @property
    def num_symbols(self) -> int:
        return self.perp.num_symbols

    def is_spot_tradable_bar(self) -> np.ndarray:
        return (
            np.isfinite(self.spot_open)
            & np.isfinite(self.spot_close)
            & (self.spot_open > 0.0)
            & (self.spot_close > 0.0)
            & (self.spot_trade_count > 0)
        )

    def is_pair_tradable_bar(self) -> np.ndarray:
        """Boolean mask [T, S] requiring active positive OHLC trades on BOTH Spot and Perp."""
        return self.perp.is_tradable_bar() & self.is_spot_tradable_bar()

    def slice_prefix(self, max_bar_inclusive: int) -> SpotPerpAlignedPanel:
        """Return strictly truncated prefix `[0 .. max_bar_inclusive]` for zero-lookahead invariance."""
        end = max_bar_inclusive + 1
        return SpotPerpAlignedPanel(
            perp=self.perp.slice_prefix(max_bar_inclusive),
            spot_open=self.spot_open[:end].copy(),
            spot_high=self.spot_high[:end].copy(),
            spot_low=self.spot_low[:end].copy(),
            spot_close=self.spot_close[:end].copy(),
            spot_quote_volume_usdt=self.spot_quote_volume_usdt[:end].copy(),
            spot_trade_count=self.spot_trade_count[:end].copy(),
            spot_filters=dict(self.spot_filters),
        )


@dataclass(slots=True)
class CrossVenueAlignedPanel:
    """Dense (T, S) 4h master-clock panel aligning Binance USDT-M and Bybit Linear Perpetuals."""

    binance: AlignedPanel
    bybit: AlignedPanel
    bybit_filters: dict[str, BybitExchangeFilter]

    @property
    def open_ts_ms(self) -> np.ndarray:
        return self.binance.open_ts_ms

    @property
    def decision_ts_ms(self) -> np.ndarray:
        return self.binance.decision_ts_ms

    @property
    def symbols(self) -> tuple[str, ...]:
        return self.binance.symbols

    @property
    def num_bars(self) -> int:
        return self.binance.num_bars

    @property
    def num_symbols(self) -> int:
        return self.binance.num_symbols

    def is_pair_tradable_bar(self) -> np.ndarray:
        """Boolean mask [T, S] requiring active positive OHLC trades on BOTH Binance and Bybit."""
        return self.binance.is_tradable_bar() & self.bybit.is_tradable_bar()

    def slice_prefix(self, max_bar_inclusive: int) -> CrossVenueAlignedPanel:
        """Return strictly truncated prefix `[0 .. max_bar_inclusive]` for zero-lookahead invariance."""
        return CrossVenueAlignedPanel(
            binance=self.binance.slice_prefix(max_bar_inclusive),
            bybit=self.bybit.slice_prefix(max_bar_inclusive),
            bybit_filters=dict(self.bybit_filters),
        )


class MarketDataPortal:
    """Vault-enforced gateway to curated Parquet files."""

    def __init__(self, data_root: Path | str) -> None:
        self.data_root = Path(data_root)
        self.curated_dir = self.data_root / "curated"
        self.metadata_dir = self.data_root / "metadata"

    def _read_filtered(
        self,
        path: Path,
        ts_col: str,
        start_ms: int,
        end_ms: int,
        *,
        inclusive_start: bool = True,
    ) -> pa.Table:
        if not path.exists():
            raise FileNotFoundError(f"Curated Parquet file missing: {path}")
        table = pq.read_table(path)
        ts_arr = table[ts_col].cast(pa.int64())
        lo_mask = pc.greater_equal(ts_arr, start_ms) if inclusive_start else pc.greater(ts_arr, start_ms)
        hi_mask = pc.less_equal(ts_arr, end_ms)
        return table.filter(pc.and_(lo_mask, hi_mask))

    def load_exchange_filters(self) -> dict[str, ExchangeFilter]:
        path = self.metadata_dir / "exchange_filters.parquet"
        if not path.exists():
            return {}
        tbl = pq.read_table(path)
        out: dict[str, ExchangeFilter] = {}
        syms = tbl["symbol"].to_pylist()
        ticks = tbl["price_tick_size"].to_pylist()
        steps = tbl["qty_step_size"].to_pylist()
        mins = tbl["exchange_min_notional_usd"].to_pylist()
        mmrs = tbl["tier1_maint_margin_rate"].to_pylist()
        for sym, tick, step, mn, mmr in zip(syms, ticks, steps, mins, mmrs, strict=True):
            out[sym] = ExchangeFilter(
                symbol=sym,
                price_tick_size=float(tick),
                qty_step_size=float(step),
                exchange_min_notional_usd=float(mn),
                tier1_maint_margin_rate=float(mmr),
            )
        return out

    def load_spot_exchange_filters(self) -> dict[str, SpotExchangeFilter]:
        path = self.metadata_dir / "spot_exchange_filters.parquet"
        if not path.exists():
            return {}
        tbl = pq.read_table(path)
        out: dict[str, SpotExchangeFilter] = {}
        for row in tbl.to_pylist():
            sym = str(row["symbol"])
            out[sym] = SpotExchangeFilter(
                symbol=sym,
                spot_symbol=str(row["spot_symbol"]),
                base_multiplier=float(row["base_multiplier"]),
                price_tick_size=float(row["price_tick_size"]),
                qty_step_size=float(row["qty_step_size"]),
                exchange_min_notional_usd=float(row["exchange_min_notional_usd"]),
                spot_status=str(row["spot_status"]),
            )
        return out

    def load_bybit_exchange_filters(self) -> dict[str, BybitExchangeFilter]:
        path = self.metadata_dir / "bybit_exchange_filters.parquet"
        if not path.exists():
            return {}
        tbl = pq.read_table(path)
        out: dict[str, BybitExchangeFilter] = {}
        for row in tbl.to_pylist():
            sym = str(row["symbol"])
            out[sym] = BybitExchangeFilter(
                symbol=sym,
                bybit_symbol=str(row["bybit_symbol"]),
                base_multiplier=float(row["base_multiplier"]),
                price_tick_size=float(row["price_tick_size"]),
                qty_step_size=float(row["qty_step_size"]),
                exchange_min_notional_usd=float(row["exchange_min_notional_usd"]),
                tier1_maint_margin_rate=float(row["tier1_maint_margin_rate"]),
                funding_interval_min=int(row["funding_interval_min"]),
                bybit_status=str(row["bybit_status"]),
            )
        return out

    def load_panel(
        self,
        *,
        start_ts: datetime,
        end_ts: datetime,
        symbols: list[str] | None = None,
        vault_token: VaultToken | None = None,
    ) -> AlignedPanel:
        """Load Vault-checked 4h klines, mark klines, and aligned funding rates into an AlignedPanel.

        Raises VaultLockError if `end_ts > IS_END_UTC` without a valid `vault_token`.
        """
        enforce_vault_boundary(end_ts, vault_token)
        return self._load_panel_after_vault_check(start_ts=start_ts, end_ts=end_ts, symbols=symbols)

    def _load_panel_after_vault_check(
        self,
        *,
        start_ts: datetime,
        end_ts: datetime,
        symbols: list[str] | None = None,
    ) -> AlignedPanel:

        start_ms = _dt_to_ms(start_ts)
        end_ms = _dt_to_ms(end_ts)
        if end_ms <= start_ms:
            raise ValueError("end_ts must be strictly greater than start_ts")

        klines = self._read_filtered(
            self.curated_dir / "klines_4h.parquet",
            "decision_ts",
            start_ms + MS_PER_4H,
            end_ms,
            inclusive_start=True,
        )
        if symbols is not None:
            sym_set = pa.array(symbols, type=pa.string())
            klines = klines.filter(pc.is_in(klines["symbol"], value_set=sym_set))

        if klines.num_rows == 0:
            raise ValueError(f"No 4h klines found between {start_ts.isoformat()} and {end_ts.isoformat()}")

        mark_path = self.curated_dir / "mark_klines_4h.parquet"
        marks = (
            self._read_filtered(mark_path, "decision_ts", start_ms + MS_PER_4H, end_ms, inclusive_start=True)
            if mark_path.exists()
            else None
        )
        prem_path = self.curated_dir / "premium_klines_4h.parquet"
        premiums = (
            self._read_filtered(prem_path, "decision_ts", start_ms + MS_PER_4H, end_ms, inclusive_start=True)
            if prem_path.exists()
            else None
        )
        funding_path = self.curated_dir / "funding_rates.parquet"
        funding = (
            self._read_filtered(funding_path, "funding_ts", start_ms, end_ms, inclusive_start=False)
            if funding_path.exists()
            else None
        )

        # Build canonical contiguous 4h grid across observed open_ts range
        k_open_ms = klines["open_ts"].cast(pa.int64()).to_numpy()
        grid_start = int(k_open_ms.min())
        grid_end = int(k_open_ms.max())
        open_ts_ms = np.arange(grid_start, grid_end + MS_PER_4H, MS_PER_4H, dtype=np.int64)
        decision_ts_ms = open_ts_ms + MS_PER_4H
        t_len = open_ts_ms.shape[0]

        unique_syms = tuple(sorted(set(klines["symbol"].to_pylist())))
        s_len = len(unique_syms)
        sym_to_idx = {s: i for i, s in enumerate(unique_syms)}

        open_arr = np.full((t_len, s_len), np.nan, dtype=np.float64)
        high_arr = np.full((t_len, s_len), np.nan, dtype=np.float64)
        low_arr = np.full((t_len, s_len), np.nan, dtype=np.float64)
        close_arr = np.full((t_len, s_len), np.nan, dtype=np.float64)
        base_vol_arr = np.zeros((t_len, s_len), dtype=np.float64)
        quote_vol_arr = np.zeros((t_len, s_len), dtype=np.float64)
        taker_buy_arr = np.zeros((t_len, s_len), dtype=np.float64)
        trade_cnt_arr = np.zeros((t_len, s_len), dtype=np.int64)

        row_t = (k_open_ms - grid_start) // MS_PER_4H
        row_s = np.fromiter((sym_to_idx[s] for s in klines["symbol"].to_pylist()), dtype=np.int64, count=klines.num_rows)
        valid_k = (row_t >= 0) & (row_t < t_len)
        rt, rs = row_t[valid_k], row_s[valid_k]

        open_arr[rt, rs] = klines["open"].to_numpy()[valid_k]
        high_arr[rt, rs] = klines["high"].to_numpy()[valid_k]
        low_arr[rt, rs] = klines["low"].to_numpy()[valid_k]
        close_arr[rt, rs] = klines["close"].to_numpy()[valid_k]
        base_vol_arr[rt, rs] = klines["base_volume"].to_numpy()[valid_k]
        quote_vol_arr[rt, rs] = klines["quote_volume_usdt"].to_numpy()[valid_k]
        if "taker_buy_quote_usdt" in klines.column_names:
            taker_buy_arr[rt, rs] = klines["taker_buy_quote_usdt"].to_numpy()[valid_k]
        trade_cnt_arr[rt, rs] = klines["trade_count"].to_numpy()[valid_k]

        # Populate mark prices (fallback to trade prices only when mark kline is unavailable)
        mark_open = open_arr.copy()
        mark_high = high_arr.copy()
        mark_low = low_arr.copy()
        mark_close = close_arr.copy()
        if marks is not None and marks.num_rows > 0:
            m_syms = marks["symbol"].to_pylist()
            m_open_ms = marks["open_ts"].cast(pa.int64()).to_numpy()
            m_mo = marks["mark_open"].to_numpy()
            m_mh = marks["mark_high"].to_numpy()
            m_ml = marks["mark_low"].to_numpy()
            m_mc = marks["mark_close"].to_numpy()
            for idx_row, sym in enumerate(m_syms):
                s_idx = sym_to_idx.get(sym)
                if s_idx is None:
                    continue
                t_idx = int((m_open_ms[idx_row] - grid_start) // MS_PER_4H)
                if 0 <= t_idx < t_len:
                    mark_open[t_idx, s_idx] = m_mo[idx_row]
                    mark_high[t_idx, s_idx] = m_mh[idx_row]
                    mark_low[t_idx, s_idx] = m_ml[idx_row]
                    mark_close[t_idx, s_idx] = m_mc[idx_row]

        # Populate signed unclamped 4h perpetual-spot premium index (strictly Vault-filtered above)
        premium_close = np.full((t_len, s_len), np.nan, dtype=np.float64)
        if premiums is not None and premiums.num_rows > 0:
            p_syms = premiums["symbol"].to_pylist()
            p_open_ms = premiums["open_ts"].cast(pa.int64()).to_numpy()
            p_close = premiums["premium_close"].to_numpy()
            for idx_row, sym in enumerate(p_syms):
                s_idx = sym_to_idx.get(sym)
                if s_idx is None:
                    continue
                t_idx = int((p_open_ms[idx_row] - grid_start) // MS_PER_4H)
                if 0 <= t_idx < t_len:
                    premium_close[t_idx, s_idx] = p_close[idx_row]

        # Align funding settlements into half-open bar intervals (open_ts[k], decision_ts[k]]
        funding_rate_sum = np.zeros((t_len, s_len), dtype=np.float64)
        funding_mark_rate_sum = np.zeros((t_len, s_len), dtype=np.float64)
        funding_event_count = np.zeros((t_len, s_len), dtype=np.int16)

        if funding is not None and funding.num_rows > 0:
            f_syms = funding["symbol"].to_pylist()
            f_ts = funding["funding_ts"].cast(pa.int64()).to_numpy()
            f_rates = funding["funding_rate"].to_numpy()
            bar_indices = np.searchsorted(decision_ts_ms, f_ts, side="left")
            for i in range(funding.num_rows):
                s_idx = sym_to_idx.get(f_syms[i])
                if s_idx is None:
                    continue
                b_idx = int(bar_indices[i])
                if b_idx >= t_len:
                    continue
                tau = int(f_ts[i])
                # Strictly enforce half-open interval (open_ts[b_idx], decision_ts[b_idx]]
                if not (open_ts_ms[b_idx] < tau <= decision_ts_ms[b_idx]):
                    continue
                rate = float(f_rates[i])
                if not np.isfinite(rate):
                    continue
                # Value settlement using causal in-bar mark price (linear interp for intra-bar 1h/2h events;
                # exact mark_close for boundary events tau == decision_ts[b_idx])
                m_c = mark_close[b_idx, s_idx]
                m_o = mark_open[b_idx, s_idx]
                if not np.isfinite(m_c):
                    continue
                if tau == decision_ts_ms[b_idx] or not np.isfinite(m_o):
                    mark_px = m_c
                else:
                    frac = (tau - open_ts_ms[b_idx]) / MS_PER_4H
                    mark_px = m_o + frac * (m_c - m_o)
                funding_rate_sum[b_idx, s_idx] += rate
                funding_mark_rate_sum[b_idx, s_idx] += mark_px * rate
                funding_event_count[b_idx, s_idx] += 1

        return AlignedPanel(
            open_ts_ms=open_ts_ms,
            decision_ts_ms=decision_ts_ms,
            symbols=unique_syms,
            open=open_arr,
            high=high_arr,
            low=low_arr,
            close=close_arr,
            base_volume=base_vol_arr,
            quote_volume_usdt=quote_vol_arr,
            taker_buy_quote_usdt=taker_buy_arr,
            trade_count=trade_cnt_arr,
            mark_open=mark_open,
            mark_high=mark_high,
            mark_low=mark_low,
            mark_close=mark_close,
            premium_close=premium_close,
            funding_rate_sum=funding_rate_sum,
            funding_mark_rate_sum=funding_mark_rate_sum,
            funding_event_count=funding_event_count,
            exchange_filters=self.load_exchange_filters(),
        )

    def load_spot_perp_panel(
        self,
        *,
        start_ts: datetime,
        end_ts: datetime,
        symbols: list[str] | None = None,
        vault_token: VaultToken | None = None,
    ) -> SpotPerpAlignedPanel:
        """Load 3-Stage-Vault-checked matched 4h Perp + Spot panel."""
        enforce_three_stage_vault(end_ts, vault_token)
        perp_panel = self._load_panel_after_vault_check(
            start_ts=start_ts,
            end_ts=end_ts,
            symbols=symbols,
        )

        start_ms = _dt_to_ms(start_ts)
        end_ms = _dt_to_ms(end_ts)
        spot_tbl = self._read_filtered(
            self.curated_dir / "spot_klines_4h.parquet",
            "decision_ts",
            start_ms + MS_PER_4H,
            end_ms,
            inclusive_start=True,
        )
        if symbols is not None:
            sym_set = pa.array(symbols, type=pa.string())
            spot_tbl = spot_tbl.filter(pc.is_in(spot_tbl["symbol"], value_set=sym_set))

        t_len = perp_panel.num_bars
        s_len = perp_panel.num_symbols
        grid_start = int(perp_panel.open_ts_ms[0])
        sym_to_idx = {s: i for i, s in enumerate(perp_panel.symbols)}

        s_open = np.full((t_len, s_len), np.nan, dtype=np.float64)
        s_high = np.full((t_len, s_len), np.nan, dtype=np.float64)
        s_low = np.full((t_len, s_len), np.nan, dtype=np.float64)
        s_close = np.full((t_len, s_len), np.nan, dtype=np.float64)
        s_qvol = np.zeros((t_len, s_len), dtype=np.float64)
        s_tcnt = np.zeros((t_len, s_len), dtype=np.int64)

        if spot_tbl.num_rows > 0:
            st_syms = spot_tbl["symbol"].to_pylist()
            st_open_ms = spot_tbl["open_ts"].cast(pa.int64()).to_numpy()
            so = spot_tbl["open"].to_numpy()
            sh = spot_tbl["high"].to_numpy()
            sl = spot_tbl["low"].to_numpy()
            sc = spot_tbl["close"].to_numpy()
            sq = spot_tbl["quote_volume_usdt"].to_numpy()
            st = spot_tbl["trade_count"].to_numpy()
            for i, sym in enumerate(st_syms):
                s_idx = sym_to_idx.get(sym)
                if s_idx is None:
                    continue
                t_idx = int((st_open_ms[i] - grid_start) // MS_PER_4H)
                if 0 <= t_idx < t_len:
                    s_open[t_idx, s_idx] = so[i]
                    s_high[t_idx, s_idx] = sh[i]
                    s_low[t_idx, s_idx] = sl[i]
                    s_close[t_idx, s_idx] = sc[i]
                    s_qvol[t_idx, s_idx] = sq[i]
                    s_tcnt[t_idx, s_idx] = st[i]

        return SpotPerpAlignedPanel(
            perp=perp_panel,
            spot_open=s_open,
            spot_high=s_high,
            spot_low=s_low,
            spot_close=s_close,
            spot_quote_volume_usdt=s_qvol,
            spot_trade_count=s_tcnt,
            spot_filters=self.load_spot_exchange_filters(),
        )

    def load_cross_venue_panel(
        self,
        *,
        start_ts: datetime,
        end_ts: datetime,
        symbols: list[str] | None = None,
        vault_token: VaultToken | None = None,
    ) -> CrossVenueAlignedPanel:
        """Load 3-Stage-Vault-checked matched 4h Binance USDT-M + Bybit Linear panel."""
        enforce_three_stage_vault(end_ts, vault_token)
        bn_panel = self._load_panel_after_vault_check(
            start_ts=start_ts,
            end_ts=end_ts,
            symbols=symbols,
        )

        start_ms = _dt_to_ms(start_ts)
        end_ms = _dt_to_ms(end_ts)
        by_klines = self._read_filtered(
            self.curated_dir / "bybit_klines_4h.parquet",
            "decision_ts",
            start_ms + MS_PER_4H,
            end_ms,
            inclusive_start=True,
        )
        by_mark_path = self.curated_dir / "bybit_mark_klines_4h.parquet"
        by_marks = (
            self._read_filtered(by_mark_path, "decision_ts", start_ms + MS_PER_4H, end_ms, inclusive_start=True)
            if by_mark_path.exists()
            else None
        )
        by_fund_path = self.curated_dir / "bybit_funding_rates.parquet"
        by_funding = (
            self._read_filtered(by_fund_path, "funding_ts", start_ms, end_ms, inclusive_start=False)
            if by_fund_path.exists()
            else None
        )
        if symbols is not None:
            sym_set = pa.array(symbols, type=pa.string())
            by_klines = by_klines.filter(pc.is_in(by_klines["symbol"], value_set=sym_set))

        t_len = bn_panel.num_bars
        s_len = bn_panel.num_symbols
        open_ts_ms = bn_panel.open_ts_ms
        decision_ts_ms = bn_panel.decision_ts_ms
        grid_start = int(open_ts_ms[0])
        sym_to_idx = {s: i for i, s in enumerate(bn_panel.symbols)}

        b_open = np.full((t_len, s_len), np.nan, dtype=np.float64)
        b_high = np.full((t_len, s_len), np.nan, dtype=np.float64)
        b_low = np.full((t_len, s_len), np.nan, dtype=np.float64)
        b_close = np.full((t_len, s_len), np.nan, dtype=np.float64)
        b_bvol = np.zeros((t_len, s_len), dtype=np.float64)
        b_qvol = np.zeros((t_len, s_len), dtype=np.float64)
        b_tcnt = np.zeros((t_len, s_len), dtype=np.int64)

        if by_klines.num_rows > 0:
            bk_syms = by_klines["symbol"].to_pylist()
            bk_open_ms = by_klines["open_ts"].cast(pa.int64()).to_numpy()
            bo = by_klines["open"].to_numpy()
            bh = by_klines["high"].to_numpy()
            bl = by_klines["low"].to_numpy()
            bc = by_klines["close"].to_numpy()
            bbv = by_klines["base_volume"].to_numpy()
            bqv = by_klines["quote_volume_usdt"].to_numpy()
            btc = by_klines["trade_count"].to_numpy()
            for i, sym in enumerate(bk_syms):
                s_idx = sym_to_idx.get(sym)
                if s_idx is None:
                    continue
                t_idx = int((bk_open_ms[i] - grid_start) // MS_PER_4H)
                if 0 <= t_idx < t_len:
                    b_open[t_idx, s_idx] = bo[i]
                    b_high[t_idx, s_idx] = bh[i]
                    b_low[t_idx, s_idx] = bl[i]
                    b_close[t_idx, s_idx] = bc[i]
                    b_bvol[t_idx, s_idx] = bbv[i]
                    b_qvol[t_idx, s_idx] = bqv[i]
                    b_tcnt[t_idx, s_idx] = btc[i]

        bm_open = b_open.copy()
        bm_high = b_high.copy()
        bm_low = b_low.copy()
        bm_close = b_close.copy()
        if by_marks is not None and by_marks.num_rows > 0:
            m_syms = by_marks["symbol"].to_pylist()
            m_open_ms = by_marks["open_ts"].cast(pa.int64()).to_numpy()
            m_mo = by_marks["mark_open"].to_numpy()
            m_mh = by_marks["mark_high"].to_numpy()
            m_ml = by_marks["mark_low"].to_numpy()
            m_mc = by_marks["mark_close"].to_numpy()
            for i, sym in enumerate(m_syms):
                s_idx = sym_to_idx.get(sym)
                if s_idx is None:
                    continue
                t_idx = int((m_open_ms[i] - grid_start) // MS_PER_4H)
                if 0 <= t_idx < t_len:
                    bm_open[t_idx, s_idx] = m_mo[i]
                    bm_high[t_idx, s_idx] = m_mh[i]
                    bm_low[t_idx, s_idx] = m_ml[i]
                    bm_close[t_idx, s_idx] = m_mc[i]

        # Align Bybit funding strictly inside half-open (open_ts[k], decision_ts[k]],
        # valued on Bybit's OWN mark_open/mark_close!
        bf_rate_sum = np.zeros((t_len, s_len), dtype=np.float64)
        bf_mark_rate_sum = np.zeros((t_len, s_len), dtype=np.float64)
        bf_event_count = np.zeros((t_len, s_len), dtype=np.int16)
        if by_funding is not None and by_funding.num_rows > 0:
            f_syms = by_funding["symbol"].to_pylist()
            f_ts = by_funding["funding_ts"].cast(pa.int64()).to_numpy()
            f_rates = by_funding["funding_rate"].to_numpy()
            bar_indices = np.searchsorted(decision_ts_ms, f_ts, side="left")
            for i in range(by_funding.num_rows):
                s_idx = sym_to_idx.get(f_syms[i])
                if s_idx is None:
                    continue
                b_idx = int(bar_indices[i])
                if b_idx >= t_len:
                    continue
                tau = int(f_ts[i])
                if not (open_ts_ms[b_idx] < tau <= decision_ts_ms[b_idx]):
                    continue
                rate = float(f_rates[i])
                if not np.isfinite(rate):
                    continue
                m_c = bm_close[b_idx, s_idx]
                m_o = bm_open[b_idx, s_idx]
                if not np.isfinite(m_c):
                    continue
                if tau == decision_ts_ms[b_idx] or not np.isfinite(m_o):
                    mark_px = m_c
                else:
                    frac = (tau - open_ts_ms[b_idx]) / MS_PER_4H
                    mark_px = m_o + frac * (m_c - m_o)
                bf_rate_sum[b_idx, s_idx] += rate
                bf_mark_rate_sum[b_idx, s_idx] += mark_px * rate
                bf_event_count[b_idx, s_idx] += 1

        by_filters_raw = self.load_bybit_exchange_filters()
        by_filters_compat = {
            sym: ExchangeFilter(
                symbol=sym,
                price_tick_size=bf.price_tick_size,
                qty_step_size=bf.qty_step_size,
                exchange_min_notional_usd=bf.exchange_min_notional_usd,
                tier1_maint_margin_rate=bf.tier1_maint_margin_rate,
            )
            for sym, bf in by_filters_raw.items()
        }
        by_panel = AlignedPanel(
            open_ts_ms=open_ts_ms.copy(),
            decision_ts_ms=decision_ts_ms.copy(),
            symbols=bn_panel.symbols,
            open=b_open,
            high=b_high,
            low=b_low,
            close=b_close,
            base_volume=b_bvol,
            quote_volume_usdt=b_qvol,
            taker_buy_quote_usdt=np.zeros((t_len, s_len), dtype=np.float64),
            trade_count=b_tcnt,
            mark_open=bm_open,
            mark_high=bm_high,
            mark_low=bm_low,
            mark_close=bm_close,
            premium_close=np.full((t_len, s_len), np.nan, dtype=np.float64),
            funding_rate_sum=bf_rate_sum,
            funding_mark_rate_sum=bf_mark_rate_sum,
            funding_event_count=bf_event_count,
            exchange_filters=by_filters_compat,
        )
        return CrossVenueAlignedPanel(
            binance=bn_panel,
            bybit=by_panel,
            bybit_filters=by_filters_raw,
        )
