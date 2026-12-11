---
name: trader-entry
description: >-
  Entry Timer for NSE intraday trades. Watches a stock bar by bar and says the
  moment to get in, using algo-lab's own strategies so the signal matches its
  backtester and live runner: opening-range breakout (15 or 30 minutes, long
  or short, optional level and volume filter), Bollinger Breakout, 9/21 EMA
  cross with trend, ORB, VWAP and Bollinger filters, and ORB 30. Reads live
  1-minute bars from INDmoney. Says waiting and how far, triggered with the
  time and price, exited, expired or not open yet, and writes
  trader/entry.json for /trader-exit. It never places an order. Use when the
  user says "tell me when to get in", "watch Reliance", "has TCS broken out",
  "did it break the opening range", "Bollinger breakout signal", "9/21 cross",
  "entry signal", "time my entry", or after /trader-scanner.
argument-hint: "[symbol] [--strategy orb|bb_break|ema|orb30]"
---

# trader-entry

The Entry Timer answers one question: has the setup triggered yet? It only
counts COMPLETED bars (a 5-minute bar from 09:40 is known at 09:45), the same
rule the backtester uses, so there is no peeking at a candle still forming.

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

## Strategies

| --strategy | entry | from algo-lab |
| --- | --- | --- |
| orb (default) | first 5-minute close above the opening-range high (long) or below its low (short) | agent/core.py |
| bb_break | a TF candle closes beyond the Bollinger band (20, 2); exit on the 50-SMA | strategy/plan.py |
| ema | the 9/21 EMA cross on the TF, with `--trend`, `--orb-filter`, `--vwap`, `--bb`, `--exit`, `--target-r` | strategy/plan.py |
| orb30 | first TF close outside the 09:15-09:44 range | strategy/plan.py |

`--start` / `--cutoff` set the entry window (default 09:20 to 10:00, the
window that tested best for Bollinger Breakout in algo-lab). `--tf` is 5m,
15m (default) or 30m. `--side long|short|both`.

```bash
python3 "${CLAUDE_SKILL_DIR}/algolab.py" entry RELIANCE --strategy orb --live --out trader/entry.json
python3 "${CLAUDE_SKILL_DIR}/algolab.py" entry HDFCBANK --strategy orb --minutes 30 --min-rvol 1.5 --live
python3 "${CLAUDE_SKILL_DIR}/algolab.py" entry TCS --strategy bb_break --tf 15m --start 09:20 --cutoff 10:00 --live
python3 "${CLAUDE_SKILL_DIR}/algolab.py" entry INFY --strategy ema --vwap --bb next --cutoff 14:30 --live
python3 "${CLAUDE_SKILL_DIR}/algolab.py" entry SBIN --strategy orb --date 2026-12-11 --asof 10:05  # replay a morning
```

## What it says

- `not_open`: before 09:15 IST.
- `forming`: the opening range is not complete yet (and when it will be).
- `waiting`: no completed bar has met the rule; the last price and how far
  it is from each trigger, in percent.
- `triggered`: direction (long or short), the bar close time and price, and
  for ORB the range high, low and midpoint (what /trader-exit uses for the stop).
- `exited`: it triggered and the strategy's own exit already came.
- `expired`: past the cutoff with no entry. No trade today.

## Steps

1. Ask which stock and strategy if they were not given (default ORB 15).
2. Run it with `--live --out trader/entry.json`. Report the status in one line.
3. While waiting, re-run it on each new 5-minute close (or set a scheduled
   task every 5 minutes in market hours). Stop at the cutoff.
4. On `triggered`, hand over to /trader-exit straight away: the stop comes
   before any order.

## Rules

- Long and short are both legal intraday (MIS), but trader-risk blocks short
  entries unless `"allow_short_intraday": true` is in the config.
- A triggered price is a bar close. The fill will be at the next price
  available, which can be worse.
- Never call a trigger from a bar that has not closed, or from memory.

## Safety

- Education and tooling, not financial advice. Nothing here predicts prices or promises returns.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
