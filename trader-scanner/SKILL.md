---
name: trader-scanner
description: >-
  Chart Scanner for NSE intraday trading. Scans the NIFTY 500 for setups from
  algo-lab's 1-minute database: a pre-market scan of the last close (20-day
  closing-high breakout or breakdown, near the 20-day high, NR7 squeeze,
  inside day, volume at least 2x its average, with a liquidity floor in rupees
  crore) and an intraday opening-range breakout scan (15 or 30 minutes, long
  and short, on 5-minute closes, live from INDmoney). Writes
  trader/watchlist.json for /trader-news and /trader-entry. Use when the user
  says "scan the market", "scan Nifty 500", "find me intraday setups", "what is
  breaking out today", "opening range breakouts", "ORB scan", "pre-market
  scan", "NR7 stocks", "build my watchlist", "what should I trade today", or
  at the start of an NSE trading day.
argument-hint: "[premarket | orb] [--symbols A,B]"
---

# trader-scanner

The scanner finds stocks worth watching today. It does not say buy: it hands a
short list to /trader-entry, which waits for the entry, and /trader-exit,
which sets the stop before anything is risked.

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

## The two scans

```bash
python3 "${CLAUDE_SKILL_DIR}/algolab.py" scan premarket --out trader/watchlist.json
python3 "${CLAUDE_SKILL_DIR}/algolab.py" scan premarket --setups breakout_20d,nr7 --min-turnover-cr 25
python3 "${CLAUDE_SKILL_DIR}/algolab.py" scan orb --live --out trader/watchlist.json
python3 "${CLAUDE_SKILL_DIR}/algolab.py" scan orb --live --minutes 30 --side long
python3 "${CLAUDE_SKILL_DIR}/algolab.py" scan orb --date 2026-12-11 --asof 09:50   # a past morning
```

**Pre-market** (before 09:15 IST, or any time) looks at the last complete
session before `--date` (default today):

| setup | means |
| --- | --- |
| breakout_20d | closed above its highest close of the 20 days before |
| near_high_20d | closed within 1% of that high |
| breakdown_20d | closed below its lowest close of the 20 days before (a short idea) |
| nr7 | the narrowest high-low range of the last 7 days |
| inside_day | high and low inside the day before's |
| high_volume | volume at least 2x the 20-day average |

Stocks whose 20-day average turnover is under `--min-turnover-cr` (default
Rs 10 crore a day) are dropped as too thin to day-trade. Each row has the close,
the day's change, the 20-day high and low, ATR(14), relative volume and
turnover. More setups at once rank higher.

**ORB** (after 09:30 IST for a 15-minute range): which stocks have had a
5-minute bar CLOSE outside their opening range, the time and price, and the
closest ones still waiting. With `--live` it reads today's bars from INDmoney
for every stock asked (about 100 calls for the NIFTY 500, 20 to 30 seconds), so
pass `--symbols` with the pre-market list when you can.

## Steps

1. Before the open: run the pre-market scan, show the top 10 in a table
   (symbol, setups, close, ATR, rvol, turnover). Say which day it read.
2. Offer /trader-news on the list (results, board meetings, corporate actions
   can explain or kill a setup).
3. After 09:30: run the ORB scan on the list (`--symbols`), report what
   triggered and when, and hand the chosen stock to /trader-entry.
4. Write the result to `trader/watchlist.json` (`--out`).

## Rules

- Times are IST. NSE trades 09:15 to 15:30; `/trader-alerts` knows the
  holidays (`alerts.py clock --market IN`). On a holiday, say so instead of
  scanning stale bars as "today".
- A scan is a list of candidates, not a signal. Never present it as a buy list.
- The database holds whole days only. A pre-market scan on a day the download
  has not reached reads an older close: the JSON's `day` says which, so say it.
- Stocks listed after 2 Sep 2024 have less history; under 21 sessions they are
  skipped.

## Safety

- Education and tooling, not financial advice. Nothing here predicts prices or promises returns.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
