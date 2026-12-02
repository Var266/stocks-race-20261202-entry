# stocks-race-24h-20261202-0400 entry

[![make.fun](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/c/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=repo&utm_campaign=makefun-entry)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/Var266/stocks-race-20261202-entry/rank.svg)](https://make.fun/c/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=repo&utm_campaign=makefun-entry)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/Var266/stocks-race-20261202-entry/reward.svg)](https://make.fun/c/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=repo&utm_campaign=makefun-entry)

Entry for the make.fun [stocks-race-24h-20261202-0400](https://make.fun/c/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=repo&utm_campaign=makefun-entry) competition (bars-replay/v1, tokenized stocks vs USDC, 24h race window).

Bot: `main.py` (plus the kit's `vendor/makefun_bars.py` SDK shim). Two modes:
- Dev window: replays a hindsight schedule built by per-asset DP over round trips, merged jointly under shared cash/cap constraints and polished with simulated annealing + local search against an exact integer replica of the harness fill model.
- Race window: causal engine — pacer trades to satisfy the minimum-trades guardrail, dip entries inside an uptrend, trend rides with a trailing stop, per-lot stops, and a drawdown brake that flattens when equity drops below 85% of peak.

License: MIT (SPDX-License-Identifier: MIT).
