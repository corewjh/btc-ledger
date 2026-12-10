"""Bot5: flexible candidate bot for BTC Ledger optimization.

Extends v3 (trend filter + regime filter + trailing stop + no-rebuy +
global brake) with independently switchable ideas:
  confirm       : consecutive signal candles required before buying (1 = v3)
  strongest_only: buy only the asset with the largest fast/slow spread
  tp / tp_sell  : take-profit at +tp since entry, selling tp_sell% of E once
  tighten       : ratchet the trailing stop tighter as the gain grows
  time_exit     : exit if no new peak for N candles (0 = off)
  rebuy_thr     : entry threshold after a stop-out (None = entry_thr)
  pct_mode      : 'flat' (buy_pct always) or 'strength' (scale by spread)

All other mechanics mirror repo/main.py exactly (pending fills at next
open, integer ledger, global brake).
"""
import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
HOLD = {"action": "hold"}


class AssetState:
    __slots__ = ("closes", "held", "qty", "peak", "cool_until", "pending",
                 "stopped", "entry_price", "tp_done", "sig_count",
                 "last_peak_step", "spread")

    def __init__(self):
        self.closes = []
        self.held = False
        self.qty = 0
        self.peak = 0
        self.cool_until = -1
        self.pending = None
        self.stopped = False
        self.entry_price = 0
        self.tp_done = False
        self.sig_count = 0
        self.last_peak_step = -1
        self.spread = None


class Bot5:
    def __init__(self, fast=8, slow=12, entry_thr=0.002, buy_pct=33,
                 stop=0.05, cool=2, maxdd=0.05, long_=24,
                 regime="above_long", stop_cool=288,
                 confirm=1, strongest_only=False,
                 tp=0.0, tp_sell=20, tighten=False, time_exit=0,
                 rebuy_thr=None, pct_mode="flat", pct_lo=25, pct_hi=50,
                 vol_cap=0.0, leader_tol=0.0, pct_after_stop=0,
                 max_stops=0):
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
        self.confirm = confirm
        self.strongest_only = strongest_only
        self.tp = tp
        self.tp_sell = tp_sell
        self.tighten = tighten
        self.time_exit = time_exit
        self.rebuy_thr = entry_thr if rebuy_thr is None else rebuy_thr
        self.pct_mode = pct_mode
        self.pct_lo = pct_lo
        self.pct_hi = pct_hi
        self.vol_cap = vol_cap
        self.leader_tol = leader_tol
        self.pct_after_stop = pct_after_stop
        self.max_stops = max_stops
        self.any_stopped = False
        self.stop_count = 0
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
            st.entry_price = open_
            st.tp_done = False
            st.last_peak_step = self.step
        else:
            gross = amount * open_ // PBTC
            self.btc += gross * 9970 // 10000
            st.qty -= amount
            if st.qty <= 0:
                st.qty = 0
                st.held = False

    def _ma(self, closes, n):
        return sum(closes[-n:]) / n

    def _stop_level(self, st):
        """Effective trailing-stop fraction; tightens as the gain grows."""
        if not self.tighten or st.entry_price <= 0:
            return self.stop
        gain = st.peak / st.entry_price - 1.0
        if gain >= 0.10:
            return min(self.stop, 0.02)
        if gain >= 0.05:
            return min(self.stop, 0.035)
        return self.stop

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
        spread = fast / slow - 1.0
        st.spread = spread

        if st.held:
            if close > st.peak:
                st.peak = close
                st.last_peak_step = step
            # take-profit once per entry
            if (self.tp > 0 and not st.tp_done and st.entry_price > 0
                    and close >= st.entry_price * (1.0 + self.tp)):
                st.tp_done = True
                want = eq * self.tp_sell // 100
                qty = min(st.qty, want * PBTC // close)
                if qty > 0:
                    st.pending = ("sell", qty, t)
                    return {"action": "sell", "pct": self.tp_sell}
            # time exit: no new peak for time_exit candles
            if (self.time_exit > 0 and st.last_peak_step >= 0
                    and step - st.last_peak_step >= self.time_exit):
                st.pending = ("sell", st.qty, t)
                st.cool_until = step + self.cool
                return {"action": "sell", "pct": 100}
            if close < st.peak * (1.0 - self._stop_level(st)):
                st.pending = ("sell", st.qty, t)
                st.cool_until = step + self.stop_cool
                st.stopped = True
                st.sig_count = 0
                self.any_stopped = True
                self.stop_count += 1
                return {"action": "sell", "pct": 100}
            return HOLD

        # not held: entry
        if self.max_stops > 0 and self.stop_count >= self.max_stops:
            return HOLD
        if step < st.cool_until:
            st.sig_count = 0
            return HOLD
        thr = self.rebuy_thr if st.stopped else self.entry_thr
        up = spread > thr
        if self.long > 0 and n >= self.long:
            long_ma = self._ma(st.closes, self.long)
            if self.regime == "above_long":
                if not (close > long_ma):
                    up = False
            elif self.regime == "long_rising":
                prev = (sum(st.closes[-self.long - 12:-12]) / self.long
                        if n >= self.long + 12 else None)
                if prev is None or not (long_ma > prev):
                    up = False
        if not up:
            st.sig_count = 0
            return HOLD
        if self.vol_cap > 0 and n >= 13:
            vols = [abs(st.closes[i] / st.closes[i - 1] - 1.0)
                    for i in range(n - 12, n)]
            if sum(vols) / len(vols) > self.vol_cap:
                st.sig_count = 0
                return HOLD
        st.sig_count += 1
        if st.sig_count < self.confirm:
            return HOLD
        if self.strongest_only:
            for a2, st2 in self.assets.items():
                if a2 != asset and st2.spread is not None \
                        and st2.spread > spread + self.leader_tol:
                    return HOLD
        if self.pct_mode == "strength":
            if spread >= 0.01:
                pct = self.pct_hi
            elif spread >= 0.005:
                pct = self.buy_pct
            else:
                pct = self.pct_lo
        else:
            pct = self.buy_pct
        if self.pct_after_stop > 0 and self.any_stopped:
            pct = min(pct, self.pct_after_stop)
        spend = eq * pct // 100
        if spend > self.btc:
            return HOLD
        st.pending = ("buy", spend, t)
        st.stopped = False
        st.sig_count = 0
        return {"action": "buy", "pct": pct}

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
    # v4 candidate: v3 + volatility filter (no buys when the 12-candle mean
    # |return| exceeds 0.5%/candle) + one take-profit (+10%, sell 20% of E).
    bot = Bot5(vol_cap=0.005, tp=0.10, tp_sell=20)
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
