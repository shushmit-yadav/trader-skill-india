# India (NSE/BSE) Port Plan

Goal: the same 11-skill workflow (`copycat -> budget -> risk -> broker`, watchers,
maintenance) for Indian equities on NSE and BSE. This is a design plan, not tax,
legal or investment advice. Everything marked **verify** must be checked against
the primary source (NSE/BSE circulars, SEBI, Income Tax Dept, broker docs) when
it is implemented.

## 1. What the codebase is today

- 11 self-contained skill folders. Each has a `SKILL.md` and a single stdlib-only
  Python tool. Skills talk to each other through files in `trader/`
  (`targets.json`, `portfolio.json`, `prices.json`, `orders.json`, `config.json`,
  state files).
- Tests are offline `unittest` runs against recorded fixtures in `tests/fixtures/`.
  `tests/test_repo.py` pins the exact root layout and the skill list.
- Skills are installed by copying folders (`cp -r trader-* ~/.claude/skills/`),
  so **a skill cannot import code from another skill or from a shared module**.
  Any shared India helper would have to be duplicated, so keep it tiny.

### US coupling, skill by skill

| Skill | Generic part (keep) | US-only part (replace or branch) | India port |
| --- | --- | --- | --- |
| `trader-budget` (`size.py`) | weights, cap, cash buffer, `whole_shares` | `notional` orders, `max_order_usd`/USD wording | **Parameterize**: `market: "IN"` forces whole shares and `qty` orders, INR formatting |
| `trader-risk` (`check.py`) | limits, fingerprint, duplicates, daily cap | `TICKER` regex (`check.py:55`), Alpaca `TYPES`/`TIFS`, OCC options, `*_usd` keys | **Parameterize**: an NSE/BSE symbol rule, India order types, no notional, price-band/tick checks |
| `trader-broker` (`ticket.py`) | approval-word logic, fingerprint, ledger | Alpaca field set, `alpaca-mcp-server` config | **Parameterize**: an India ticket shape for Kite/Upstox/INDmoney connectors |
| `trader-rebalance` | drift band, sells first, qty orders | USD limits | **Parameterize** (already emits `qty`) |
| `trader-screener` | the whole rule engine | none | **Reuse as is**. Only needs India `metrics.json` input |
| `trader-alerts` (`alerts.py`) | rule evaluation, once-per-day rings | NYSE holidays, ET/DST clock, `.us` Stooq symbols | **Parameterize**: NSE calendar, IST (+05:30, no DST), Yahoo `SYMBOL.NS` / `.BO` |
| `trader-tax` (`lots.py`) | lots, FIFO, unrealized/realized arithmetic | 1-year US terms, wash sales, `FAMILIES` | **Parameterize**: India FY (Apr-Mar), >12-month LTCG, ₹1.25L exemption, no wash-sale rule |
| `trader-news` | watch-list and seen-state logic | Yahoo US RSS, SEC 8-K Atom | **New skill** `trader-in-news`: NSE/BSE corporate announcements (LODR Reg 30) plus Yahoo `.NS` RSS |
| `trader-analyst` | metric math (margins, YoY) | SEC CIK, companyfacts XBRL, 10-Q/10-K | **New skill** `trader-in-analyst`: quarterly results (LODR Reg 33) XBRL from NSE/BSE |
| `trader-copycat` | weights output, quarter-over-quarter diff | 13F-HR, CUSIP to ticker via OpenFIGI | **New skill** `trader-in-copycat`: quarterly shareholding pattern (named holders >1%), e.g. well-known individual investors |
| `trader-pelosi` | once-per-filing alerting, row parsing | House Clerk PTR PDFs | **New skill** `trader-in-insider`: SEBI PIT insider-trade disclosures (promoters/directors, Reg 7(2)) plus bulk/block deals |

Result: 7 skills gain a `market` switch and 4 new `trader-in-*` skills replace the
SEC/House data sources. US behaviour stays the default, so every existing test
keeps passing unchanged.

Rejected alternative: forking all 11 into `trader-in-*`. Seven of them would differ
only in a few constants, which doubles maintenance for no benefit.

## 2. The India facts the code needs

| Topic | Value | Where it lands |
| --- | --- | --- |
| Identity | ISIN is the security. A listing is `NSE:RELIANCE` or `BSE:500325` | all files: `symbol` + optional `exchange` (default `NSE`), `isin` |
| Symbols | NSE symbols are up to ~20 characters and may contain `&` and `-` (`M&M`, `BAJAJ-AUTO`). BSE uses 6-digit scrip codes | risk regex |
| Session | pre-open 09:00-09:08, normal 09:15-15:30 IST, Mon-Fri. Muhurat session on Diwali (timings set per year by circular) | alerts clock |
| 2026 holidays | 15 weekday holidays in circular NSE/CMTR/71775 (12 Dec 2025), plus 15 Jan 2026 added by NSE/CMTR/72260. Diwali Laxmi Pujan is Sun 8 Nov (Muhurat only). **Verify** each date against the PDF and hard-code it with the circular number, the same way the NYSE list is | alerts + test |
| Orders | no fractional shares, no notional. Types MARKET, LIMIT, SL, SL-M. Product CNC (delivery) / MIS (intraday). Validity DAY / IOC. AMO outside hours | budget, risk, broker |
| Tick and bands | tick size and circuit bands (2/5/10/20%) vary by stock. **Verify** the current SEBI/NSE tick table and read per-stock bands from the quote | risk |
| Settlement | T+1 (optional T+0 for some stocks), so sale proceeds are not reusable the same day for delivery buys at every broker | rebalance cash check |
| Costs | STT 0.1% on both sides of delivery trades, stamp duty 0.015% on buys, exchange and SEBI fees, 18% GST on brokerage and fees, DP charge on sells. **Verify** current rates | budget/risk: optional `cost_pct` buffer |
| Tax (FY 2026-27) | STCG 20% (held 12 months or less, STT paid). LTCG 12.5% above ₹1.25 lakh per FY, no indexation. Budget 2026 left these unchanged. The Income Tax Act 2025 renumbers sections from 1 Apr 2026. **No wash-sale rule.** Set-off: STCL against STCG or LTCG, LTCL only against LTCG, 8-year carry-forward. Grandfathering at 31 Jan 2018 FMV | tax |

## 3. Data sources (all need a terms/robots check before shipping)

- **Prices:** Yahoo chart API with the `.NS`/`.BO` suffix is already wired in
  `alerts.py`, so only the suffix changes. Stooq's India coverage is poor; drop
  it for IN. When any Indian MCP connector is attached (INDmoney, Kite, others;
  see section 4), Claude fetches quotes, holdings and the watch-list through it and
  writes the normal `trader/*.json` files. Yahoo is the fallback when no connector
  is attached.
- **Announcements, results, shareholding, insider trades:** BSE (`api.bseindia.com`
  JSON endpoints) and NSE (`nseindia.com/api/...`, which needs browser-like
  headers and a session cookie). Both are undocumented public endpoints. Treat
  them as fragile: record fixtures, fail loudly, and **verify** their terms. Prefer
  BSE where it has the same data, because it is easier to fetch.
- **Instrument master:** NSE `EQUITY_L.csv` (symbol, ISIN) and the BSE scrip
  list. Use them to resolve between the NSE symbol, the BSE code and the ISIN.

## 4. MCP connectors (any of them) and "simulate" mode

### Design: the files are the contract, connectors are pluggable

The Python tools never talk to a broker. They only read and write `trader/*.json`.
Claude moves data between an attached MCP server and those files. Supporting a new
connector therefore needs one table row, not new code paths:

```
MCP connector --(Claude, read tools)--> portfolio.json / prices.json / watch.json
                                              |
                                 budget -> risk -> broker(ticket.py)
                                              |
ticket for that connector <--(Claude, one "yes" per order)-- orders.json
```

- `config.json` gets `"connector": "indmoney" | "kite" | "upstox" | ... | "none"`
  (default `none` = paper simulation).
- `trader-broker/connectors.json` holds one entry per connector, describing what it
  can do and how fields map:

  ```json
  {
    "indmoney": {
      "reads":  {"holdings": "networth_holdings(asset_type=IND_STOCK)",
                 "quote": "get_indian_stocks_details", "ohlc": "get_indian_stocks_ohlc",
                 "resolve": "lookup_ind_keys", "watchlist": "user_watchlist"},
      "orders": null,
      "notes":  "Read-only. Orders are rendered for manual entry in the INDmoney app."
    },
    "kite": {
      "reads":  {"holdings": "get_holdings", "quote": "get_quotes", "positions": "get_positions"},
      "orders": {"tool": "place_order",
                 "fields": {"symbol": "tradingsymbol", "exchange": "exchange", "side": "transaction_type",
                            "qty": "quantity", "type": "order_type", "product": "product",
                            "limit_price": "price", "validity": "validity"}},
      "notes":  "Self-hosted kite-mcp-server. EXCLUDED_TOOLS can keep it read-only."
    }
  }
  ```
  `ticket.py --connector X` renames the fields using that map. A connector with
  `"orders": null` gets a manual ticket (exact values to type into the app).
  `alpaca` is added as an entry too, so the US path goes through the same mechanism.
- Every `SKILL.md` that needs data says: "If a connector listed in
  `connectors.json` is attached, use its `reads` tools. Otherwise fall back to the
  script's public source." Claude checks the tool names it actually has. If they
  differ from the table, it reports the mismatch and asks, and never guesses.
- Identity: connectors use their own keys (INDmoney `ind_key`, Kite
  `instrument_token`). Store them as an optional `connector_id` next to
  `symbol`/`exchange`/`isin`, and always resolve them through the connector's
  lookup tool.
- Candidates for v1: **INDmoney** (attached in this environment, read-only) and
  **Zerodha Kite**. Upstox, Groww, Dhan, Angel One and others are added only after
  their MCP server and tool names are **verified** from their own docs.

### Paper simulation (default)

India has no Alpaca-style paper account, so **paper mode = local simulation**.
`ticket.py` appends a simulated fill to `trader/paper_ledger.json` at the last
quoted price (from any connector or Yahoo), minus estimated costs, and updates
`portfolio.json`. A read-only connector (INDmoney) plus paper mode gives a full
"simulate on my real portfolio" setup with zero order risk.

### Safety rules (unchanged from US)

One explicit "yes" per order. Nothing scheduled ever calls an order tool. Risk
re-checks the exact order fingerprint right before the ticket is rendered. Read
tools may run in scheduled skills, but order tools never do.

## 5. Phases

Status (2026-11-04): **Phases 0-1 are built.** That covers `market: "IN"` in
budget/risk/broker, `connectors.json` (alpaca, kite, indmoney), and paper
simulation via `ticket.py simulate`, tested in `tests/test_india.py`. Simplified
against the text below: the simulated fills are logged in
`trader/state/broker.json` instead of a separate `paper_ledger.json`, and the
INDmoney holdings-to-portfolio mapping is a SKILL.md instruction instead of
code.

Phase 2 is half built (2026-11-04). `alerts.py --market IN` has the NSE clock
(09:15-15:30 IST, 2026 holidays pinned to NSE's holiday master, the Muhurat
session flagged), rupee rings, `--source file` to alert from connector-written
quotes, and Yahoo `.NS`/`.BO` as a fallback. NSE and BSE refuse automated requests (403, or a timeout, unless the client
poses as a browser, which this pack will not do), and Yahoo's headline RSS
returns no items for `.NS` tickers.

**Source chosen: IndianAPI (indianapi.in)**, a third-party aggregator. Each user
brings their own key (`INDIANAPI_KEY`). Its terms allow commercial and
non-commercial use, say nothing on redistribution, and give data "as is". Built
on it (2026-11-04):
- `news.py --market IN`: Livemint headlines that name a holding, plus corporate
  actions (dividends, results board meetings, shareholder meetings, splits,
  bonus, rights). This replaces the planned `trader-in-news` skill.
- `trader-analyst/india.py`: quarterly results into `metrics.json`. This is the
  Phase 3 analyst part, replacing the planned `trader-in-analyst` skill.

IndianAPI does not cover named shareholders above 1% (copycat) or insider and
bulk/block deals (insider tracker). Those still need another source. Its
split/bonus/rights parsing has no recorded sample yet, because TCS had none.

**Phase 0: contract (half a day).** Add `"market": "US" | "IN"` (default `US`) and
`"exchange": "NSE" | "BSE"` to `config.json`. In IN mode the money keys are read
as INR (keep the `*_usd` names as accepted aliases so old configs still work, and
add `max_order`/`min_order`). Add `exchange` and `isin` as optional fields on
orders and portfolio positions.

**Phase 1: MVP pipeline `targets -> budget -> risk -> broker(paper)`.**
1. `size.py`: IN forces `whole_shares`, emits `qty` + `type: "limit"|"market"` +
   `product: "CNC"`, and reports idle cash in ₹.
2. `check.py`: symbol rule by market, IN order types/products/validity, reject
   `notional`, reject stale quotes (from the `as_of` already in `prices.json`),
   and an optional tick/band check when the quote carries a band.
3. `ticket.py`: `connectors.json` field mapping (`indmoney`, `kite`, `alpaca`),
   manual tickets for read-only connectors, and the paper ledger.
4. Fixtures: an Indian `targets.json`, prices, and an end-to-end offline test.

**Phase 2: watchers.** `alerts.py` gets the NSE calendar and IST clock plus `.NS`
quotes, with tests that pin the holiday list to the circular. `trader-in-news`
reads BSE/NSE corporate announcements for the holdings and keeps once-per-item
state, the same pattern as `news.py`.

**Phase 3: research.** `trader-in-analyst` reads quarterly results (revenue, PAT,
EPS, margins, YoY) into the same `metrics.json` shape, so `trader-screener` works
unchanged. `trader-in-copycat` reads shareholding patterns for a named investor
across companies, outputs `targets.json`, and diffs quarter over quarter. Caveat
for the user: it only shows stakes above 1%, it is quarterly and lagged, and it is
not a full portfolio.

**Phase 4 is built (2026-11-05):** `rebalance.py` and `lots.py` have an India mode (see their SKILL.md files). Gain harvesting (booking LTCG up to the exemption) is not built.

**Phase 4: maintenance.** `rebalance.py` in IN mode: whole shares, sells first,
T+1 cash caveat. `lots.py` in IN mode: FY Apr-Mar, the >12-month term, the LTCG
exemption tracker, a set-off summary, wash sales disabled, and tax-loss harvesting
shown as arithmetic plus set-off and never as a recommendation.

**Phase 5: insider tracker.** `trader-in-insider` reads PIT disclosures and
bulk/block deals, filters by watch-list or person, and alerts once per filing.
This is the Pelosi equivalent.

**Phase 6: F&O (paper first).** New skill `trader-in-fno`, built only after phases
1-4 are stable. Live trading stays off until paper mode has been reviewed end to end.

- *Data:* option chain, greeks, OI, PCR, max pain, IV and derivative OHLC come from
  the connector (INDmoney `get_indian_stocks_option_chain`,
  `get_indian_stocks_details`, `get_indian_stocks_ohlc`; existing F&O positions
  from `networth_holdings(asset_type=IND_STOCK)` `derivative_positions`). Lot
  sizes, expiries and strikes are read from the connector or the exchange contract
  master and are never hard-coded. SEBI/NSE/BSE change them often.
- *Contract identity:* `underlying`, `expiry`, `strike`, `right` (`CE`/`PE`) or
  `FUT`, `lot_size`, `exchange` (`NFO`/`BFO`) and the connector's id. Order
  quantity = lots x lot size, and must be a whole number of lots.
- *Payoff engine (pure, tested):* max profit, max loss, breakevens and payoff at
  expiry for 1-4 legs. Risk uses max loss as the value of the order.
- *Risk rules (defaults):* option buys and capped-loss spreads only. Naked short
  options and short futures are blocked unless `allow_undefined_risk: true`. Limits
  `max_fno_loss_per_trade`, `max_fno_exposure_pct` and `max_lots`. Limit orders
  only (no market orders on options). Reject a stale chain, an expired contract,
  or a leg priced outside the bid/ask.
- *Margin:* use the connector's margin tool when it has one (Kite). Otherwise show
  an "estimated, not broker-confirmed" figure and require a confirming "yes".
- *Ticket:* the strategy is approved as one unit. Each leg is rendered as its own
  order, hedge (buy) legs first, with a warning that the legs may fill
  separately.
- *Expiry:* alert N days before expiry. Warn that in-the-money stock F&O settles by
  physical delivery and needs the full cash or shares. Paper positions are
  marked to market daily and settle at the final settlement price.
- *Tax:* F&O is non-speculative business income, not capital gains.
  `trader-tax` reports P&L and turnover only and draws no tax conclusions.
- *Costs:* STT on options (sell-side premium) and futures, exchange fees, stamp
  duty, GST. **Verify** current rates, because they changed recently.
- *Caveat in SKILL.md:* SEBI's studies show most individual F&O traders lose money.
  Short options can lose more than the capital in the account.

**Docs and repo:** a README section "India mode", the new skills added to `SKILLS` in
`tests/test_repo.py` and to `.claude-plugin/plugin.json`, and each `SKILL.md`
states its India caveats.

## 6. Tests to add (offline, same style)

- Same issuer on NSE and BSE resolves to one ISIN. `M&M` passes the IN symbol rule
  and fails the US one.
- ₹ budget gives whole-share quantities and the idle cash adds up. No `notional`
  appears in IN orders.
- Risk rejects notional, a bad product type, a stale quote, and an off-tick limit
  price. All existing US tests still pass.
- NSE clock: weekend, holiday, the Muhurat-only day, pre-open, 15:30 close, and an
  unknown year.
- Paper ledger: a fill updates the portfolio and the same fingerprint cannot fill
  twice.
- Connectors: each `connectors.json` entry maps a sample order to the exact
  expected tool input. A read-only connector yields a manual ticket and never an
  order tool call. A recorded INDmoney `networth_holdings` response converts to a
  valid `portfolio.json`.
- Tax: a 366-day hold is LTCG, the ₹1.25L exemption is applied once per FY, and no
  wash-sale flags appear in IN mode.
- End to end: targets -> budget -> risk -> ticket(paper) using only fixtures.
- F&O: payoff, max loss and breakevens for a long call, a bull call spread, an
  iron condor and a naked short put. A quantity that isn't a whole number of lots
  is rejected. A naked short is blocked by default. An expired contract or stale
  chain is rejected. Paper expiry settles at the final settlement price. A
  recorded INDmoney option-chain response parses correctly.

## 7. Out of scope for v1

Live F&O orders until Phase 6 paper mode has been reviewed, intraday MIS
strategies, live order submission without a reviewed connector, mutual-fund
portfolios, and tax filing (ITR) output.
