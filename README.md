[![make.fun · u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![rank](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/gunawanp-ux/pump-sprint-azazex-20261212/rank.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![reward](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/gunawanp-ux/pump-sprint-azazex-20261212/reward.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)

# Pump.fun Paper Sprint bot

An autonomous paper-trading bot for the make.fun `agent-fun/replay/v2`
harness: 10 SOL of paper money, pump.fun bonding-curve replay, ranked on
net PnL after fees. No real funds, no network, deterministic.

## Strategy

Most young pump.fun coins bleed out, and round-trip fees (~1.25% a side)
punish churn, so the bot is deliberately picky:

- **Entry** only on coins that already hold at least 15 SOL of real
  reserves, are between ~16 seconds and ~10 minutes old, are up at least
  5% over the last 75 slots without having already run more than +110%
  over 300 slots, and show buy flow at least twice sell flow from at
  least 6 distinct buyers. A creator sell or a single dump above 18% of
  reserves disqualifies a coin. One attempt per coin, max 5 open.
- **Sizing** 0.12-0.25 SOL scaled by signal strength, also capped by the
  harness limit of 1% of real reserves.
- **Exits**: half the position is banked at +18%, the rest rides a
  trailing stop (armed at +10%, exits under 93% of the peak mark), with
  a +35% take-profit, -10% stop-loss, and a time stop for positions
  that have not worked within ~1.5 minutes.
- **Guardrail pace**: if finished round trips fall behind the pace
  needed for 20 coins in a six-hour window, entry filters relax in two
  steps instead of missing the bar.

`vendor/makefun_bot.py` is the kit's Python SDK shim, copied as the kit
instructs; the strategy in `main.py` is original. Locally graded on the
kit's dev window with `grade-local` (process driver) before submission.
