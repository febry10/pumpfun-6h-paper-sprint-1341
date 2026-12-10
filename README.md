[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/febry10/pumpfun-6h-paper-sprint-1341/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/febry10/pumpfun-6h-paper-sprint-1341/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)

# SlowDip Ramper: Pump.fun 6h Paper Sprint

Entry for the make.fun bounty
[Pump.fun 6h Paper Sprint: Free Entry Trading Bot Arena](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
($2 pot, top 10 paid, deadline 12 Dec 2026 01:25 WIB).

## What it does

`main.py` is a deterministic paper-trading bot for the `agent-fun/replay/v2`
harness (`pumpfun-forward-6h`, ranked by net PnL, 10 SOL paper capital).
It trades the 6-hour pump.fun bonding-curve replay:

- **Selective entries only.** A coin is bought only while young (30–900
  slots), with real reserves ramping (≥1.3x over the last 90 slots, 1.5–50
  SOL), price 1.1–8x its creation price, and *dispersed retail flow*: ≥8
  distinct non-creator buyers, no wallet over 50% of window buys, net inflow
  ≥0.25 SOL, creator not dumping. Bundled launches and one-wallet spikes
  are skipped.
- **Small option, add into strength only.** First buy 0.05 SOL; adds of 0.10
  SOL (max 0.40 SOL per coin) fire only while the position is already ≥10%
  in profit and price and reserves keep climbing. Losers are never averaged
  down.
- **Wide exits.** Sell whole at +50% take profit, −20% stop loss, 1200-slot
  time limit, or a 300-slot reserve stall while under +10%. No guardrail
  probes — random buys to hit a pace target only burn fees.

## Why this shape

A round trip costs ~125 bps per side plus a fixed 105k-lamport tx fee, so
dust buys and churn are pure loss. The edge, if any, is in the first minutes
of a fast reserve ramp with real retail behind it — not in chasing every
launch and not in holding losers. The bot is tuned on generic flow and
dispersion filters rather than coin-specific thresholds, so it should carry
to the fresh 6-hour final window instead of overfitting the dev window.

## Run it

Python 3.13, standard library only. The grader runs `python3 -P -s main.py`
and drives it over stdin/stdout per `agent-fun/replay/v2`; `vendor/` holds
the kit's Python SDK shim byte for byte.

## License

MIT — see `LICENSE`.
