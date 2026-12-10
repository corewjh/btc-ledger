# STRATEGY.md — BTC Ledger bot

## What it trades
ETH, SOL and RAY quoted in BTC, on 15-minute candles, starting from 1 BTC of
paper money. It never trades BTC itself (BTC is the cash) and never shorts:
it is either in BTC or long an asset.

## The idea
Over a 3-day window the score is `final BTC × (1 − worst drawdown)`, so a
trade has to earn more than its 0.3% fee and must not give the equity curve a
deep dip. Single-candle momentum (the house baseline) churns: it scored
0.621 on the practice window, losing 38% to fees and whipsaw. This bot does
the opposite: it waits for a confirmed trend, buys once, and then mostly
holds — three trades in the whole practice window.

## Rules (all per asset, all deterministic)
1. **Entry — trend filter.** Keep the closes. Buy 33% of total holdings when
   the 8-candle average of closes is above the 12-candle average by more than
   0.2% **and** the close is above the 24-candle average (the regime
   filter: no buying into a market that is below its 6-hour average).
   A buy is skipped when the bot's own BTC balance cannot cover the spend,
   so a rejected order never leaves the bot believing it holds something.
2. **Exit — trailing stop only.** Once in, the bot holds through normal
   pullbacks. It sells 100% only if the close falls 5% below the highest
   close since entry. There is no moving-average exit: exits on small
   reversals were the main source of churn in backtests.
3. **No rebuy after a stop-out.** After a stop-out the asset is not bought
   again for the rest of the window (288 candles). In a downtrend this caps
   the loss per asset at roughly the 5% stop on a 33% position, instead of
   bleeding on repeated buy-the-bounce cycles.
4. **Global brake.** If total equity falls 5% below its running peak, sell
   everything and stop buying until equity recovers to within 2.5% of the
   peak. (It never triggered in backtests; it is insurance for a fast crash.)
5. **Ledger.** The bot tracks its own BTC balance, positions and pending
   fills from the lines it sees: an order decided on a line fills at the
   open of that asset's next candle, exactly as the house engine does. All
   prices are exact integers; moving averages are integer sums divided by
   small integers. No clock, no randomness, no network — two runs give the
   same decisions.

## Backtest (practice window Dec 1–4, 2026, 288 steps, exact replica of the
house engine, cross-checked against `grade-local` to the pBTC)
- This bot: **score 1.068240 BTC** (final 1.089452, worst drawdown 1.95%,
  3 trades).
- Buy-and-hold 33% of each asset: 1.054376 (final 1.080864, drawdown 2.45%).
- House momentum baseline: 0.620892 (final 0.787967, drawdown 21.20%,
  440 trades).
- Hold (no trades): 1.000000 — but an entry with no trade takes no prize.

## Robustness (same parameters, no refitting)
- First half of the practice window (flat, assets +0.06% / −0.88% /
  +0.39%): 0.9877 — the cost of trading in a flat market is ~1.2%
  (fees plus a 1.2% drawdown).
- Second half (rally, assets +8–9%): 1.0570.
- Time-reversed window (synthetic sustained downtrend, assets −7–10%):
  0.9192 — the stop and the no-rebuy rule cap the damage; the same
  parameters without them scored 0.8875–0.9016 there.
- Parameters were chosen from a grid of ~3,000 combinations, then picked by
  the best worst-case across the three regimes, not by the best practice
  score alone. The full-window score is flat across the neighbouring
  parameter values (stop 5% vs 8%, cooldown 48 vs 96 vs 288 all give
  1.068240), so the result does not hinge on one tuned number.

## What it does not do
- No leverage, no shorting, no martingale, no averaging down.
- It does not try to predict the final window (Dec 11–14); it reacts to
  the candles it is sent, so it works in either direction and stays in BTC
  when no asset trends up.
