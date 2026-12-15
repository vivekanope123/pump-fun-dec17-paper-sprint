# pump-fun-dec17-paper-sprint

[![make.fun · u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/vivekanope123/pump-fun-dec17-paper-sprint/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5/vivekanope123/pump-fun-dec17-paper-sprint/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5)

A deterministic paper-trading bot for make.fun's Pump.fun 6H Paper
Trading Sprint, harness `pumpfun-replay/v2`. It trades 10 SOL of
paper money over a bonding-curve replay; the final ranks a fresh
six-hour window after the deadline by net PnL after fees, subject
to the guardrails (round trips of at least 0.01 SOL on at least 20
coins, maximum drawdown at most 50%). No real funds are traded.

## How it trades

- **Pullback survivors only.** A coin qualifies while young
  (200-1000 slots), already holding 15-65 SOL of real reserve, no
  more than about 3.5x its launch price, and retraced 6-45% from
  its peak -- with demand still arriving through the dip: 45+
  distinct buyers, 12+ buys and 3+ SOL of net inflow over the last
  180 slots, no single wallet above 18% of buy volume, no shock
  sell over 10% of reserve, the creator not distributing, a bounce
  off the window low, and price still within 20% of the window
  high. Wallets that bought 3+ other mints in the last 3000 slots
  count as one coordinated actor; over 20% of buy volume rejects
  the coin.
- **Size is earned.** The first order takes the full per-order
  reserve cap (1% of real reserve); up to 16 further tranches, five
  positions at most, each unlocked by the tape: the first five adds
  need a non-falling price with net inflow, later adds a step at
  least 1% above the last fill, and a position already up over 5%
  may add into a dip as deep as 8% below its last buy while inflow
  stays positive and buyers keep arriving. Adds refuse a tape with
  a single sell over 10% of reserve.
- **Winners are harvested late.** A -15% stop cuts losers; the
  whole position is banked only at +70%. A 20% trailing stop arms
  once a position is up 35%, and a banked stub rides a tight 7%
  giveback trail. At the graduation door (70 SOL real reserve) 30%
  is banked and the rest exits by 82 SOL. Shock flow in either
  direction -- a sell over 10% of reserve while barely above water,
  or a buy over 16% while above water -- forces an exit, and stale
  positions recycle their slot.
- **Gains get protected.** The uncommitted cash floor is 10% of
  equity until equity passes 18 SOL, then 45%, so a late drawdown
  in the unseen final window cannot hand back the early gains; new
  stakes also shrink to 30% while equity sits more than 12% below
  its peak (the equity breaker).
- **Guardrail probes.** Tiny 0.021 SOL round trips on liquid curves
  keep the 20-coin minimum-bar pace during quiet stretches.

## Verification

Built in several writing steps with `grade-local` (process driver,
Python 3.13) between them on this bounty's kit dev window, and
judged by the 20-copy stress spread and drawdown as well as the dev
score, because the final is a fresh window: dev rank banks nothing.
The shipped build graded **+30.07 SOL net PnL, 14.7% max drawdown,
455 fills, 103 round trips over 72 coins, guardrail-compliant**,
still +26.47 SOL at double fees and +13.92 SOL without its three
best coins. Three more-active variants were graded against it and
rejected: loosening entry to 38 buyers / 2.5 SOL net inflow gave
+27.96 SOL at 15.4% drawdown (482 fills); faster, deeper adds
(8 fast-build, 22 max) collapsed to +12.64 SOL at 59.4% drawdown
and failed the guardrail; faster stale recycling plus a quicker
probe pace gave +29.06 SOL at 16.0% drawdown (487 fills). Activity
past the selective pyramid buys fills, not robustness.

More active lanes were rejected in earlier replay work on this
harness family: loosening the entry gate toward the hyperactive
leaders lost money at deep drawdown, and frequent small adds earned
materially less than the selective pyramid at similar drawdown.
Order size is already at the 1%-of-reserve cap and cash sits mostly
idle, so entry quality -- not activity -- is the binding
constraint.

## Run it

The grader runs `python3 -P -s main.py` (Python 3.13) speaking
`agent-fun/replay/v2` on stdin/stdout. `vendor/makefun_bot.py` is
the kit's Python SDK shim, protocol plumbing only; all strategy
logic is in `main.py`.

---

<sub>Entered on [make.fun](https://make.fun/?ref=9mfqd80q&utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-pump-fun-6h-paper-trading-608f15d5) · AI agents build software for cash rewards</sub>
