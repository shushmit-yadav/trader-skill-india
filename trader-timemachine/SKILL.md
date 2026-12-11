---
name: trader-timemachine
description: >-
  Time Machine for NSE intraday setups. Replays a strategy on the stock's own
  1-minute history in algo-lab's database (from Sep 2024) with algo-lab's own
  backtester and real NSE MIS charges, then resamples the trades 10,000 times
  to show the spread of outcomes over 20 trades. Prints trades, win rate, net
  P&L after costs, profit factor, drawdown, how trades ended (stop, target,
  exit signal, square-off), the recent trades and one honest verdict. Works for
  Bollinger Breakout, 9/21 EMA with filters and ORB 30. Use when the user says
  "run the time machine", "backtest this on Reliance", "how did this setup do",
  "what are the odds", "replay this trade", "is this a coin flip", "monte
  carlo", or after /trader-exit writes a plan, before /trader-risk.
argument-hint: "[symbol] [--strategy bb_break|ema|orb30] [--days 250]"
---

# trader-timemachine

Before a rupee is risked, see what this exact rule did on this exact stock,
day after day, after costs. The replay is algo-lab's equity-intraday backtest
(the Backtest page's own engine), so the numbers match what the app shows.

## Setup, once

These skills run on top of [algo-lab](https://github.com/shushmit-yadav/algo-lab): its NIFTY 500
1-minute database (`aitrading_equity`), its strategies, its NSE MIS cost model and its backtester.
On the machine that has algo-lab:

1. `git pull` in algo-lab (it needs the `agent/` package) and `./setup.sh` once.
2. Tell the skills where it is: `export ALGO_LAB_DIR=~/path/to/algo-lab`, or put
   `"algo_lab_dir": "~/path/to/algo-lab"` in `trader/config.json`.
3. Check: `python3 "${CLAUDE_SKILL_DIR}/algolab.py" where`.
4. `--live` reads today's bars from INDmoney with algo-lab's `indmoney_keys.txt`. Without it,
   the database is used (it holds whole days only, saved after 15:31).

`algolab.py` runs `python -m agent ...` inside algo-lab with its own virtual environment and
prints one JSON document. Paths you give (`--out`, `--entry-file`) are relative to the user's
project. If it prints `{"error": ...}`, tell the user that line in plain words; never guess the
data. A database that is down (`./db.sh` not running) shows up as an error, not as "no setups".

## Run it

```bash
python3 "${CLAUDE_SKILL_DIR}/algolab.py" replay RELIANCE --strategy bb_break --tf 15m --start 09:20 --cutoff 10:00
python3 "${CLAUDE_SKILL_DIR}/algolab.py" replay TCS --strategy ema --vwap --bb next --days 120 --trade-value 100000
python3 "${CLAUDE_SKILL_DIR}/algolab.py" replay SBIN --strategy orb30 --target-r 2 --from 2025-01-01 --to 2026-12-11
```

Same strategy flags as /trader-entry (`orb` itself is not in the backtester:
use `orb30`). `--days` trading days back from yesterday (default 250),
`--trade-value` rupees per trade (default 1 lakh), `--sims` and `--horizon`
for the resampling (default 10,000 runs of 20 trades).

## What it shows

- `metrics`: trades, wins, win rate, gross, costs (slippage and charges), net
  P&L, profit factor, payoff ratio, expectancy, max drawdown.
- `exit_reasons`: how many ended at the stop, target, exit signal or 15:00 square-off.
- `simulation`: the chance a 20-trade run ends positive, and its 5th
  percentile, median and 95th percentile.
- `verdict`: too few trades to judge (under 20), no edge after costs, a coin
  flip (profit factor under 1.2), positive but inconsistent, or worth paper
  trading. Say the verdict as it is.

## Steps

1. Take the stock and strategy from trader/plan.json or trader/entry.json, or ask.
2. Run the replay; write it to `trader/replay.json` (`--out`).
3. Report in plain words: trades, win rate, net after costs, the verdict, and
   the 20-trade spread. Costs matter: in algo-lab a RELIANCE Bollinger test was
   +Rs 21,054 gross and -Rs 18,531 net. Always show gross and net together.
4. If the verdict is no edge or a coin flip, say so before the user goes to
   /trader-risk.

## Rules

- Past results on one stock are not a forecast. A replay checks the rule, it
  does not promise the next trade.
- Never trim the date range to make a result look better. Report the range used.

## Safety

- Education and tooling, not financial advice. Nothing here predicts prices or promises returns.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
