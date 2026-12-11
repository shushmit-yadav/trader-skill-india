---
name: trader-exit
description: >-
  Exit Planner for NSE intraday trades. Sets the stop and the target before you
  enter, and the size that keeps the loss at the stop inside your max loss.
  Reads trader/entry.json (or an entry you give), puts the stop at the opening
  range's far side or midpoint, a percent, an ATR multiple or your price,
  rounds it on NSE's tiered tick (away from the entry), sets the target at 2R
  (or 1R, 3R, your price), sizes whole shares by max loss and a position cap,
  shows the net loss and gain after NSE MIS charges, and writes trader/plan.json
  and two proposed MIS orders (entry and SL-M stop) to trader/orders.json.
  Refuses a stop on the wrong side or too tight to survive. Use when the user
  says "where's my stop", "set my stop and target", "plan the exit", "how many
  shares", "what's my risk", "risk reward", "stop loss for Reliance", or right
  after /trader-entry triggers.
argument-hint: "[--stop range|mid|pct|atr|price] [--target-r 2] [--max-loss 1000]"
---

# trader-exit

The Exit Planner decides how the trade ends before it starts: where you are
wrong (the stop), where you take profit (the target), how many shares, and the
time you are flat by. A trade without a stop never reaches /trader-risk.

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

## Plan it

```bash
python3 "${CLAUDE_SKILL_DIR}/algolab.py" plan --entry-file trader/entry.json --stop mid --target-r 2 \
    --max-loss 1000 --trade-value 100000 --out trader/plan.json
python3 "${CLAUDE_SKILL_DIR}/algolab.py" plan --symbol TCS --entry 3250 --direction long --stop pct --stop-pct 0.8
python3 "${CLAUDE_SKILL_DIR}/algolab.py" plan --entry-file trader/entry.json --stop atr --atr-mult 1.5
python3 "${CLAUDE_SKILL_DIR}/orders.py"            # trader/plan.json -> trader/orders.json
```

| --stop | where |
| --- | --- |
| range (default) | the opening range's far side: its low for a long, its high for a short |
| mid | the range midpoint (tighter) |
| pct | `--stop-pct` percent from the entry |
| atr | `--atr-mult` x ATR(14) of 5-minute bars up to the entry |
| price | `--stop-price` |

Stops round away from the entry and targets toward it, on NSE's tick for that
price (Rs 0.01 below 250, 0.05 to 1,000, 0.10 to 5,000, 0.50 to 10,000, 1 to
20,000, 5 above). Size: the fewest of `max-loss / risk per share` and
`trade-value / entry`, whole shares; `sized_by` says which decided.
`net_at_stop` and `net_at_target` include brokerage, STT, exchange, SEBI,
stamp, GST and slippage, so the real loss at the stop is a little over
`max_loss`. Square-off defaults to 15:00 IST (as in every algo-lab backtest;
brokers auto-square MIS at about 15:15 to 15:20).

It refuses, and says why: a stop at or past the entry, a target on the wrong
side, a stop under 0.1% away (noise and the spread would hit it), or a max loss
too small for even one share. A refusal is an answer, not something to work
around with a smaller stop.

## The orders

`orders.py` writes two proposals, nothing placed:
1. the entry: MIS, market (or `--limit` at the plan's entry), with the stop and
   target on it so trader-risk can check max loss and reward:risk;
2. the stop: an SL-M the other way at the stop price, `"intent": "exit"`, to place
   right after the entry fills. NSE brokers have no bracket order for stocks.

Then set the target and "flat by" alerts with /trader-alerts
(`alerts.py add --symbol S --above TARGET` for a long), and run /trader-risk.

## Steps

1. Read trader/entry.json. If it is not `triggered`, say there is nothing to plan.
2. Ask the max loss per trade in rupees if the config has none (`max_loss_per_trade`).
3. Run the plan; show entry, stop, target, R:R, shares, max loss, net at stop and at target.
4. Offer /trader-timemachine to see how this setup did on the stock's own history.
5. On the user's go, run `orders.py`, then /trader-risk, then /trader-broker.

## Safety

- Education and tooling, not financial advice. Nothing here predicts prices or promises returns.
- Paper trading by default (`"paper": true`). Going live is the user's own decision, in their own config.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
