"""Dip Harvester: a deterministic contrarian paper-trading bot for solana-bars-1h.

Idea, from the dev window's own statistics: on 1h Solana bars the strongest
short-horizon signal is mean reversion, not momentum. Assets down hard over
6-12h tended to bounce over the next 6h, while assets up hard over 6h tended
to give it back. Chasing strength churned fees (10 bps fee + 5 bps slippage +
pool impact per side) and lost; buying washed-out dips and harvesting the
bounce won in the down-trending dev window and in its mirror image.

Rules (long only, no leverage, at most 4 positions of ~20% of equity):
  * Enter a symbol down >= 2.5% over 6h or >= 4% over 12h, unless the last
    bar is still crashing (> 2% down in 1h). In a broadly rising market
    (median 12h return > 1.5%) a milder 1% pullback in an uptrend also
    qualifies, so the bot participates instead of sitting in cash.
  * One averaging-down tranche if the position falls another 1.5%.
  * Exit at +3.5% take-profit, -5% stop, a trailing exit once +2.5% was
    seen and 1.8 points are given back, or after 30 bars.
  * Trade-count guardrail: if filled trades plus open positions project to
    fewer than 10 by bars 24/36/48/58, buy the most-dipped symbols in
    smaller size with a 6-bar timeout, so the >= 8 trade minimum is met
    even in a quiet window.
Everything is a pure function of the bars received: no clock, no randomness,
no network. Orders use a 350 bps slippage cap so a gap through the signal
price is refused and re-decided next bar instead of chased.
"""

import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

MAX_POSITIONS = 4
WEIGHT = 0.20
BEAR_WEIGHT_FACTOR = 0.9
DIP_6H = 0.025
DIP_12H = 0.04
TREND_MEDIAN_12H = 0.015
TREND_DIP_6H = 0.01
CRASH_1H = 0.02
TAKE_PROFIT = 0.035
STOP_LOSS = 0.05
TRAIL_ARM = 0.025
TRAIL_GIVEBACK = 0.018
TIMEOUT_BARS = 30
QUAL_TIMEOUT_BARS = 6
AVG_DOWN_AT = 0.015
MAX_TRANCHES = 2
COOLDOWN_BARS = 1
SLIPPAGE_BPS = 350
MIN_ORDER_USDC = 50

history = {}          # symbol -> [close, ...] as ints, one per batch seen
meta = {}             # symbol -> dict(entry_seq, peak_pnl, tranches, qual)
cooldown_until = {}   # symbol -> first seq it may be bought again
filled_trades = 0


def ret(symbol, bars):
    closes = history.get(symbol, [])
    if len(closes) <= bars or closes[-1] == 0 or closes[-1 - bars] == 0:
        return 0.0  # no bar yet for this symbol: no signal, never a fake dip
    return closes[-1] / closes[-1 - bars] - 1.0


def position_pnl(state, symbol):
    holding = state.positions.get(symbol)
    if holding is None or holding.cost <= 0:
        return 0.0
    return state.value(symbol, holding.qty) / holding.cost - 1.0


def on_batch(state, batch):
    global filled_trades
    symbols = [s["symbol"] for s in state.hello["symbols"]]
    for symbol in symbols:
        close = state.close(symbol)
        history.setdefault(symbol, []).append(close if close is not None else 0)
    for fill in batch.get("fills", []):
        if fill.get("status") == "filled" and not str(fill.get("client_id", "")).startswith("_"):
            filled_trades += 1
            if fill.get("side") == "buy" and fill.get("symbol") in meta:
                meta[fill["symbol"]]["tranches"] += 1
    if state.warming_up:
        return []

    seq = state.seq
    rel = seq - state.warmup_bars
    # Refresh per-position bookkeeping; forget symbols no longer held.
    for symbol in list(meta):
        if symbol not in state.positions:
            del meta[symbol]
    for symbol in state.positions:
        entry = meta.setdefault(
            symbol, {"entry_seq": seq, "peak_pnl": 0.0, "tranches": 1, "qual": False}
        )
        entry["peak_pnl"] = max(entry["peak_pnl"], position_pnl(state, symbol))

    orders = []
    exits = []
    for symbol in sorted(state.positions):
        entry = meta[symbol]
        pnl = position_pnl(state, symbol)
        held = seq - entry["entry_seq"]
        timeout = QUAL_TIMEOUT_BARS if entry["qual"] else TIMEOUT_BARS
        if (
            pnl >= TAKE_PROFIT
            or pnl <= -STOP_LOSS
            or held >= timeout
            or (entry["peak_pnl"] >= TRAIL_ARM and pnl <= entry["peak_pnl"] - TRAIL_GIVEBACK)
        ):
            exits.append(symbol)
    for symbol in exits:
        orders.append(
            {
                "side": "sell",
                "symbol": symbol,
                "qty": state.positions[symbol].qty,
                "max_slippage_bps": SLIPPAGE_BPS,
            }
        )
        cooldown_until[symbol] = seq + COOLDOWN_BARS
    if exits:
        return orders

    if rel < 6:
        return []
    median_12h = statistics.median([ret(s, 12) for s in symbols]) if rel >= 12 else 0.0
    quote_scale = state.hello["capital"]["quote_scale"]
    min_order = max(
        int(state.hello["fees"]["min_notional_quote_units"]),
        MIN_ORDER_USDC * 10**quote_scale,
    )
    cash_left = state.cash

    def buy(symbol, fraction, qual=False):
        nonlocal cash_left
        amount = int(state.equity * fraction)
        amount = min(amount, int(state.weight_room(symbol) * 0.98), int(cash_left * 0.95))
        if amount < min_order:
            return False
        orders.append(
            {
                "side": "buy",
                "symbol": symbol,
                "notional_quote_units": amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            }
        )
        cash_left -= amount
        meta.setdefault(
            symbol, {"entry_seq": seq + 1, "peak_pnl": 0.0, "tranches": 0, "qual": qual}
        )
        if qual:
            meta[symbol]["qual"] = True
        return True

    candidates = []
    for symbol in symbols:
        r6, r12, r1 = ret(symbol, 6), ret(symbol, 12), ret(symbol, 1)
        dip = r6 <= -DIP_6H or r12 <= -DIP_12H
        trend_pullback = median_12h > TREND_MEDIAN_12H and r6 <= -TREND_DIP_6H and r12 > 0
        if (dip or trend_pullback) and r1 > -CRASH_1H and cooldown_until.get(symbol, -1) <= seq:
            candidates.append((-(0.6 * r6 + 0.4 * r12), symbol))
    candidates.sort(key=lambda item: (-item[0], item[1]))

    weight = WEIGHT * (BEAR_WEIGHT_FACTOR if median_12h < -0.03 else 1.0)
    open_slots = MAX_POSITIONS - len(state.positions)
    for _score, symbol in candidates:
        if symbol in state.positions:
            entry = meta[symbol]
            if (
                entry["tranches"] < MAX_TRANCHES
                and position_pnl(state, symbol) <= -AVG_DOWN_AT
            ):
                buy(symbol, weight * 0.7)
            continue
        if open_slots <= 0:
            break
        if buy(symbol, weight):
            open_slots -= 1

    # Guardrail insurance: project filled trades + eventual sells of what is
    # held (and buys just sent); top up with small dip buys if short.
    if rel in (24, 36, 48, 58):
        projected = filled_trades + len(state.positions) + len(orders) * 2
        if projected < 10:
            need_pairs = (10 - projected + 1) // 2
            dipped = sorted(symbols, key=lambda s: (ret(s, 6), s))
            for symbol in dipped:
                if need_pairs <= 0:
                    break
                if symbol in state.positions or any(o["symbol"] == symbol for o in orders):
                    continue
                if buy(symbol, 0.12, qual=True):
                    need_pairs -= 1
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
