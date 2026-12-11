# The Trader skill for India

15 Claude skills for investing and day trading on NSE and BSE: scan and time intraday setups, plan every stop, size every trade in rupees, watch the news and results, track your capital gains, and never place an order without your yes.

Built for Indian investors first: rupees, whole shares, NSE/BSE order types
(CNC, MIS, market, limit, SL, SL-M), the NSE clock in IST, Indian
capital-gains tax, and connectors for Zerodha Kite, INDmoney and NSE market
data. The same tools still work for US stocks, and two skills (copycat and
pelosi) read US filings only.

Free, MIT, no signup. The tools are plain Python with nothing to pip install.
Indian news and results use your own IndianAPI key; US data comes from SEC
EDGAR, the House Clerk and news feeds.

And no trade goes through until you say yes. Nothing in this pack can place an
order on its own. Paper trading is the default.

## Install

Paste this into Claude:

```
https://github.com/shushmit-yadav/trader-skill-india

install skill
```

Or as a plugin, in Claude Code:

```
/plugin marketplace add shushmit-yadav/trader-skill-india
/plugin install trader-skill-india@trader-skill-india
```

Claude Code namespaces plugin skills, so installed as a plugin they show up as
`/trader-skill-india:trader-copycat` and so on. Copy the folders instead if you want
plain `/trader-copycat`:

```bash
git clone https://github.com/shushmit-yadav/trader-skill-india.git
cp -r trader-skill-india/trader-* ~/.claude/skills/
```

Project-local instead of global: copy the same folders into your repo's
`.claude/skills/`. No Claude Code at all? Paste any single `SKILL.md` at the
top of a chat and it runs as a mode. You lose the Python tools, but the method
works.

The tools need Python 3.8 or newer. Nothing to pip install. SEC asks every
script to identify itself: put your name and email in `trader/config.json`
(`"sec_user_agent": "Your Name you@example.com"`) or in the `SEC_USER_AGENT`
environment variable.

## India mode (NSE/BSE)

Start from `trader-budget/config.india.example.json` (`"market": "IN"`). Budget,
risk and broker then work in rupees and whole shares, with NSE/BSE order types
(CNC delivery, market/limit/SL/SL-M). Brokers are listed in
`trader-broker/connectors.json`: INDmoney and Groww place orders through
[algo-lab](https://github.com/shushmit-yadav/algo-lab) with each broker's own API
(`ticket.py send`, the same logins as algo-lab's live runner), Zerodha Kite through
its MCP server, and others can be added there. Paper trading is the default and is
simulated locally, because Indian brokers have no paper account. Shareholding,
insider trades and F&O are not built for India yet. `trader-alerts` already knows the
NSE clock (`alerts.py clock --market IN`; `alerts.py holidays --refresh` loads NSE's list for a new year) and can ring on prices your connector wrote
(`--source file`). With an IndianAPI key in `INDIANAPI_KEY`, `trader-news` watches Indian
headlines and corporate actions (`news.py --market IN`) and `trader-analyst` reads quarterly
results into the screener (`india.py TCS --metrics trader/metrics.json`). `trader-rebalance` and
`trader-tax` have an India mode too: whole-share NSE orders, the April-March financial year,
STCG/LTCG set-off and the Rs 1.25 lakh LTCG exemption, and no wash-sale rule.

## Day trading (NSE intraday, on top of algo-lab)

The four intraday skills run on [algo-lab](https://github.com/shushmit-yadav/algo-lab): its NIFTY 500
1-minute database, its strategies, its NSE MIS cost model and its backtester, so a signal here is the
signal algo-lab's Backtest page and live runner see. Point them at your checkout with `ALGO_LAB_DIR`
(or `"algo_lab_dir"` in `trader/config.json`); each skill's `algolab.py` runs `python -m agent` there.

```bash
python3 trader-scanner/algolab.py scan premarket --out trader/watchlist.json
python3 trader-entry/algolab.py entry RELIANCE --strategy orb --live --out trader/entry.json
python3 trader-exit/algolab.py plan --entry-file trader/entry.json --stop mid --max-loss 1000 --out trader/plan.json
python3 trader-exit/orders.py                       # entry + SL-M stop -> trader/orders.json
python3 trader-timemachine/algolab.py replay RELIANCE --strategy bb_break
python3 trader-risk/check.py                        # day-trade checks on MIS orders
```

`/trader-risk` then holds the day-trade rules (set them in `trader/config.json`, with
`"allow_intraday": true`): a stop on every entry, `max_loss_per_trade`, `min_rr`,
`daily_loss_limit`, `max_trades_per_day`, the `entry_window` (default 09:20-14:30 IST) and the
`mis_cutoff` (default 15:10). Short entries need `"allow_short_intraday": true`. Exits are never
blocked by a day limit.

## The fifteen

| command | job | what it does |
| --- | --- | --- |
| `/trader-copycat` | Reverse Engineer (US) | Reads a US fund's 13F-HR on SEC EDGAR and rebuilds its portfolio as weights you can copy, with what it bought, added, trimmed and sold since last quarter. No NSE/BSE holdings yet. |
| `/trader-news` | News Monitor | Watches headlines and corporate actions (dividends, board meetings, splits, bonus) for every NSE/BSE stock you hold, or headlines and 8-Ks for US stocks. |
| `/trader-budget` | Budget Manager | Sizes every position to your budget in whole shares, keeps a cash buffer and caps any one stock. |
| `/trader-pelosi` | Pelosi Tracker (US) | Reads the US Congress's stock-trade disclosures (House PTRs) as soon as they post and alerts you once per new filing. |
| `/trader-analyst` | Earnings Analyst | Quarterly results for NSE/BSE companies (sales, OPM, net profit, EPS, year on year), or SEC XBRL numbers for US companies. |
| `/trader-screener` | Stock Screener | Screens companies against your own rules and ranks what passes. |
| `/trader-risk` | Risk Manager | Checks every proposed order against your limits and blocks anything over them. |
| `/trader-broker` | Order Executor | Turns an approved order into the exact ticket for your broker and records your yes. Live INDmoney and Groww orders go out through algo-lab only after that yes; paper fills are simulated. |
| `/trader-tax` | Tax Optimizer | Tracks cost-basis lots, STCG and LTCG, set-off and the Rs 1.25 lakh exemption, and harvesting candidates (wash sales for the US). |
| `/trader-alerts` | Price Alerts | Rings when a price target, a stop or the opening bell hits, with the NSE (or NYSE) calendar. |
| `/trader-rebalance` | Rebalancer | Brings the portfolio back to its target weights when it drifts past your band. |
| `/trader-scanner` | Chart Scanner (intraday) | Scans the NIFTY 500 before the open (20-day breakouts, NR7, inside days, volume) and after it (opening-range breakouts), from algo-lab's 1-minute database and INDmoney. |
| `/trader-entry` | Entry Timer (intraday) | Watches a stock bar by bar with algo-lab's strategies (ORB, Bollinger Breakout, 9/21 EMA with filters) and says waiting or triggered. |
| `/trader-exit` | Exit Planner (intraday) | Sets the stop, target and share count before you enter, on NSE's tick and net of MIS charges, and writes the entry and SL-M stop orders. |
| `/trader-timemachine` | Time Machine (intraday) | Replays the setup on the stock's own history with algo-lab's backtester and real NSE costs, plus 10,000 resampled runs and a verdict. |

## How to use it

Everything lands in a `trader/` folder in your project, and each skill reads
what the last one wrote:

```
copycat -> budget -> risk -> broker            (copy an investor)
news / pelosi / alerts                          (watch, on a schedule)
analyst -> screener -> budget -> risk -> broker (pick your own)
scanner -> entry -> exit -> timemachine -> risk -> broker   (day trade, NSE MIS)
rebalance / tax -> risk -> broker               (maintain)
```

An example: copying Berkshire Hathaway with $5,000.

1. **`/trader-copycat`** "copy Berkshire's top 5". It finds Berkshire Hathaway
   (CIK 1067983), downloads its latest 13F-HR (Q2 2026, filed 2026-08-14) and
   reads every row: Apple 22.04 % of the reported portfolio, American Express
   17.14 %, Alphabet 12.62 % (both share classes), Coca-Cola 10.86 %, Bank of
   America 9.20 %. Since last quarter: new D.R. Horton, sold out of
   Constellation Brands. It writes `trader/targets.json`, the top 5
   renormalised: 30.67 / 23.85 / 17.56 / 15.11 / 12.80 %.
2. **`/trader-budget`** with a $5,000 budget, a 10 % cash buffer and a 25 %
   cap: Apple $1,250 (capped), American Express $1,119, Alphabet $823,
   Coca-Cola $708, Bank of America $600, $500 cash, $0 idle. It writes
   `trader/orders.json` as proposals.
3. **`/trader-risk`** checks all five against your limits: blocked tickers,
   order size, position size after the fill, the cash buffer, no options or
   margin. PASS or BLOCK, with the reason.
4. **`/trader-broker`** shows you each ticket: "Buy $1,250 of AAPL, market,
   day". You type yes for that exact order. Claude calls your brokerage
   connector (Alpaca's MCP server, paper account by default), and Claude's own
   "Allow once / Deny" card asks you one more time.
5. On a schedule: **`/trader-news`** flags headlines on what you hold,
   **`/trader-pelosi`** alerts you when a new disclosure posts, and
   **`/trader-alerts`** rings on your price levels.
6. Every quarter: **`/trader-copycat`** diffs the new 13F against the last one,
   and **`/trader-rebalance`** proposes the trades to match it again.

## The tools

All standard-library Python. The data tools read public endpoints and are
polite about it (SEC's rule: identify yourself, at most 10 requests a second).

```bash
python3 trader-copycat/edgar13f.py find buffett                        # a filer's CIK
python3 trader-copycat/edgar13f.py filings 1067983                     # its 13F-HR filings
python3 trader-copycat/edgar13f.py --help                              # holdings, diff, copy
python3 trader-news/news.py --tickers AAPL AXP GOOGL KO BAC --hours 24 # headlines + 8-Ks
python3 trader-pelosi/ptr.py index --member pelosi                     # her PTRs this year
python3 trader-pelosi/ptr.py --help                                    # new, fetch, parse
python3 trader-analyst/facts.py AAPL                                   # quarters, growth, EPS
python3 trader-screener/screen.py trader/metrics.json --rules trader/rules.json
python3 trader-budget/size.py --budget 5000 --write                    # -> trader/orders.json
python3 trader-risk/check.py                                           # PASS / BLOCK per order
python3 trader-broker/ticket.py show                                   # the tickets, READY or not
python3 trader-tax/lots.py harvest --min-loss 100                      # with wash-sale checks
python3 trader-alerts/alerts.py clock                                  # NYSE open or closed
python3 trader-rebalance/rebalance.py --band 5                         # the drift table
```

```bash
python3 -m unittest discover -s tests -v
```

The tests run offline, on small fixtures cut from the real filings: Berkshire's
Q1 and Q2 2026 information tables, the House Clerk's 2026 index, real PTR text,
real XBRL facts and feeds.

## Fine print

**Not financial advice.** This is software that reads public data and does
arithmetic. It does not know your situation, it cannot see the future, and
copying an investor does not copy their results. You can lose money. Decide for
yourself, and talk to a licensed professional if you need advice.

**No trade goes through until you say yes.** Only `/trader-broker` can lead to
an order, and only after `/trader-risk` passes that exact order and you type yes
for it in the chat. Set your brokerage tool to "Needs approval" in Claude
(Customize, Connectors, tool permissions), never "Always allow", so Claude's
own "Allow once / Deny" card is a second check. No options, margin, short
selling or leverage unless you turn them on.

**Paper first.** `"paper": true` is the default in `config.example.json`, and
Alpaca's MCP server defaults to its paper account. Keys live in environment
variables, never in the chat.

**13F data is old and partial.** Funds file 45 days after each quarter ends, and
a 13F lists long positions in US-listed stocks and a few related securities:
no shorts, no cash, no foreign-listed shares. You see what they held, not what they hold today.

**Congress's trades are public, not inside information.** Members must disclose
trades over $1,000 within 45 days (the STOCK Act). The Pelosi skill reads those
public filings the minute they post, with the amounts as the ranges they are
filed in. It has no access to anything that is not public.

**The data comes from free public sources.** SEC EDGAR, the House Clerk, news
RSS and Yahoo Finance's chart endpoint (unofficial, and it can change). Check
anything that matters against your broker before you act on it.

**Taxes.** `/trader-tax` does the arithmetic on lots and wash-sale windows. It
is not tax advice.

## Files

```
trader-copycat/    SKILL.md, edgar13f.py, filers.json, share_classes.json, targets.example.json
trader-news/       SKILL.md, news.py
trader-budget/     SKILL.md, size.py, config.example.json, targets.example.json
trader-pelosi/     SKILL.md, ptr.py
trader-analyst/    SKILL.md, facts.py, metrics.example.json
trader-screener/   SKILL.md, screen.py, rules.example.json
trader-risk/       SKILL.md, check.py
trader-broker/     SKILL.md, ticket.py, algolab.py, connectors.json, claude_desktop_config.example.json
trader-tax/        SKILL.md, lots.py, portfolio.example.json
trader-alerts/     SKILL.md, alerts.py, alerts.example.json
trader-rebalance/  SKILL.md, rebalance.py
trader-scanner/    SKILL.md, algolab.py
trader-entry/      SKILL.md, algolab.py
trader-exit/       SKILL.md, algolab.py, orders.py
trader-timemachine/ SKILL.md, algolab.py
tests/             unittest suite + offline fixtures
```

MIT. India fork by [Shushmit Yadav](https://github.com/shushmit-yadav), based on [trader-skill](https://github.com/Jakeschincariol/trader-skill) by [Jake Schincariol](https://opusjake.ai).
