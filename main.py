"""BTC Ledger bot — strategy v3: trend-filtered buy-and-hold + regime filter + no rebuy after stop.

v2's weakness was the reversed (downtrend) window: it bought counter-trend
bounces and bled ~10%. v3 adds:
  * a long moving-average regime filter: only buy when the close is above
    the LONG average (or the long average is rising);
  * after a trailing-stop exit, no rebuy of that asset for STOP_COOL
    candles (or the rest of the window when STOP_COOL is large).
"""
import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
HOLD = {"action": "hold"}


class AssetState:
    __slots__ = ("closes", "held", "qty", "peak", "cool_until", "pending",
                 "stopped")

    def __init__(self):
        self.closes = []
        self.held = False
        self.qty = 0
        self.peak = 0
        self.cool_until = -1
        self.pending = None
        self.stopped = False  # was stopped out; rebuy only after STOP_COOL


class Bot:
    def __init__(self, fast=8, slow=12, entry_thr=0.002, buy_pct=33,
                 stop=0.05, cool=2, maxdd=0.05, long_=24,
                 regime="above_long", stop_cool=288):
        self.fast = fast
        self.slow = slow
        self.entry_thr = entry_thr
        self.buy_pct = buy_pct
        self.stop = stop
        self.cool = cool
        self.maxdd = maxdd
        self.long = long_
        self.regime = regime
        self.stop_cool = stop_cool
        self.assets = {}
        self.btc = PBTC
        self.step = -1
        self.t0 = None
        self.peak_equity = PBTC
        self.braked = False

    def _state(self, asset):
        st = self.assets.get(asset)
        if st is None:
            st = self.assets[asset] = AssetState()
        return st

    def equity(self):
        e = self.btc
        for a, st in self.assets.items():
            if st.qty > 0 and st.closes:
                e += st.qty * st.closes[-1] // PBTC
        return e

    def _apply_pending(self, st, asset, t, open_):
        if st.pending is None:
            return
        side, amount, pt = st.pending
        st.pending = None
        if t != pt + STEP_MS:
            return
        if side == "buy":
            q = (amount * 9970 // 10000) * PBTC // open_
            if q == 0:
                return
            self.btc -= amount
            st.qty += q
            st.held = True
            st.peak = open_
        else:
            gross = amount * open_ // PBTC
            self.btc += gross * 9970 // 10000
            st.qty -= amount
            if st.qty <= 0:
                st.qty = 0
                st.held = False

    def _ma(self, closes, n):
        return sum(closes[-n:]) / n

    def on_line(self, asset, t, open_, high, low, close):
        if self.t0 is None:
            self.t0 = t
        step = (t - self.t0) // STEP_MS
        if step != self.step:
            self.step = step
        st = self._state(asset)
        self._apply_pending(st, asset, t, open_)
        st.closes.append(close)
        need = max(self.slow, self.long) + 1
        if len(st.closes) > need:
            del st.closes[: len(st.closes) - need]

        eq = self.equity()
        if eq > self.peak_equity:
            self.peak_equity = eq
        if self.braked:
            if eq >= self.peak_equity * (1.0 - self.maxdd / 2.0):
                self.braked = False
            else:
                if st.held:
                    st.pending = ("sell", st.qty, t)
                    st.cool_until = step + self.cool
                    return {"action": "sell", "pct": 100}
                return HOLD
        elif eq < self.peak_equity * (1.0 - self.maxdd):
            self.braked = True
            if st.held:
                st.pending = ("sell", st.qty, t)
                st.cool_until = step + self.cool
                return {"action": "sell", "pct": 100}
            return HOLD

        n = len(st.closes)
        if n < self.slow:
            return HOLD
        fast = self._ma(st.closes, self.fast)
        slow = self._ma(st.closes, self.slow)

        if st.held:
            if close > st.peak:
                st.peak = close
            if close < st.peak * (1.0 - self.stop):
                st.pending = ("sell", st.qty, t)
                st.cool_until = step + self.stop_cool
                st.stopped = True
                return {"action": "sell", "pct": 100}
            return HOLD

        # not held: entry needs the fast/slow uptrend AND the regime filter
        if step < st.cool_until:
            return HOLD
        up = fast > slow * (1.0 + self.entry_thr)
        if not up:
            return HOLD
        if self.long > 0 and n >= self.long:
            long_ma = self._ma(st.closes, self.long)
            if self.regime == "above_long":
                if not (close > long_ma):
                    return HOLD
            elif self.regime == "long_rising":
                prev = sum(st.closes[-self.long - 12:-12]) / self.long if n >= self.long + 12 else None
                if prev is None or not (long_ma > prev):
                    return HOLD
        spend = eq * self.buy_pct // 100
        if spend > self.btc:
            return HOLD
        st.pending = ("buy", spend, t)
        return {"action": "buy", "pct": self.buy_pct}

    def decide(self, line):
        try:
            c = json.loads(line)
        except Exception:
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t = c.get("asset"), c.get("t")
        o, cl = c.get("open"), c.get("close")
        if (not isinstance(asset, str) or type(t) is not int
                or not isinstance(o, str) or not o.isdigit()
                or not isinstance(cl, str) or not cl.isdigit()):
            return HOLD
        h, l = c.get("high"), c.get("low")
        hi = int(h) if isinstance(h, str) and h.isdigit() else int(cl)
        lo = int(l) if isinstance(l, str) and l.isdigit() else int(cl)
        return self.on_line(asset, t, int(o), hi, lo, int(cl))


def main():
    bot = Bot()
    out = sys.stdout
    src = sys.stdin.buffer
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
