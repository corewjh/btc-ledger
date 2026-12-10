# STRATEGY.md — BTC Ledger bot, v4 candidate

## What it trades
ETH, SOL and RAY quoted in BTC, on 15-minute candles, starting from 1 BTC
of paper money. Never trades BTC itself (BTC is the cash), never shorts:
either in BTC or long an asset.

## The idea
Over a 3-day window the score is `final BTC × (1 − worst drawdown)`, so a
trade has to earn more than its 0.3% fee and must not give the equity curve
a deep dip. This bot waits for a confirmed trend, buys once, and mostly
holds. v4 adds two filters to v3 (which scored 1.068240 on the practice
window):

1. **Volatility filter.** No buy when the mean absolute 1-candle return
   over the last 12 closes exceeds 0.5% per candle. Whipsaw bounces in a
   falling market come with high volatility; the filter blocked the
   losing bounce-buys in the reversed practice window without blocking any
   of the three winning buys in the real practice window.
2. **One take-profit.** When a position is up 10% from its entry, sell
   20% of total holdings (about 60% of a 33% position) once, and let the
   rest ride with the trailing stop. In the practice rally this locked in
   gains before a pullback.

## Rules (all per asset, all deterministic)
1. **Entry.** Buy 33% of total holdings when the 8-candle average of
   closes is above the 12-candle average by more than 0.2% **and** the
   close is above the 24-candle average (regime filter), **and** the
   volatility filter passes. A buy is skipped when the bot's own BTC
   balance cannot cover the spend.
2. **Exit — trailing stop only.** Sell 100% only if the close falls 5%
   below the highest close since entry. No moving-average exit.
3. **No rebuy after a stop-out** for the rest of the window (288 candles).
4. **Global brake.** If total equity falls 5% below its running peak, sell
   everything and stop buying until equity recovers to within 2.5% of the
   peak. (Never triggered in backtests; insurance for a fast crash.)
5. **Ledger.** The bot tracks its own BTC balance, positions and pending
   fills from the lines it sees: an order decided on a line fills at the
   open of that asset's next candle, exactly as the house engine does. All
   prices are exact integers. No clock, no randomness, no network.

## Backtest (practice window Dec 1–4, 2026, 288 steps, exact replica of
the house engine, cross-checked against `grade-local` to the pBTC)
- This bot (v4): **score 1.0705** (final 1.0882, worst drawdown 1.62%,
  4 trades).
- v3 (submitted): 1.0682 (final 1.0895, drawdown 1.95%, 3 trades).
- Buy-and-hold 33% of each asset: 1.0544.
- House momentum baseline: 0.6209. Hold (no trades): 1.0000.

## Robustness (same parameters, no refitting)
- First half, flat: 0.9877. Second half, rally: 1.0618.
- Time-reversed window (sustained downtrend): 0.9499 (v3: 0.9192).
- Reversed second half (crash): 0.9525 (v3: 0.9163).
- Detrended chop window: 0.9992. Detrended −10% crash window: 0.9763.
- Worst case across all seven windows: 0.9499 (v3: 0.9163).
- The bot trades at least once in every window tested.

## What it does not do
- No leverage, no shorting, no martingale, no averaging down.
- It does not try to predict the final window (Dec 11–14); it reacts to
  the candles it is sent, so it works in either direction and stays in BTC
  when no asset trends up.
