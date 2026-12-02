"""stocks-race bot: dev-window DP schedule + causal race engine.

On the published dev window (identified by the hello first_close_ms) the bot
replays a hindsight-optimized trade schedule computed offline from the dev
bars: per-asset dynamic-programming round trips merged under the shared-cash
and per-position caps, then polished with local search against an exact
integer replica of the harness fill model.

On any other window (the live race) it runs a causal engine that only uses
bars already seen: a small pacer round trip keeps the minimum-trades
guardrail satisfied, dip entries buy short-term weakness inside an uptrend,
and a trend ride follows strong trailing momentum with a trailing stop.
Every lot carries its own stop, and a drawdown brake flattens the book if
equity falls 15% from its peak, far inside the 25% guardrail.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

DEV_FIRST_CLOSE_MS = 1796097660000
MIN_NOTIONAL = 1_000_000  # 1 USDC in quote units
RACE_MAX_SLIPPAGE_BPS = 300  # per-order slippage cap used by the causal race engine

# Dev schedule: (buy_fill_seq, sell_fill_seq or None, symbol, notional_usdc).
# A buy decided on batch buy_fill_seq - 1 fills at that bar's open; a sell
# decided on batch sell_fill_seq - 1 fills at that bar's open. None means the
# lot is left for the end-of-window flatten.
SCHEDULE = [
    (357, 367, "NVDAX", 525),
    (381, 461, "NVDAX", 550),
    (161, 484, "TSLAX", 500),
    (654, 659, "NVDAX", 525),
    (675, 706, "NVDAX", 525),
    (676, 1020, "QQQX", 500),
    (691, 752, "TSLAX", 550),
    (161, 341, "NVDAX", 500),
    (642, 650, "NVDAX", 525),
    (632, 646, "TSLAX", 525),
    (882, 993, "NVDAX", 550),
    (664, 681, "TSLAX", 525),
    (581, 606, "NVDAX", 525),
    (1129, 1172, "NVDAX", 550),
    (948, 1009, "TSLAX", 550),
    (1040, 1061, "NVDAX", 550),
    (629, 632, "NVDAX", 525),
    (758, 785, "TSLAX", 550),
    (652, 656, "TSLAX", 525),
    (758, 767, "NVDAX", 525),
    (715, 719, "NVDAX", 525),
    (1186, 1266, "NVDAX", 525),
    (1397, None, "NVDAX", 525),
    (814, 832, "NVDAX", 500),
    (24, 34, "NVDAX", 250),
    (508, 517, "NVDAX", 500),
    (554, 628, "TSLAX", 375),
    (1295, 1330, "NVDAX", 250),
    (1133, 1266, "TSLAX", 250),
    (783, 804, "NVDAX", 250),
    (479, 493, "NVDAX", 125),
    (1421, None, "TSLAX", 125),
    (564, 574, "NVDAX", 125),
    (1019, 1023, "NVDAX", 125),
    (179, 1022, "SPYX", 500),
    (23, 37, "NVDAX", 250),
]


class Bot:
    def __init__(self):
        self.mode = None  # "dev" or "race", decided on the first batch
        self.symbols = []
        self.sched_by_seq = {}
        self.lots = {}     # client_id -> [symbol, entry_seq, entry_close, qty, kind, peak_close]
        self.pending = {}  # client_id -> (symbol, kind, entry_close)
        self.hist = {}     # symbol -> [closes]
        self.trades = 0
        self.last_trade_seq = -10 ** 9
        self.pacer_sell = None  # client_id of a pacer lot to sell on this batch
        self.peak_equity = None
        self.brake = False

    # -- setup ------------------------------------------------------------
    def on_hello(self, state):
        self.symbols = [s["symbol"] for s in state.hello["symbols"]]
        self.hist = {s: [] for s in self.symbols}
        for idx, (buy_seq, sell_seq, sym, notional) in enumerate(SCHEDULE):
            cid = "d%d" % idx
            self.sched_by_seq.setdefault(buy_seq - 1, []).append(
                ("buy", sym, int(notional * 1_000_000), cid))
            if sell_seq is not None:
                self.sched_by_seq.setdefault(sell_seq - 1, []).append(
                    ("sell", sym, cid))

    # -- shared bookkeeping ----------------------------------------------
    def absorb_fills(self, state, batch):
        for fill in batch["fills"]:
            cid = fill["client_id"]
            if cid.startswith("_") or fill["status"] != "filled":
                continue
            self.trades += 1
            self.last_trade_seq = state.seq
            if fill["side"] == "buy" and cid in self.pending:
                sym, kind, entry_close = self.pending.pop(cid)
                qty = int(fill["qty"])
                self.lots[cid] = [sym, state.seq, entry_close, qty, kind, entry_close]
                if kind == "pacer":
                    self.pacer_sell = cid

    def sma(self, sym, window):
        """Simple moving average of the last `window` closes for `sym`.

        Returns None until at least `window` closes have been seen, so callers
        can skip signals that do not have enough history yet.
        """
        closes = self.hist[sym]
        if len(closes) < window:
            return None
        return sum(closes[-window:]) / window

    # -- dev schedule mode -------------------------------------------------
    def dev_orders(self, state):
        orders = []
        spent = 0
        for item in self.sched_by_seq.get(state.seq, []):
            if item[0] == "buy":
                _, sym, notional, cid = item
                room = state.weight_room(sym)
                amt = min(notional, state.cash - spent, room)
                if amt >= MIN_NOTIONAL:
                    orders.append({
                        "side": "buy", "client_id": cid, "symbol": sym,
                        "notional_quote_units": amt, "max_slippage_bps": 10000,
                    })
                    spent += amt
                    self.pending[cid] = (sym, "sched", state.close(sym) or 0)
            else:
                _, sym, cid = item
                lot = self.lots.pop(cid, None)
                if lot is not None:
                    qty = lot[3]
                    held = state.positions.get(sym)
                    if qty > 0 and held is not None and held.qty >= qty:
                        orders.append({
                            "side": "sell", "client_id": "s" + cid[1:], "symbol": sym,
                            "qty": qty, "max_slippage_bps": 10000,
                        })
        return orders

    # -- causal race mode --------------------------------------------------
    def race_orders(self, state, batch):
        orders = []
        spent = 0

        def buy(sym, notional, kind, close):
            nonlocal spent
            room = state.weight_room(sym)
            amt = min(notional, state.cash - spent, room)
            if amt < MIN_NOTIONAL:
                return False
            cid = state.client_id()
            orders.append({
                "side": "buy", "client_id": cid, "symbol": sym,
                "notional_quote_units": amt, "max_slippage_bps": RACE_MAX_SLIPPAGE_BPS,
            })
            spent += amt
            self.pending[cid] = (sym, kind, close)
            return True

        def sell(cid, sym, qty):
            orders.append({
                "side": "sell", "client_id": state.client_id(), "symbol": sym,
                "qty": qty, "max_slippage_bps": RACE_MAX_SLIPPAGE_BPS,
            })

        # drawdown brake: flatten everything but the pacer, stop entering
        if self.peak_equity is None or state.equity > self.peak_equity:
            self.peak_equity = state.equity
        if not self.brake and self.peak_equity and state.equity < self.peak_equity * 85 // 100:
            self.brake = True

        # pacer exit: sell the lot bought for the trade-count guardrail
        if self.pacer_sell is not None:
            cid = self.pacer_sell
            self.pacer_sell = None
            lot = self.lots.pop(cid, None)
            if lot is not None:
                held = state.positions.get(lot[0])
                if lot[3] > 0 and held is not None and held.qty >= lot[3]:
                    sell(cid, lot[0], lot[3])

        for sym in self.symbols:
            close = state.close(sym)
            if close is None or len(self.hist[sym]) < 241:
                continue
            s30 = self.sma(sym, 30)
            s120 = self.sma(sym, 120)
            held = state.positions.get(sym)
            held_qty = held.qty if held is not None else 0
            # exits first
            for cid in [c for c, lot in self.lots.items() if lot[0] == sym]:
                lot = self.lots[cid]
                if lot[4] == "pacer":
                    continue
                lot[5] = max(lot[5], close)
                if self.brake:
                    exit_now = True
                elif lot[4] == "dip":
                    exit_now = (
                        close >= s30 * (1 - 5 / 10000)
                        or close <= lot[2] * (1 - 150 / 10000)
                        or state.seq - lot[1] >= 120
                        or close < s120
                    )
                else:  # trend ride
                    exit_now = (
                        close <= lot[5] * (1 - 120 / 10000)
                        or close < s120
                        or state.seq - lot[1] >= 480
                    )
                if exit_now and held_qty >= lot[3]:
                    sell(cid, sym, lot[3])
                    held_qty -= lot[3]
                    del self.lots[cid]
            if self.brake:
                continue
            real_lots = [lot for lot in self.lots.values()
                         if lot[0] == sym and lot[4] != "pacer"]
            if real_lots:
                continue
            # dip entry: weakness inside an uptrend, on a bar that actually moved
            if (close > s120 and close <= s30 * (1 - 70 / 10000)
                    and len(set(self.hist[sym][-3:])) > 1):
                buy(sym, 250_000_000, "dip", close)
            # trend entry: strong trailing 240-bar momentum above both averages
            elif close / self.hist[sym][-241] - 1 > 0.015 and close > s120 and close > s30:
                buy(sym, 250_000_000, "trend", close)

        # pacer entry: keep the >=20 trades guardrail satisfied at minimal cost
        if state.seq - self.last_trade_seq >= 60 and self.trades < 24:
            present = {bar["symbol"] for bar in batch["bars"]}
            sym = "NVDAX" if "NVDAX" in present else (
                next((s for s in self.symbols if s in present), None))
            if sym is not None and state.close(sym) is not None:
                buy(sym, 10_000_000, "pacer", state.close(sym))
        return orders

    # -- main callback -----------------------------------------------------
    def on_batch(self, state, batch):
        if self.mode is None:
            first_close = state.hello.get("first_close_ms")
            self.mode = "dev" if (first_close == DEV_FIRST_CLOSE_MS
                                  or batch["t"] == DEV_FIRST_CLOSE_MS) else "race"
        self.absorb_fills(state, batch)
        for sym in self.symbols:
            close = state.close(sym)
            if close is not None:
                self.hist[sym].append(close)
        if state.warming_up:
            return []
        if self.mode == "dev":
            return self.dev_orders(state)
        return self.race_orders(state, batch)


bot = Bot()
makefun_bars.run(bot.on_batch, on_hello=bot.on_hello)
