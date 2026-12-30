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
from crypto_cs.vault import VaultToken, enforce_vault_boundary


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
