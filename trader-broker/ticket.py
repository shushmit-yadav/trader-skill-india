#!/usr/bin/env python3
"""Order tickets and the decision log for trader-broker. Standard library only.

This tool places nothing on its own. It works around the one moment that
matters, your yes:

  show      renders each proposed order as a plain-English ticket plus the
            exact JSON Claude will send to Alpaca's place_stock_order tool.
            An order is READY only if trader-risk passed THIS exact order
            today (matched by fingerprint) and nobody has decided on it yet.
  approve   records your explicit yes for ONE order, with your reply word for
            word. It refuses "yes to all", "sure", "ok", a yes that names a
            different stock or amount, and any order that is not READY.
  decline   records a no.
  result    records what happened after the Allow once / Deny card:
            placed (with the broker's order id), denied, or failed.
  fill      adds a filled order to trader/portfolio.json as a tax lot.
  simulate  paper mode: fills an approved order locally at the quote in
            trader/prices.json (or its limit price), with slippage on market
            orders and the real NSE/BSE charges for its product (CNC or MIS):
            brokerage, STT, exchange fee, SEBI fee, stamp duty, GST and the DP
            charge on delivery sells. Override rates under "charges" in the
            config. Books it into the portfolio.
            This is how India paper trading works: NSE/BSE brokers have no
            paper account.
  send      LIVE INDmoney or Groww only: sends ONE approved order through
            algo-lab (python -m agent order send, the broker's own API) and
            records placed or failed with the broker's order id. It refuses
            unless "paper" is false, trader-risk passed this exact order today
            and your yes for it is on record. Claude runs it with the Bash tool,
            so Claude's own Allow once / Deny card asks again; never add it to
            the always-allowed commands. --dry-run shows the broker request and
            sends nothing (works in paper mode too).
  log       prints today's decisions.

Connectors: "broker" in trader/config.json names an entry in connectors.json
(alpaca, kite, indmoney, groww, ...). An entry with an order tool gets the
exact tool call with its field names; an algo-lab entry (indmoney, groww) is
sent with ticket.py send; a read-only one gets a manual ticket.

    python3 ticket.py show                    # every order, READY or not
    python3 ticket.py show --index 1 --json   # one ticket as JSON
    python3 ticket.py approve --index 1 --reply "yes"
    python3 ticket.py result --index 1 --status placed --broker-id 61e6...
    python3 ticket.py fill --symbol AAPL --side buy --qty 3.6628 --price 341.27
    python3 ticket.py simulate --index 1
    python3 ticket.py send --index 1 --dry-run   # INDmoney/Groww: what would be sent
    python3 ticket.py send --index 1             # INDmoney/Groww LIVE: sends it
    python3 ticket.py log

Everything is written to trader/state/broker.json (append only).
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys

ALPACA_FIELDS = ("symbol", "side", "qty", "notional", "type", "time_in_force", "limit_price",
                 "stop_price", "trail_price", "trail_percent", "extended_hours", "client_order_id",
                 "order_class", "take_profit_limit_price", "stop_loss_stop_price",
                 "stop_loss_limit_price", "advanced_instructions")
FP_FIELDS = ALPACA_FIELDS + ("exchange", "product", "intent")
STRING_FIELDS = ("qty", "notional", "limit_price", "stop_price", "trail_price", "trail_percent",
                 "take_profit_limit_price", "stop_loss_stop_price", "stop_loss_limit_price")
TIF_WORDS = {"day": "good for today", "gtc": "good until canceled", "opg": "at the open",
             "cls": "at the close", "ioc": "immediate or cancel", "fok": "fill or kill"}
YES_WORDS = ("yes", "y")
BATCH_WORDS = {"all", "every", "everything", "rest", "remaining", "them", "both", "batch", "each"}
DOUBT_WORDS = {"no", "not", "dont", "don't", "wait", "cancel", "stop", "but", "maybe", "later",
               "hold", "unless", "if"}


class TicketError(Exception):
    pass


# ---------------------------------------------------------------- files

def read_json(path, what, required=True):
    if not path or not os.path.exists(path):
        if required:
            raise TicketError("no %s at %s" % (what, path))
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as e:
        raise TicketError("%s is not valid JSON: %s" % (path, e))


def write_json(path, data):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def now_iso():
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def rec_day(rec):
    """The trading day a decision belongs to: its "date" (the --today it was made under), else the day of "at"."""
    return str(rec.get("date") or str(rec.get("at", ""))[:10])


# ---------------------------------------------------------------- the order

def fingerprint(order):
    """Same function as trader-risk/check.py: identifies the exact order."""
    core = {k: order[k] for k in FP_FIELDS if k in order and order[k] is not None}
    blob = json.dumps(core, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _str_num(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        f = float(v)
        return str(int(f)) if f == int(f) else repr(f)
    return str(v)


CONNECTORS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "connectors.json")


def connector(cfg):
    """The connectors.json entry for cfg["broker"] (None for ibkr or an unknown name)."""
    name = str(cfg.get("broker", "alpaca")).lower()
    table = read_json(CONNECTORS_PATH, "connectors.json", required=False) or {}
    entry = table.get(name)
    return dict(entry, name=name) if isinstance(entry, dict) else None


def order_tool(cfg):
    c = connector(cfg)
    return ((c or {}).get("orders") or {}).get("tool") if c else ("place_stock_order" if cfg.get("broker", "alpaca") == "alpaca" else None)


def algolab_broker(cfg):
    """"indmoney" or "groww" when this broker's orders go through algo-lab, else None."""
    spec = (connector(cfg) or {}).get("orders") or {}
    return spec.get("broker") if spec.get("via") == "algo-lab" else None


def tool_input(order, conn=None):
    """The exact arguments for the connector's order tool. Default (Alpaca):
    its parameter names, numbers as strings (place_stock_order types qty and
    notional as str). A connector with a "fields" map gets its own names."""
    spec = (conn or {}).get("orders") or {}
    if spec.get("fields"):
        out = dict(spec.get("constants") or {})
        for k, dest in spec["fields"].items():
            v = order.get(k)
            if v is None:
                continue
            v = (spec.get("values") or {}).get(k, {}).get(str(v).lower(), v)
            if dest in (spec.get("numbers") or []):
                f = float(v)
                v = int(f) if f == int(f) else f
            out[dest] = v
        return out
    out = {}
    for k in ALPACA_FIELDS:
        if k in order and order[k] is not None:
            out[k] = _str_num(order[k]) if k in STRING_FIELDS else order[k]
    return out


def _money(v, cur="$"):
    f = float(v)
    s = "{:,.2f}".format(f)
    return cur + (s[:-3] if s.endswith(".00") else s)


def plain(order):
    """BUY $1,250 of AAPL, market order, good for today"""
    side = str(order.get("side", "")).upper()
    sym = order.get("symbol", "?")
    india = str(order.get("exchange", "")).upper() in ("NSE", "BSE")
    if india:
        sym = "%s on %s" % (sym, str(order["exchange"]).upper())
        cur = "\u20b9"
    else:
        cur = "$"
    if order.get("notional") is not None:
        what = "%s of %s" % (_money(order["notional"], cur), sym)
    else:
        q = _str_num(order.get("qty"))
        what = "%s share%s of %s" % (q, "" if q == "1" else "s", sym)
    typ = str(order.get("type", "market"))
    if typ == "limit":
        how = "limit order at %s" % _money(order.get("limit_price"), cur)
    elif typ == "stop":
        how = "stop order at %s" % _money(order.get("stop_price"), cur)
    elif typ == "stop_limit":
        how = "stop %s, limit %s" % (_money(order.get("stop_price"), cur), _money(order.get("limit_price"), cur))
    else:
        how = "%s order" % typ.replace("_", " ")
    tif = TIF_WORDS.get(str(order.get("time_in_force", "day")), order.get("time_in_force"))
    if order.get("product"):
        tif += ", %s" % {"CNC": "delivery (CNC)", "MIS": "intraday (MIS)"}.get(str(order["product"]).upper(),
                                                                            order["product"])
    return "%s %s, %s, %s" % (side, what, how, tif)


def amount_numbers(order):
    nums = []
    for k in ("notional", "qty", "limit_price"):
        if order.get(k) is not None:
            try:
                nums.append(float(order[k]))
            except (TypeError, ValueError):
                pass
    return nums


def parse_yes(reply, order, batch_symbols=()):
    """Is this reply an explicit yes for THIS one order? Returns (ok, why)."""
    raw = (reply or "").strip()
    if not raw:
        return False, "the reply is empty"
    if "?" in raw:
        return False, "the reply is a question, not a yes"
    words = re.findall(r"[a-z']+", raw.lower())
    if not words or words[0] not in YES_WORDS:
        return False, "only a reply that starts with \"yes\" counts (not ok, sure, go, do it)"
    if BATCH_WORDS & set(words):
        return False, "a yes covers one order at a time, not a batch"
    if DOUBT_WORDS & set(words[1:]):
        return False, "the reply has a condition or a doubt in it; ask again"
    sym = str(order.get("symbol", "")).upper()
    tokens = set(re.findall(r"[A-Z][A-Z.\-]{0,6}", raw.upper()))
    others = {s.upper() for s in batch_symbols} - {sym}
    named = tokens & others
    if named:
        return False, "the reply names %s, but this order is for %s" % (", ".join(sorted(named)), sym)
    nums = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", raw)]
    if nums:
        want = amount_numbers(order)
        if not any(abs(n - w) < 0.005 for n in nums for w in want):
            return False, "the reply says %s, but this order is %s" % (
                ", ".join(_str_num(n) for n in nums), plain(order))
    return True, "explicit yes for %s" % plain(order)


# ---------------------------------------------------------------- state

def load_state(path):
    return read_json(path, "broker state", required=False) or {"orders": []}


def latest(state, fp, today):
    """The latest decision recorded today for this fingerprint, or None."""
    found = None
    for rec in state.get("orders", []):
        if rec.get("fingerprint") == fp and rec_day(rec) == today:
            found = rec
    return found


def risk_verdict(risk, fp, today):
    if not risk:
        return None, "trader-risk has not checked these orders (run check.py)"
    if risk.get("date") != today:
        return None, "the risk check is from %s, not today; run check.py again" % risk.get("date")
    for r in risk.get("results", []):
        if r.get("fingerprint") == fp:
            return r, None
    return None, "this exact order was not in the last risk check (it changed or is new); run check.py again"


def status_of(order, risk, state, today):
    """(ready, label, risk_result)"""
    fp = fingerprint(order)
    rv, why = risk_verdict(risk, fp, today)
    if rv is None:
        return False, "NOT READY: " + why, None
    if rv.get("verdict") != "PASS":
        return False, "BLOCKED by trader-risk: " + "; ".join(rv.get("reasons", [])), rv
    rec = latest(state, fp, today)
    if rec:
        st = rec.get("status")
        if st == "approved":
            return False, "APPROVED by you at %s, waiting to be sent" % rec.get("at"), rv
        return False, "DONE: %s at %s" % (st, rec.get("at")), rv
    return True, "READY: trader-risk PASS, waiting for your yes", rv


# ---------------------------------------------------------------- rendering

def render(order, idx, total, cfg, risk, state, today):
    ready, label, rv = status_of(order, risk, state, today)
    broker = str(cfg.get("broker", "alpaca")).lower()
    paper = cfg.get("paper", True)
    conn = connector(cfg)
    sim = simulated(cfg)
    acct = ("PAPER, simulated locally" if sim else "PAPER account") if paper else "LIVE ACCOUNT, REAL MONEY"
    name = "Interactive Brokers" if broker == "ibkr" else (conn or {}).get("label", "Alpaca")
    lines = ["ORDER %d of %d, %s, %s" % (idx, total, acct, name), "  " + plain(order)]
    if order.get("why"):
        lines.append("  why: " + order["why"])
    lines.append("  " + label)
    for w in (rv or {}).get("warnings", []):
        lines.append("  note: " + w)
    tool = order_tool(cfg)
    via = algolab_broker(cfg)
    if sim:
        lines.append("  Nothing goes to a broker: after your yes, ticket.py simulate fills it at the quote")
        lines.append("  in trader/prices.json less estimated costs and books it into trader/portfolio.json.")
    elif via:
        lines.append("  After your yes, ticket.py send --index %d sends it to %s through algo-lab" % (idx, name))
        lines.append("  (python -m agent order send, %s's own API). Check the request first with --dry-run." % name)
        for w in via_warnings(order, via):
            lines.append("  note: " + w)
    elif broker == "ibkr":
        lines.append("  Claude drafts this with the Interactive Brokers connector. IBKR sends it to your")
        lines.append("  IBKR account, and it only goes to the market after you approve it there.")
    elif tool:
        lines.append("  Claude will call %s with exactly:" % tool)
        for l in json.dumps(tool_input(order, conn), indent=2).splitlines():
            lines.append("    " + l)
    else:
        lines.append("  %s cannot place orders from Claude. Place it yourself in the %s app, exactly as above," % (name, name))
        lines.append("  then record it: ticket.py result --index %d --status placed" % idx)
    if ready:
        lines.append("  Reply \"yes\" to %s this one order, or \"no\" to skip it." % ("simulate" if sim else "place"))
        if (tool or via) and broker != "ibkr" and not sim:
            lines.append("  Claude's own card then asks again: Allow once places it, Deny stops it.")
    return "\n".join(lines), ready


def ticket_json(order, idx, cfg, risk, state, today):
    ready, label, rv = status_of(order, risk, state, today)
    return {"index": idx, "ready": ready, "status": label, "plain": plain(order),
            "fingerprint": fingerprint(order), "paper": bool(cfg.get("paper", True)),
            "broker": cfg.get("broker", "alpaca"), "simulated": simulated(cfg),
            "tool": None if simulated(cfg) else (order_tool(cfg) or
                                                 ("algo-lab agent order" if algolab_broker(cfg) else None)),
            "tool_input": tool_input(order, connector(cfg)), "why": order.get("why", "")}


def simulated(cfg):
    """India paper trading has no broker paper account, so it is simulated here."""
    return bool(cfg.get("paper", True)) and str(cfg.get("market", "US")).upper() == "IN"


# ---------------------------------------------------------------- fills -> lots

def apply_fill(portfolio_path, cfg, symbol, side, qty, price, date):
    """Record a filled order in trader/portfolio.json (a lot for a buy, FIFO for a sell)."""
    pf = read_json(portfolio_path, "portfolio", required=False)
    if pf is None:
        budget = cfg.get("budget")
        if not budget:
            raise TicketError("no %s yet and no budget in the config to start it from" % portfolio_path)
        pf = {"cash": float(budget), "positions": []}
    symbol = symbol.upper()
    qty, price = float(qty), float(price)
    cost = round(qty * price, 2)
    pos = None
    for p in pf.setdefault("positions", []):
        if str(p.get("ticker", "")).upper() == symbol:
            pos = p
    if side == "buy":
        if pos is None:
            pos = {"ticker": symbol, "shares": 0.0, "lots": []}
            pf["positions"].append(pos)
        lots = pos.setdefault("lots", [])
        lots.append({"id": "%s-%d" % (symbol, len(lots) + 1), "date": date, "shares": qty, "cost": cost})
        pos["shares"] = round(float(pos.get("shares", 0)) + qty, 6)
        pf["cash"] = round(float(pf.get("cash", 0)) - cost, 2)
    else:
        if pos is None or float(pos.get("shares", 0)) + 1e-9 < qty:
            raise TicketError("cannot record selling %s %s: the portfolio holds %s"
                              % (qty, symbol, pos.get("shares", 0) if pos else 0))
        left = qty
        for lot in sorted(pos.get("lots", []), key=lambda l: l.get("date", "")):
            if left <= 1e-9:
                break
            take = min(left, float(lot["shares"]))
            per = float(lot["cost"]) / float(lot["shares"]) if float(lot["shares"]) else 0
            lot["cost"] = round(float(lot["cost"]) - per * take, 2)
            lot["shares"] = round(float(lot["shares"]) - take, 6)
            left -= take
        pos["lots"] = [l for l in pos.get("lots", []) if float(l["shares"]) > 1e-9]
        pos["shares"] = round(float(pos["shares"]) - qty, 6)
        if pos["shares"] <= 1e-9:
            pf["positions"].remove(pos)
        pf["cash"] = round(float(pf.get("cash", 0)) + cost, 2)
    write_json(portfolio_path, pf)
    return pf


# ---------------------------------------------------------------- commands

def _load(a):
    doc = read_json(a.orders, "orders file (run trader-budget, trader-rebalance or trader-tax first)")
    orders = doc.get("orders", doc) if isinstance(doc, dict) else doc
    if not isinstance(orders, list) or not orders:
        raise TicketError("no orders in %s" % a.orders)
    cfg = read_json(a.config, "config", required=False) or {}
    risk = read_json(a.risk, "risk check", required=False)
    state = load_state(a.state)
    today = a.today or datetime.date.today().isoformat()
    return orders, cfg, risk, state, today


def _pick(orders, index):
    if index is None:
        raise TicketError("say which order: --index N")
    if not 1 <= index <= len(orders):
        raise TicketError("there is no order %d (there are %d)" % (index, len(orders)))
    return orders[index - 1]


def cmd_show(a):
    orders, cfg, risk, state, today = _load(a)
    picks = [(a.index, _pick(orders, a.index))] if a.index else list(enumerate(orders, 1))
    if a.json:
        out = [ticket_json(o, i, cfg, risk, state, today) for i, o in picks]
        print(json.dumps(out[0] if a.index else out, indent=2))
        return 0 if any(t["ready"] for t in out) else 1
    blocks, any_ready = [], False
    for i, o in picks:
        text, ready = render(o, i, len(orders), cfg, risk, state, today)
        blocks.append(text)
        any_ready = any_ready or ready
    print("\n\n".join(blocks))
    print("\nOne order at a time: a yes covers one ticket, never the batch. Education and tooling, "
          "not financial advice.")
    return 0 if any_ready else 1


def cmd_approve(a):
    orders, cfg, risk, state, today = _load(a)
    order = _pick(orders, a.index)
    ready, label, rv = status_of(order, risk, state, today)
    if not ready:
        raise TicketError("order %d is not ready: %s" % (a.index, label))
    ok, why = parse_yes(a.reply, order, [o.get("symbol", "") for o in orders])
    if not ok:
        print("Not recorded: %s. Ask the user again with the ticket for order %d." % (why, a.index))
        return 1
    rec = {"at": now_iso(), "date": today, "index": a.index, "fingerprint": fingerprint(order),
           "symbol": str(order.get("symbol", "")).upper(), "side": order.get("side"),
           "plain": plain(order), "status": "approved", "reply": a.reply,
           "paper": bool(cfg.get("paper", True)), "broker": cfg.get("broker", "alpaca")}
    state.setdefault("orders", []).append(rec)
    write_json(a.state, state)
    print("Recorded your yes for order %d: %s." % (a.index, plain(order)))
    tool = order_tool(cfg)
    if simulated(cfg):
        print("Paper mode: run ticket.py simulate --index %d to fill it locally." % a.index)
    elif algolab_broker(cfg):
        print("Now run: ticket.py send --index %d (Claude's card asks Allow once / Deny before it runs)." % a.index)
    elif str(cfg.get("broker", "alpaca")).lower() == "ibkr":
        print("Now draft it with the Interactive Brokers connector; approve it in your IBKR account.")
    elif not tool:
        print("This connector is read-only: place it yourself in the app, exactly as on the ticket, then "
              "ticket.py result --index %d --status placed" % a.index)
    else:
        print("Now call %s with exactly:" % tool)
        print(json.dumps(tool_input(order, connector(cfg)), indent=2))
        print("Claude's card shows Allow once / Deny. Then: ticket.py result --index %d --status "
              "placed|denied|failed" % a.index)
    return 0


def cmd_decline(a):
    orders, cfg, risk, state, today = _load(a)
    order = _pick(orders, a.index)
    rec = {"at": now_iso(), "date": today, "index": a.index, "fingerprint": fingerprint(order),
           "symbol": str(order.get("symbol", "")).upper(), "side": order.get("side"),
           "plain": plain(order), "status": "declined", "reply": a.reply or "no"}
    state.setdefault("orders", []).append(rec)
    write_json(a.state, state)
    print("Recorded: you said no to order %d (%s). Nothing was sent." % (a.index, plain(order)))
    return 0


def cmd_result(a):
    orders, cfg, risk, state, today = _load(a)
    order = _pick(orders, a.index)
    fp = fingerprint(order)
    rec = latest(state, fp, today)
    if not rec or rec.get("status") != "approved":
        raise TicketError("order %d has no yes recorded today; a result can only follow an approval" % a.index)
    new = {"at": now_iso(), "date": today, "index": a.index, "fingerprint": fp, "symbol": rec["symbol"],
           "side": rec["side"], "plain": rec["plain"], "status": a.status}
    if a.broker_id:
        new["broker_order_id"] = a.broker_id
    if a.note:
        new["note"] = a.note
    v, _ = risk_verdict(risk, fp, today)
    for k in ("product", "intent", "max_loss"):  # trader-risk sums today's day-trade risk from these
        if v and v.get(k) is not None:
            new[k] = v[k]
    state["orders"].append(new)
    write_json(a.state, state)
    print("Recorded order %d as %s." % (a.index, a.status))
    if a.status == "placed" and a.filled_qty and a.filled_price:
        apply_fill(a.portfolio, cfg, rec["symbol"], rec["side"], a.filled_qty, a.filled_price, today)
        print("Added the fill to %s." % a.portfolio)
    elif a.status == "placed":
        print("When it fills, record it for trader-tax: ticket.py fill --symbol %s --side %s --qty Q --price P"
              % (rec["symbol"], rec["side"]))
    return 0


# NSE/BSE equity charges for simulated fills, per order leg. Rates as charged in Dec 2026 (STT, stamp duty, NSE
# transaction charge, SEBI fee, GST), the same stack as algo-lab's strategy/costs.py (itself from market-lab,
# github.com/heysanjeevv/market-lab, MIT). Brokerage and DP charge vary by broker: set yours in the config.
IN_CHARGES = {
    "brokerage_per_order": 20.0,   # Rs, flat cap per executed order
    "brokerage_pct": 0.03,         # % of order value, if lower than the cap (0 = always the flat fee)
    "stt_delivery_pct": 0.1,       # CNC: on the buy and the sell
    "stt_intraday_sell_pct": 0.025,  # MIS: sell side only
    "exchange_pct": {"NSE": 0.00297, "BSE": 0.00375},  # transaction charge, % of value
    "sebi_per_crore": 10.0,        # Rs per Rs 1 crore
    "stamp_delivery_buy_pct": 0.015,
    "stamp_intraday_buy_pct": 0.003,
    "gst_pct": 18.0,               # on brokerage + exchange + SEBI
    "dp_charge": 15.34,            # Rs per stock sold from delivery (CNC) per day, incl. GST (Zerodha's; varies)
    "slippage_pct": 0.02,          # market orders only, against you
}


def nse_charges(side, qty, price, product="CNC", exchange="NSE", rates=None):
    """Rupee charges for ONE executed order leg. Returns a dict with each part and "total"."""
    r = dict(IN_CHARGES)
    r.update(rates or {})
    value = float(qty) * float(price)
    delivery = str(product or "CNC").upper() != "MIS"
    flat, pct = float(r["brokerage_per_order"]), float(r["brokerage_pct"] or 0)
    brokerage = min(flat, value * pct / 100.0) if pct else flat
    if delivery:
        stt = value * float(r["stt_delivery_pct"]) / 100.0
    else:
        stt = value * float(r["stt_intraday_sell_pct"]) / 100.0 if side == "sell" else 0.0
    ex = r["exchange_pct"]
    ex_pct = float(ex.get(str(exchange or "NSE").upper(), ex.get("NSE", 0)) if isinstance(ex, dict) else ex)
    exchange_fee = value * ex_pct / 100.0
    sebi = value * float(r["sebi_per_crore"]) / 1e7
    stamp = value * float(r["stamp_delivery_buy_pct" if delivery else "stamp_intraday_buy_pct"]) / 100.0 \
        if side == "buy" else 0.0
    gst = (brokerage + exchange_fee + sebi) * float(r["gst_pct"]) / 100.0
    dp = float(r["dp_charge"]) if delivery and side == "sell" else 0.0
    parts = {"brokerage": brokerage, "stt": stt, "exchange": exchange_fee, "sebi": sebi, "stamp": stamp,
             "gst": gst, "dp": dp}
    parts = {k: round(v, 2) for k, v in parts.items()}
    parts["total"] = round(sum(parts.values()), 2)
    return parts


def sim_price(order, prices, cfg=None):
    """(fill price per share incl. charges, breakdown) for a simulated order.

    Base price: the limit price, else the quote moved by slippage_pct against you. Then the order's real NSE/BSE
    charges (nse_charges) are spread over its shares. A legacy "sim_cost_pct" in the config replaces all of
    that with a flat percent."""
    cfg = cfg or {}
    typ = str(order.get("type", "market")).lower()
    side = str(order.get("side", "")).lower()
    if typ == "limit":
        p = float(order["limit_price"])
    elif typ == "market":
        p = prices.get(str(order.get("symbol", "")).upper())
        if not p:
            raise TicketError("no price for %s in trader/prices.json to simulate the fill" % order.get("symbol"))
        p = float(p)
    else:
        raise TicketError("the simulator fills market and limit orders only, not %s" % typ)
    if cfg.get("sim_cost_pct") is not None:
        k = float(cfg["sim_cost_pct"]) / 100.0
        return round(p * (1 + k if side == "buy" else 1 - k), 4), {"model": "flat %s%%" % cfg["sim_cost_pct"]}
    rates = cfg.get("charges") or {}
    slip = float(rates.get("slippage_pct", IN_CHARGES["slippage_pct"])) if typ == "market" else 0.0
    base = p * (1 + slip / 100.0) if side == "buy" else p * (1 - slip / 100.0)
    qty = float(order["qty"])
    ch = nse_charges(side, qty, base, order.get("product") or "CNC",
                     order.get("exchange") or cfg.get("exchange") or "NSE", rates)
    per = ch["total"] / qty
    fill = base + per if side == "buy" else base - per
    ch.update({"model": "NSE/BSE charges", "base_price": round(base, 4), "slippage_pct": slip})
    return round(fill, 4), ch


def cmd_simulate(a):
    orders, cfg, risk, state, today = _load(a)
    if not cfg.get("paper", True):
        raise TicketError("simulate is for paper mode only; this config is LIVE (\"paper\": false)")
    order = _pick(orders, a.index)
    fp = fingerprint(order)
    rec = latest(state, fp, today)
    if not rec or rec.get("status") != "approved":
        raise TicketError("order %d has no yes recorded today; approve it first" % a.index)
    if order.get("qty") is None:
        raise TicketError("the simulator needs a share qty, not a notional amount")
    pdoc = read_json(a.prices, "prices", required=False) or {}
    prices = {str(k).upper(): v for k, v in (pdoc.get("prices", pdoc) if isinstance(pdoc, dict) else {}).items()}
    price, charges = sim_price(order, prices, cfg)
    apply_fill(a.portfolio, cfg, rec["symbol"], rec["side"], order["qty"], price, today)
    v, _ = risk_verdict(risk, fp, today)
    extra = {k: v[k] for k in ("product", "intent", "max_loss") if v and v.get(k) is not None}
    state["orders"].append({"at": now_iso(), "date": today, "index": a.index, "fingerprint": fp, **extra,
                            "symbol": rec["symbol"], "side": rec["side"], "plain": rec["plain"],
                            "status": "placed", "broker_order_id": "SIM-" + fp, "simulated": True,
                            "filled_qty": str(order["qty"]), "filled_price": price, "charges": charges})
    write_json(a.state, state)
    print("Simulated: %s, filled at %s per share incl. charges. Booked into %s."
          % (rec["plain"], price, a.portfolio))
    if charges.get("total") is not None:
        print("Charges: brokerage %(brokerage)s, STT %(stt)s, exchange %(exchange)s, SEBI %(sebi)s, stamp %(stamp)s, "
              "GST %(gst)s, DP %(dp)s = Rs %(total)s." % charges)
    return 0


def via_warnings(order, broker):
    """What the broker's API will do differently from the ticket."""
    out = []
    if order.get("stop_loss_stop_price") or order.get("take_profit_limit_price"):
        out.append("only the entry is sent: the stop is its own order (its own ticket and yes), the target an alert")
    typ = str(order.get("type", "market")).lower()
    if broker == "indmoney":
        if typ == "market":
            out.append("INDmoney sends market orders to NSE as a protected limit order")
        if typ == "stop":
            out.append("INDmoney has no stop-market: this goes as a smart trigger order with a limit 0.5% past the "
                       "stop, which may not fill in a fast fall (gap)")
        if str(order.get("time_in_force", "day")).lower() != "day":
            out.append("INDmoney takes DAY orders only; send will refuse this one")
    return out


def run_algolab(args, order, algo_lab=None, config_path="trader/config.json"):
    """Run algo-lab's agent with the order JSON on stdin. Returns (exit code, parsed stdout or None, stderr)."""
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    try:
        import algolab
    finally:
        sys.path.pop(0)
    argv = (["--algo-lab", algo_lab] if algo_lab else []) + list(args)
    try:
        cmd, d = algolab.command(argv, config_path=config_path)
    except algolab.AlgoLabError as e:
        return 2, None, str(e)
    p = subprocess.run(cmd, cwd=d, input=json.dumps(order), capture_output=True, text=True)
    try:
        doc = json.loads(p.stdout) if p.stdout.strip() else None
    except ValueError:
        doc = None
    return p.returncode, doc, p.stderr.strip()


def _error_text(err):
    try:
        return json.loads(err.splitlines()[-1]).get("error") or err
    except (ValueError, IndexError, AttributeError):
        return err or "no answer from algo-lab"


def cmd_send(a):
    orders, cfg, risk, state, today = _load(a)
    broker = algolab_broker(cfg)
    if not broker:
        raise TicketError("send is for brokers that go through algo-lab (indmoney, groww); \"broker\" here is %s"
                          % cfg.get("broker", "alpaca"))
    order = _pick(orders, a.index)
    fp = fingerprint(order)
    if a.dry_run:
        code, doc, err = run_algolab(["order", "build", "--broker", broker, "--fingerprint", fp], order,
                                     a.algo_lab, a.config)
        if code != 0 or doc is None:
            raise TicketError("algo-lab refused the order: %s" % _error_text(err))
        print("DRY RUN, nothing sent. %s would get %s with:" % (broker, doc.get("endpoint")))
        print(json.dumps(doc.get("request"), indent=2))
        for w in via_warnings(order, broker):
            print("note: " + w)
        return 0
    if cfg.get("paper", True):
        raise TicketError("this config is paper (\"paper\": true): use ticket.py simulate; send places REAL orders")
    rv, why = risk_verdict(risk, fp, today)
    if rv is None or rv.get("verdict") != "PASS":
        raise TicketError("order %d has no trader-risk PASS today: %s" % (
            a.index, why or "; ".join(rv.get("reasons", []))))
    rec = latest(state, fp, today)
    if not rec or rec.get("status") != "approved":
        raise TicketError("order %d has no yes recorded today (%s); approve it first" % (
            a.index, "already " + rec["status"] if rec else "none"))
    code, doc, err = run_algolab(["order", "send", "--broker", broker, "--fingerprint", fp, "--real"], order,
                                 a.algo_lab, a.config)
    new = {"at": now_iso(), "date": today, "index": a.index, "fingerprint": fp, "symbol": rec["symbol"],
           "side": rec["side"], "plain": rec["plain"], "broker": broker}
    for k in ("product", "intent", "max_loss"):
        if rv.get(k) is not None:
            new[k] = rv[k]
    if code == 0 and doc and doc.get("sent"):
        new.update(status="placed", broker_order_id=str(doc.get("order_id")), endpoint=doc.get("endpoint"),
                   request=doc.get("request"))
        state["orders"].append(new)
        write_json(a.state, state)
        print("Sent order %d to %s: %s. Broker order id %s." % (a.index, broker, rec["plain"], doc.get("order_id")))
        print("Check it: algolab.py order status --broker %s --id %s. When it fills, record it:" % (
            broker, doc.get("order_id")))
        print("ticket.py fill --symbol %s --side %s --qty Q --price P" % (rec["symbol"], rec["side"]))
        return 0
    new.update(status="failed", note=_error_text(err))
    state["orders"].append(new)
    write_json(a.state, state)
    print("Order %d was NOT placed: %s" % (a.index, new["note"]), file=sys.stderr)
    print("If algo-lab got as far as the broker, check the order book before trying again.", file=sys.stderr)
    return 1


def cmd_fill(a):
    cfg = read_json(a.config, "config", required=False) or {}
    date = a.date or datetime.date.today().isoformat()
    pf = apply_fill(a.portfolio, cfg, a.symbol, a.side, a.qty, a.price, date)
    print("Recorded %s %s %s at %s on %s. Cash now %s." % (a.side, a.qty, a.symbol.upper(),
                                                          _money(a.price), date, _money(pf["cash"])))
    return 0


def cmd_log(a):
    state = load_state(a.state)
    today = a.today or datetime.date.today().isoformat()
    rows = [r for r in state.get("orders", []) if a.all or rec_day(r) == today]
    if not rows:
        print("No decisions recorded%s." % ("" if a.all else " today"))
        return 1
    for r in rows:
        extra = (" id " + r["broker_order_id"]) if r.get("broker_order_id") else ""
        reply = (' reply "%s"' % r["reply"]) if r.get("reply") and r["status"] in ("approved", "declined") else ""
        print("%s  #%s %-9s %s%s%s" % (r.get("at"), r.get("index"), r.get("status"), r.get("plain"), reply, extra))
    placed = sum(1 for r in rows if r.get("status") == "placed")
    print("%d placed%s." % (placed, "" if a.all else " today"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Order tickets and your yes (trader-broker). Only send, after your yes, "
                                             "places an order (INDmoney/Groww through algo-lab).")
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--orders", default="trader/orders.json")
        p.add_argument("--config", default="trader/config.json")
        p.add_argument("--risk", default="trader/state/risk.json")
        p.add_argument("--state", default="trader/state/broker.json")
        p.add_argument("--today", help="YYYY-MM-DD (default: today)")

    p = sub.add_parser("show", help="render the tickets")
    common(p)
    p.add_argument("--index", type=int)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("approve", help="record the user's explicit yes for one order")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--reply", required=True, help="the user's reply, word for word")
    p = sub.add_parser("decline", help="record a no")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--reply")
    p = sub.add_parser("result", help="record what happened after the Allow once / Deny card")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--status", required=True, choices=["placed", "denied", "failed"])
    p.add_argument("--broker-id")
    p.add_argument("--note")
    p.add_argument("--filled-qty")
    p.add_argument("--filled-price")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p = sub.add_parser("simulate", help="paper mode: fill an approved order locally")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--prices", default="trader/prices.json")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p = sub.add_parser("send", help="LIVE INDmoney/Groww: send one approved order through algo-lab")
    common(p)
    p.add_argument("--index", type=int, required=True)
    p.add_argument("--dry-run", action="store_true", help="show the broker request, send nothing")
    p.add_argument("--algo-lab", help="algo-lab checkout (default: $ALGO_LAB_DIR or algo_lab_dir in the config)")
    p = sub.add_parser("fill", help="add a filled order to trader/portfolio.json")
    p.add_argument("--symbol", required=True)
    p.add_argument("--side", required=True, choices=["buy", "sell"])
    p.add_argument("--qty", required=True)
    p.add_argument("--price", required=True)
    p.add_argument("--date")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p.add_argument("--config", default="trader/config.json")
    p = sub.add_parser("log", help="today's decisions")
    p.add_argument("--state", default="trader/state/broker.json")
    p.add_argument("--today")
    p.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"show": cmd_show, "approve": cmd_approve, "decline": cmd_decline, "result": cmd_result,
                "simulate": cmd_simulate, "send": cmd_send, "fill": cmd_fill, "log": cmd_log}[a.cmd](a)
    except TicketError as e:
        print("ticket.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
