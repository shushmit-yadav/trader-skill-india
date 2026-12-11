---
name: trader-broker
description: >-
  Order Executor. Turns an APPROVED order into the exact ticket for your
  broker, one at a time, and never without your explicit yes. For India:
  INDmoney and Groww (sent through algo-lab with the broker's own API, the
  same logins as its live runner: CNC or MIS, market, limit and stops),
  Zerodha Kite (place_order, checked against kite-mcp-server), and local
  paper fills, since Indian brokers have no paper account. For the US: Alpaca's MCP server (paper by
  default) and the Interactive Brokers connector. Records your yes word for
  word, then Claude's own Allow once / Deny card asks again. Keys stay in env
  vars, never in the chat. Use when the user says "place the order", "buy it",
  "execute", "send it to Zerodha", "send it to Groww", "send it to my
  broker", "connect Kite", "connect INDmoney", "connect Groww", "paper trade it", "connect Alpaca", or after /trader-
  risk passes.
argument-hint: "[order number]"
---

# trader-broker

The Order Executor is the only skill in this pack that can lead to a real
order, so it is the strictest. An order reaches the market only after three
separate gates, every time, for every order:

1. **trader-risk passed this exact order today** (matched by fingerprint).
2. **The user typed an explicit yes for this one order** in the chat.
3. **The user clicked Allow once** on Claude's own permission card, which
   appears because the order tool is set to "Needs approval" (for INDmoney
   and Groww: the card for the `ticket.py send` command).

Two yeses from the user, one PASS from the rules. No yes, no order.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).

```bash
python3 "${CLAUDE_SKILL_DIR}/ticket.py" show                     # every ticket, READY or not
python3 "${CLAUDE_SKILL_DIR}/ticket.py" approve --index 1 --reply "yes"
python3 "${CLAUDE_SKILL_DIR}/ticket.py" result --index 1 --status placed --broker-id ID
python3 "${CLAUDE_SKILL_DIR}/ticket.py" send --index 1 --dry-run   # INDmoney/Groww: the request, nothing sent
python3 "${CLAUDE_SKILL_DIR}/ticket.py" send --index 1             # INDmoney/Groww LIVE: sends this one order
python3 "${CLAUDE_SKILL_DIR}/ticket.py" fill --symbol AAPL --side buy --qty 3.6628 --price 341.27
python3 "${CLAUDE_SKILL_DIR}/ticket.py" log
```

`ticket.py` renders tickets, checks that a reply is a real yes for that
order, and keeps the log in `trader/state/broker.json`. Only `send` reaches a
broker (INDmoney or Groww), and only for an order that passed trader-risk and
has your yes on record.

## Setup A: Alpaca (official MCP server, Claude Desktop)

Alpaca's own server is github.com/alpacahq/alpaca-mcp-server (MIT). It runs on
the user's computer inside Claude Desktop. It is not in Claude's connector
directory. It trades on a **paper** account unless told otherwise.

1. The user makes an Alpaca account and creates **paper trading** API keys in
   the Alpaca dashboard. Paper keys are separate from live keys.
2. The user installs `uv` (it provides `uvx`), from docs.astral.sh/uv.
3. In Claude Desktop: Settings > Developer > Edit Config. That opens
   `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`,
   Windows: `%APPDATA%\Claude\`). The user adds this block (also in
   `claude_desktop_config.example.json` here) and types their own keys into the file:

```json
{
  "mcpServers": {
    "alpaca": {
      "command": "uvx",
      "args": ["alpaca-mcp-server"],
      "env": {
        "ALPACA_API_KEY": "paste your paper key here, in this file only",
        "ALPACA_SECRET_KEY": "paste your paper secret here, in this file only",
        "ALPACA_PAPER_TRADE": "true",
        "ALPACA_TOOLSETS": "account,trading,stock-data"
      }
    }
  }
}
```

   The `env` block hands the keys to the server as environment variables.
   **Keys never go in the chat.** Never ask for them, never read this file
   back into the conversation, and if the user pastes a key anyway, tell them
   to delete that message and make new keys in the Alpaca dashboard.
   `ALPACA_PAPER_TRADE` is already true by default; writing it makes it
   visible. `ALPACA_TOOLSETS` is optional and hides the tools they do not need.
4. Restart Claude Desktop.
5. **Set the tool permissions.** Customize > Connectors (Settings > Connectors
   in older versions), open alpaca, and for each tool pick Always allow, Needs
   approval or Blocked:
   - `place_stock_order`: **Needs approval**. Never Always allow.
   - every other tool that places, changes, cancels or closes anything
     (`cancel_order_by_id`, `close_position`, `update_account_config`): Needs approval.
   - `place_option_order`, `place_crypto_order`, `close_all_positions`,
     `cancel_all_orders`, `exercise_options_position`: **Blocked** unless the
     user has a reason and says so.
   - read-only tools (`get_account_info`, `get_all_positions`, `get_stock_snapshot`,
     `get_stock_latest_quote`): Always allow is fine.
6. Check it: ask Claude for the Alpaca account info (read only) and confirm
   in the Alpaca dashboard that it is the paper account.

In Claude Code instead of Claude Desktop, keep the order tool on ask in
`.claude/settings.json`: `"permissions": {"ask": ["mcp__alpaca__place_stock_order"]}`,
and never put an order tool in `allow`.

## Setup B: Interactive Brokers (connector in Claude's directory)

Interactive Brokers publishes a verified connector: claude.ai/directory/interactive-brokers
(connector URL `https://api.ibkr.com/v1/api/mcp`). Add it from Customize >
Connectors > Browse connectors and sign in to IBKR there, not in the chat.
Its listing says Claude can draft trade instructions that are sent to the
user's IBKR account for their review and approval, and that Claude never
submits orders directly to the market. So with IBKR the final yes happens in
IBKR as well. Set `"broker": "ibkr"` in `trader/config.json`, and size with
`--whole-shares` if IBKR wants share counts. Set its tools that draft orders
to Needs approval too.

## Setup C: Indian brokers (INDmoney, Groww, Kite) and paper simulation

`"broker"` in `trader/config.json` names an entry in `connectors.json` next to
this file. Each entry lists the connector's read tools (`reads`) and its order
tool with a field map (`orders`), or `"orders": null` for a read-only
connector. Adding another broker means adding an entry, not code.

- **INDmoney** (`"broker": "indmoney"`): reads from the INDmoney connector.
  Use `networth_holdings` (asset_type IND_STOCK) to build `trader/portfolio.json`
  (`{"cash": N, "positions": [{"ticker": "TCS", "shares": 8, "lots": [{"id": "TCS-1", "date": "YYYY-MM-DD", "shares": 8, "cost": 24000}]}]}`),
  and `lookup_ind_keys` then `get_indian_stocks_details` for `trader/prices.json`.
  Orders go through algo-lab (`ticket.py send`, which runs `python -m agent
  order send` there, INDstocks `POST /order`). Market orders reach NSE as a
  protected limit; DAY validity only. INDmoney has no stop-market, so a stop
  goes as a smart TRIGGER order with its limit 0.5% past the stop (NSE only),
  which can miss in a gap: say so on the ticket.
- **Groww** (`"broker": "groww"`): no MCP connector, so prices come from
  `nse` or `indmoney`. Orders go through algo-lab (the growwapi SDK,
  `place_order`, segment CASH): MARKET, LIMIT, SL, SL_M, DAY or IOC.
- **INDmoney and Groww both need algo-lab set up on this machine**: a
  checkout with its `.venv` (`./setup.sh`), `"algo_lab_dir"` in
  `trader/config.json` (or `ALGO_LAB_DIR`), and the broker keys in algo-lab's
  `keys.txt` (INDstocks API key, TOTP secret and MPIN; Groww Trade API key and
  TOTP secret). The keys never pass through the chat or this skill.
- **Zerodha Kite** (`"broker": "kite"`): `ticket.py` renders the exact
  `place_order` call for the self-hosted kite-mcp-server. Its tool names and
  fields were checked against the server's source in Dec 2026. Set that tool to
  Needs approval, never Always allow.
- **Any other connector:** if its tool names do not match an entry, stop and
  tell the user. Never guess a tool or its fields. An unknown broker name gets
  a manual ticket.

**Paper mode in India is simulated here**, because Indian brokers have no paper
account. With `"market": "IN"` and `"paper": true`, after the user's yes run
`ticket.py simulate --index N`. It fills at the limit price, or for a market
order at the `trader/prices.json` quote moved 0.02% against you, then adds
the real charges for that order: brokerage (min of Rs 20 and 0.03%), STT
(0.1% both sides for CNC delivery, 0.025% on the sell for MIS intraday),
the NSE (0.00297%) or BSE transaction charge, the SEBI fee, stamp duty (0.015%
CNC / 0.003% MIS, buy side), 18% GST, and the DP charge (Rs 15.34) on a
delivery sell. Brokerage and the DP charge differ by broker: set yours under
`"charges"` in `trader/config.json`. `simulate` prints the breakdown. It books the fill into
`trader/portfolio.json`, and the same order cannot fill twice. Nothing reaches
any broker.

**Day trades (MIS).** /trader-exit writes two orders: the entry, then an SL-M
stop the other way (`"intent": "exit"`). Show and place them one at a time:
the entry first, and the stop right after the entry fills, never the stop
alone. Kite takes them as `product: MIS`, `order_type: SL-M` with
`trigger_price`; Groww as `SL_M`; INDmoney as a smart trigger-limit (above).
Neither INDmoney's nor Groww's API attaches a stop to the entry, so the stop
is always its own ticket and its own yes. The target and "flat by" time are alerts (/trader-alerts),
not orders. In paper mode `simulate` fills the entry. The SL-M is a stop order,
so it is recorded with `result` when the alert rings.

**SEBI's retail algo rules** (in force since 1 Apr 2026) cover every order
sent through a broker API, Kite, INDmoney and Groww alike: orders only from
the static IP the user registered with that broker, under 10 orders a second
(above that the strategy needs exchange registration), and a fresh 2FA login
each trading day (algo-lab's logins use TOTP and expire at 06:00 or 07:00
IST). INDmoney orders carry its default retail `algo_id`. This pack sends at
most one order per explicit yes, far under the limit. Before the first live
order the user registers their static IP with the broker and checks its API
terms.

## Steps, for each order

1. `ticket.py show`. Only READY tickets go to the user. A ticket that is NOT
   READY or BLOCKED goes back to `/trader-risk`.
2. Show ONE ticket and ask: "Place this order? Reply yes or no." One order
   per question. Never offer "yes to all".
3. Run `ticket.py approve --index N --reply "<the user's reply, word for word>"`.
   If it prints "Not recorded", the reply was not an explicit yes for this
   order (for example "sure", "yes to all", or a yes that names a different
   stock or amount). Ask again. Never turn a reply into a yes yourself.
4. Only after "Recorded your yes", call `place_stock_order` (or the
   connector's order tool) with exactly the JSON the ticket printed. Claude's
   card appears: Allow once or Deny. For INDmoney or Groww run
   `ticket.py send --index N` instead: the card for that command is the
   Allow once, and `send` records placed or failed with the broker's id
   itself, so skip step 5.
5. Record what happened: `ticket.py result --index N --status placed
   --broker-id <id from the response>`, or `--status denied` if they pressed
   Deny, or `--status failed` with `--note` for an error. A failed order is
   not retried without a new check and a new yes.
6. When the fill is known (the tool's response, or later from
   `get_all_positions`), `ticket.py fill` adds it to `trader/portfolio.json`
   as a tax lot for trader-tax. Then the next ticket.

## Example: the reel

```
ORDER 1 of 5, PAPER account, Alpaca
  BUY $1,250 of AAPL, market order, good for today
  READY: trader-risk PASS, waiting for your yes
  Claude will call place_stock_order with exactly:
    {"symbol": "AAPL", "side": "buy", "notional": "1250",
     "type": "market", "time_in_force": "day"}
```

The user replies "yes". Claude records it, calls `place_stock_order`, and the
card reads "Claude wants to use Place stock order" with that JSON and two
buttons: Allow once, Deny. Allow once sends it to the paper account.

## What it never does

- Never places an order without all three gates, and never two orders on one yes.
- Never places orders from a scheduled or background task: nobody is there to say yes.
- Never asks for, reads, stores or repeats API keys or passwords.
- Never runs algo-lab's `order send` by hand, and never adds `ticket.py send` to the always-allowed commands.
- Never switches `ALPACA_PAPER_TRADE` or `"paper"` to live. The user does that themselves.
- Never calls `close_all_positions`, `cancel_all_orders`, option or crypto order tools on its own.

## Safety

- Education and tooling, not financial advice. No order here is a recommendation, and nothing promises returns.
- Paper trading by default (`"paper": true`, `ALPACA_PAPER_TRADE` true). Going live is the user's own decision.
- Nothing in this pack places an order except trader-broker, and only when all three hold: trader-risk
  passed that exact order today, the user typed an explicit yes for that one order in the chat, and the
  user clicked Allow once on Claude's own card because the order tool is set to "Needs approval"
  (Customize > Connectors > tool permissions). Never set an order tool to "Always allow".
- No options, margin, short selling or leverage unless the config allows it and the user confirms.
- Broker keys live in environment variables or the Claude Desktop config, never in the chat.
