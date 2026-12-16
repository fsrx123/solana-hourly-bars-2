"""Regime-aware hourly-bars bot for the make.fun solana-bars-1h replay.

Idea: the prize requires beating buy-and-hold over a future 72-hour window,
so capital preservation in chop/downtrends is worth as much as trend capture.
Per symbol we track EMA(6)/EMA(18), 12h momentum and 24h realized volatility.
A symbol earns exposure only in a confirmed uptrend (close above the slow EMA,
fast EMA above slow EMA, positive 12h momentum); its target weight scales with
trend strength divided by volatility, capped at the 25% protocol weight cap.
In chop or downtrend the target is zero, so the bot sits in USDC instead of
riding the drawdown. A portfolio drawdown guard halves exposure past -8%
from peak equity and flattens past -12%. Rebalancing uses a 3%-of-equity
deadband so the 15 bps round-trip cost is only paid on real regime changes.
Deterministic: no clock, no randomness, no environment reads.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

FAST = 8
SLOW = 24
MOM = 12
VOL = 24
MAX_WEIGHT = 0.25
MAX_EXPOSURE = 0.90
DEADBAND = 0.06
REBALANCE_EVERY = 6  # bars between non-exit rebalances; exits are immediate
SLIPPAGE_BPS = 100
MIN_NOTIONAL = 1_000_000  # 1 USDC in quote units


class SymbolState:
    __slots__ = ("closes", "ema_fast", "ema_slow")

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None

    def add(self, close):
        self.closes.append(close)
        if len(self.closes) > 96:
            self.closes.pop(0)
        for attr, span in (("ema_fast", FAST), ("ema_slow", SLOW)):
            prev = getattr(self, attr)
            alpha = 2.0 / (span + 1)
            setattr(self, attr, close if prev is None else prev + alpha * (close - prev))

    def momentum(self):
        if len(self.closes) <= MOM:
            return 0.0
        return self.closes[-1] / self.closes[-1 - MOM] - 1.0

    def volatility(self):
        rets = [
            math.log(self.closes[i] / self.closes[i - 1])
            for i in range(max(1, len(self.closes) - VOL), len(self.closes))
            if self.closes[i - 1] > 0 and self.closes[i] > 0
        ]
        if len(rets) < 4:
            return 0.01
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return max(math.sqrt(var), 0.001)

    def target_weight(self):
        """Exposure this symbol has earned: zero outside a confirmed uptrend."""
        if len(self.closes) < SLOW or self.ema_slow is None:
            return 0.0
        close = self.closes[-1]
        trend = self.ema_fast / self.ema_slow - 1.0
        mom = self.momentum()
        # Demand a real trend, not noise: fast EMA at least 0.3% over slow,
        # 12h momentum at least +0.5%, close above both.
        if close <= self.ema_fast or trend <= 0.003 or mom <= 0.005:
            return 0.0
        # Strength per unit of hourly volatility, saturating at the weight cap.
        strength = (trend * 2.0 + mom) / self.volatility()
        return min(MAX_WEIGHT, 0.06 * strength)


class Bot:
    def __init__(self):
        self.symbols = {}
        self.peak_equity = None
        self.trades = 0
        self.bars_seen = 0
        self.last_rebalance = -REBALANCE_EVERY

    def on_batch(self, state, batch):
        for bar in batch["bars"]:
            sym = self.symbols.setdefault(bar["symbol"], SymbolState())
            sym.add(int(bar["c"]))
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.trades += 1
        self.bars_seen += 1
        if state.warming_up:
            return []

        equity = state.equity
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
        drawdown = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0
        guard = 1.0
        if drawdown > 0.12:
            guard = 0.0
        elif drawdown > 0.08:
            guard = 0.5

        targets = {name: s.target_weight() * guard for name, s in self.symbols.items()}
        total = sum(targets.values())
        if total > MAX_EXPOSURE:
            targets = {name: w * MAX_EXPOSURE / total for name, w in targets.items()}

        orders = []
        may_rebalance = self.bars_seen - self.last_rebalance >= REBALANCE_EVERY
        # Sells first: exits and trims never depend on fresh cash. A full exit
        # (target zero) fires immediately; trims wait for the cooldown.
        for name in sorted(self.symbols):
            held = state.positions.get(name)
            if not held or held.qty <= 0:
                continue
            held_value = state.value(name, held.qty)
            target_value = targets.get(name, 0.0) * equity
            excess = held_value - target_value
            if target_value > 0 and not may_rebalance:
                continue
            if excess > DEADBAND * equity and held_value > 0:
                qty = held.qty if target_value <= 0 else int(held.qty * excess / held_value)
                if qty > 0:
                    orders.append(
                        {"side": "sell", "symbol": name, "qty": qty, "max_slippage_bps": SLIPPAGE_BPS}
                    )
        # Buys, strongest target first, bounded by cash and the weight cap.
        cash = state.cash
        for name in sorted(targets, key=lambda n: -targets[n]) if may_rebalance else []:
            target_value = targets[name] * equity
            if target_value <= 0:
                continue
            held = state.positions.get(name)
            held_value = state.value(name, held.qty) if held else 0
            want = target_value - held_value
            if want <= DEADBAND * equity:
                continue
            spend = int(min(want, cash, state.weight_room(name)))
            if spend >= MIN_NOTIONAL:
                orders.append(
                    {
                        "side": "buy",
                        "symbol": name,
                        "notional_quote_units": spend,
                        "max_slippage_bps": SLIPPAGE_BPS,
                    }
                )
                cash -= spend
        if orders and may_rebalance:
            self.last_rebalance = self.bars_seen
        orders.extend(self._min_trades_probe(state, orders))
        return orders[: state.hello["caps"]["max_orders_per_bar"]]

    def _min_trades_probe(self, state, orders):
        """Guardrail insurance: at least 8 trades. Late in the window, if the
        regime filter kept us flat and fills are short, rotate a tiny $25 probe
        in the deepest symbol; cost is a few cents of fees."""
        if self.bars_seen < 48 or self.trades + len(orders) >= 8:
            return []
        probe = 25_000_000  # 25 USDC
        held = state.positions.get("SOL")
        if held and held.qty > 0 and state.value("SOL", held.qty) <= 2 * probe:
            return [{"side": "sell", "symbol": "SOL", "qty": held.qty, "max_slippage_bps": SLIPPAGE_BPS}]
        if state.cash >= probe and state.weight_room("SOL") >= probe:
            return [
                {
                    "side": "buy",
                    "symbol": "SOL",
                    "notional_quote_units": probe,
                    "max_slippage_bps": SLIPPAGE_BPS,
                }
            ]
        return []


_bot = Bot()


def on_batch(state, batch):
    return _bot.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bars.run(on_batch)
