#!/usr/bin/env python3
"""Pre-trade risk check for trader-risk. Standard library only, no network.

Reads the proposed orders (trader/orders.json) and checks every one against
your rules (trader/config.json), your account (trader/portfolio.json) and
prices (trader/prices.json). Each order gets PASS or BLOCK with the reasons.
Orders are checked in file order as if each PASS had filled, so five buys
that are fine one by one but break the cash buffer together are caught.

    python3 check.py                       # the trader/ files, writes trader/state/risk.json
    python3 check.py --orders trader/orders.json --json
    python3 check.py --no-write            # check without recording the verdicts

What blocks an order:

  format        missing symbol or side, both or neither of qty / notional,
                notional on anything but a market day order (Alpaca's rule),
                a limit order without a limit price, unknown type
  asset         options (OCC symbols) unless "allow_options": true; crypto
                and anything that is not a stock or ETF
  blocked       a ticker on your "blocked" list
  size          under min_order_usd, over max_order_usd
  position      the stock would be over max_position_pct of the account
  cash          the buy would dip into your cash buffer, or need margin
  short         selling more than you hold, unless "allow_short": true
  duplicate     the same symbol and side twice in this batch, or already
                placed today (trader/state/broker.json)
  daily limit   more than max_orders_per_day orders placed today

India ("market": "IN" in the config): orders need a whole-share qty (no
notional), an "exchange" of NSE or BSE (default from the config), a
"product" of CNC (delivery; MIS intraday only with "allow_intraday": true),
type market / limit / stop (SL-M) / stop_limit (SL), time_in_force day or
ioc. F&O contracts are blocked. Prices must be dated today (prices.json
"as_of"), and limit/stop prices must sit on the tick: NSE's tiered tick for
that price (0.01 below Rs 250, 0.05 to 1,000, 0.10 to 5,000, 0.50 to 10,000,
1 to 20,000, 5 above; NSE circular of 15 Apr 2025), or "tick_size" if you set
one. Amounts are rupees; min_order / max_order work as aliases of the
*_usd keys.

Day trades (India, "product": "MIS" with "allow_intraday": true). An order
with "intent": "entry" (the default for MIS) opens a trade; "intent": "exit"
closes one (a stop-loss SL-M, a target or a square-off). Entries also block on:
  stop          no "stop_loss_stop_price", or one on the wrong side of entry
  max loss      qty x (entry - stop) over "max_loss_per_trade", measured
                from the worse of the order's price and the fresh quote
  reward:risk   target ("take_profit_limit_price") under "min_rr" x the risk
  day risk      today's placed entries' max loss plus this one over
                "daily_loss_limit"
  trades/day    more than "max_trades_per_day" intraday entries today
  time          outside "entry_window" (default 09:20-14:30 IST), at or after
                "mis_cutoff" (default 15:10), or the market closed
  short         a short entry (sell) unless "allow_short_intraday": true
Getting out is never blocked by a day limit: an exit skips the day-risk,
trades-per-day, time, cash, short and daily-order checks.

Exit code 0 when every order passes, 1 when any order is blocked.
The verdicts go to trader/state/risk.json with a fingerprint of each order,
so trader-broker only shows an order as ready if THIS exact order passed today.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

DEFAULTS = {
    "budget": None, "cash_buffer_pct": 10, "max_position_pct": 25, "max_order_usd": 2000,
    "min_order_usd": 5, "max_orders_per_day": 10, "paper": True, "blocked": [],
    "allow_options": False, "allow_margin": False, "allow_short": False,
}
ALPACA_FIELDS = ("symbol", "side", "qty", "notional", "type", "time_in_force", "limit_price",
                 "stop_price", "trail_price", "trail_percent", "extended_hours", "client_order_id",
                 "order_class", "take_profit_limit_price", "stop_loss_stop_price",
                 "stop_loss_limit_price", "advanced_instructions", "exchange", "product", "intent")
TYPES = {"market", "limit", "stop", "stop_limit", "trailing_stop"}
TIFS = {"day", "gtc", "opg", "cls", "ioc", "fok"}
OCC = re.compile(r"^[A-Z]{1,6}\d{6}[CP]\d{8}$")
TICKER = re.compile(r"^[A-Z]{1,5}([.\-][A-Z]{1,2})?$")
CENT = 0.005
IN_TYPES = {"market", "limit", "stop", "stop_limit"}  # MARKET, LIMIT, SL-M, SL
IN_TIFS = {"day", "ioc"}
IN_SYMBOL = re.compile(r"^([A-Z0-9][A-Z0-9&\-]{0,19}|\d{6})$")  # NSE symbol (M&M, BAJAJ-AUTO) or BSE code
IN_FNO = re.compile(r"\d{2}[A-Z]{3}.*(CE|PE|FUT)$")
# NSE capital-market tick by price from 15 Apr 2025 (NSE circular CMTR67133). NSE re-sets each stock's tick
# monthly from the previous month's close, so near a band edge the broker's tick wins.
NSE_TICKS = ((250.0, 0.01), (1000.0, 0.05), (5000.0, 0.10), (10000.0, 0.50), (20000.0, 1.00), (float("inf"), 5.00))


def nse_tick(price):
    for top, tick in NSE_TICKS:
        if price <= top:
            return tick
    return NSE_TICKS[-1][1]


DAY_DEFAULTS = {"entry_window": ["09:20", "14:30"], "mis_cutoff": "15:10", "max_trades_per_day": 5}


class RiskError(Exception):
    pass


def read_json(path, what, required=True):
    if not path or not os.path.exists(path):
        if required:
            raise RiskError("no %s at %s" % (what, path))
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as e:
        raise RiskError("%s is not valid JSON: %s" % (path, e))


def fingerprint(order):
    """Same function in trader-broker/ticket.py: the exact order that was checked."""
    core = {k: order[k] for k in ALPACA_FIELDS if k in order and order[k] is not None}
    blob = json.dumps(core, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _money(x, cur="$"):
    return cur + "{:,.2f}".format(float(x)).replace(".00", "")


def account(cfg, portfolio, prices):
    """Starting account: cash and position values. No portfolio = a fresh
    account funded with the budget."""
    warnings = []
    if portfolio is None:
        budget = _f(cfg.get("budget"))
        if not budget:
            raise RiskError("no trader/portfolio.json and no budget in the config: "
                            "nothing to check the orders against")
        return {"cash": budget, "shares": {}, "values": {}}, warnings
    cash = _f(portfolio.get("cash"))
    if cash is None:
        raise RiskError("portfolio.json needs a \"cash\" number")
    shares, values = {}, {}
    for p in portfolio.get("positions", []):
        t = str(p.get("ticker") or p.get("symbol") or "").upper()
        if not t:
            continue
        n = _f(p.get("shares", p.get("qty")))
        if n is None:
            n = sum(_f(l.get("shares")) or 0 for l in p.get("lots", []))
        shares[t] = shares.get(t, 0) + n
        if prices.get(t):
            values[t] = shares[t] * prices[t]
        else:
            basis = sum(_f(l.get("cost")) or 0 for l in p.get("lots", []))
            values[t] = basis
            warnings.append("no price for %s: valued at its cost basis %s" % (t, _money(basis)))
    return {"cash": cash, "shares": shares, "values": values}, warnings


def placed_today(state, today):
    """Orders recorded as placed today by trader-broker."""
    out = []
    for rec in (state or {}).get("orders", []):
        if rec.get("status") == "placed" and str(rec.get("date") or str(rec.get("at", ""))[:10]) == today:
            out.append(rec)
    return out


def _hm(s):
    h, m = str(s).split(":")[:2]
    return int(h) * 60 + int(m)


def ist_now():
    """HH:MM and the weekday in India (UTC+05:30), from the system clock."""
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(hours=5, minutes=30)
    return now.strftime("%H:%M"), now.weekday()


def intraday_checks(o, c, sym, side, qty, ref, quote, day_state, now_hm, weekday):
    """Reasons to block an MIS entry, and its max loss (None when it cannot be worked out)."""
    reasons = []
    stop = _f(o.get("stop_loss_stop_price"))
    target = _f(o.get("take_profit_limit_price"))
    q = _f(qty) or 0
    long_ = side == "buy"
    if side == "sell" and not c.get("allow_short_intraday"):
        reasons.append("short: a short intraday entry (sell first); set \"allow_short_intraday\": true to allow it")
    worst = ref
    if ref and quote:
        worst = max(ref, quote) if long_ else min(ref, quote)
    risk_ps = None
    if stop is None:
        reasons.append("stop: a day trade needs a stop (stop_loss_stop_price); plan one with /trader-exit")
    elif worst:
        risk_ps = (worst - stop) if long_ else (stop - worst)
        if risk_ps <= 0:
            reasons.append("stop: %s is not %s the entry %s" % (_num(stop), "below" if long_ else "above",
                                                                  _num(worst)))
            risk_ps = None
    max_loss = round(q * risk_ps, 2) if risk_ps else None
    cap = _f(c.get("max_loss_per_trade"))
    if max_loss is not None and cap and max_loss > cap + CENT:
        reasons.append("max loss: %s shares x %s to the stop = Rs %s, over your Rs %s max loss per trade"
                       % (_num(q), _num(round(risk_ps, 2)), _num(max_loss), _num(cap)))
    min_rr = _f(c.get("min_rr"))
    if min_rr and risk_ps:
        if target is None:
            reasons.append("reward:risk: no target (take_profit_limit_price) to measure against your %s minimum"
                           % _num(min_rr))
        else:
            rr = ((target - worst) if long_ else (worst - target)) / risk_ps
            if rr < min_rr - 1e-9:
                reasons.append("reward:risk: %.2f, under your %s minimum" % (rr, _num(min_rr)))
    limit = _f(c.get("daily_loss_limit"))
    if limit and max_loss is not None and day_state["risk"] + max_loss > limit + CENT:
        reasons.append("day risk: Rs %s already at risk today plus Rs %s is over your Rs %s daily loss limit"
                       % (_num(round(day_state["risk"], 2)), _num(max_loss), _num(limit)))
    cap_n = int(c.get("max_trades_per_day") or 0)
    if cap_n and day_state["trades"] >= cap_n:
        reasons.append("trades/day: %d intraday entries today, your limit is %d" % (day_state["trades"], cap_n))
    lo, hi = (c.get("entry_window") or DAY_DEFAULTS["entry_window"])[:2]
    cutoff = c.get("mis_cutoff") or DAY_DEFAULTS["mis_cutoff"]
    n = _hm(now_hm)
    if weekday is not None and weekday >= 5:
        reasons.append("time: the market is closed (weekend)")
    elif n < _hm("09:15") or n >= _hm("15:30"):
        reasons.append("time: the market is closed at %s IST (09:15-15:30)" % now_hm)
    elif n >= _hm(cutoff):
        reasons.append("time: %s IST is at or after the %s intraday cutoff; no new MIS entries" % (now_hm, cutoff))
    elif not (_hm(lo) <= n <= _hm(hi)):
        reasons.append("time: %s IST is outside your %s-%s entry window" % (now_hm, lo, hi))
    return reasons, max_loss


def check(orders, cfg, portfolio=None, prices=None, state=None, today=None, prices_as_of=None, now=None):
    """Pure function. Returns {"results": [...], "pass": n, "block": n, "warnings": [...]}.
    now: "HH:MM" India time for the day-trade time checks (default: the system clock)."""
    c = dict(DAY_DEFAULTS)
    c.update(DEFAULTS)
    c.update(cfg or {})
    for k in ("min_order", "max_order"):
        if k in (cfg or {}):
            c[k + "_usd"] = cfg[k]
    india = str(c.get("market", "US")).upper() == "IN"
    cur = "\u20b9" if india else "$"

    def money(x):
        return _money(x, cur)
    prices = {str(k).upper(): float(v) for k, v in (prices or {}).items() if _f(v)}
    today = today or datetime.date.today().isoformat()
    acct, top_warn = account(c, portfolio, prices)
    blocked = {str(b).upper() for b in c.get("blocked") or []}
    done_today = placed_today(state, today)
    count_today = len([r for r in done_today if r.get("intent") != "exit"])
    day_state = {"risk": sum(_f(r.get("max_loss")) or 0 for r in done_today if r.get("intent") == "entry"),
                 "trades": sum(1 for r in done_today if r.get("intent") == "entry")}
    if now:
        now_hm, weekday = now, datetime.date.fromisoformat(today).weekday()
    else:
        now_hm, weekday = ist_now()
    placed_keys = {(str(r.get("symbol", "")).upper(), r.get("side")) for r in done_today}
    seen = set()
    results = []
    if not c.get("paper", True):
        top_warn.append("LIVE account (\"paper\": false): these orders use real money")

    for i, o in enumerate(orders, 1):
        reasons, warns = [], []
        sym = str(o.get("symbol", "")).strip().upper()
        side = str(o.get("side", "")).strip().lower()
        typ = str(o.get("type", "market")).strip().lower()
        tif = str(o.get("time_in_force", "day")).strip().lower()
        qty, notional = o.get("qty"), o.get("notional")
        value = None
        prod_ = str(o.get("product") or "CNC").upper() if india else ""
        day_trade = prod_ == "MIS"
        intent = str(o.get("intent") or ("entry" if day_trade else "")).lower()
        exiting = day_trade and intent == "exit"
        max_loss = None
        if day_trade and intent not in ("entry", "exit"):
            reasons.append("format: intent must be entry or exit, got %r" % o.get("intent"))

        # format
        if not sym:
            reasons.append("format: no symbol")
        if side not in ("buy", "sell"):
            reasons.append("format: side must be buy or sell, got %r" % o.get("side"))
        if (qty is None) == (notional is None):
            reasons.append("format: give exactly one of qty or notional")
        for k in ("qty", "notional", "limit_price", "stop_price"):
            if o.get(k) is not None:
                v = _f(o.get(k))
                if v is None or v <= 0:
                    reasons.append("format: %s must be a positive number, got %r" % (k, o.get(k)))
                elif not isinstance(o.get(k), str):
                    warns.append("send %s as a string (\"%s\"), the way place_stock_order types it"
                                 % (k, o.get(k)))
        if typ not in TYPES:
            reasons.append("format: unknown order type %r" % typ)
        if tif not in TIFS:
            reasons.append("format: unknown time_in_force %r" % tif)
        if india:
            exch = str(o.get("exchange") or c.get("exchange") or "NSE").upper()
            prod = str(o.get("product") or "CNC").upper()
            if notional is not None:
                reasons.append("format: NSE/BSE take a whole-share qty, not a rupee amount (notional)")
            if qty is not None and _f(qty) and _f(qty) != int(_f(qty)):
                reasons.append("format: qty must be whole shares on NSE/BSE, got %r" % qty)
            if exch not in ("NSE", "BSE"):
                reasons.append("asset: exchange must be NSE or BSE, got %r (F&O is not supported)" % exch)
            if prod == "MIS" and not c.get("allow_intraday"):
                reasons.append("format: product MIS is intraday; set \"allow_intraday\": true to allow it")
            elif prod not in ("CNC", "MIS"):
                reasons.append("format: product must be CNC (delivery) or MIS (intraday), got %r" % prod)
            if typ not in IN_TYPES:
                reasons.append("format: %r orders are not used on NSE/BSE (market, limit, stop, stop_limit)" % typ)
            if tif not in IN_TIFS:
                reasons.append("format: time_in_force on NSE/BSE is day or ioc, got %r" % tif)
            for k in ("limit_price", "stop_price"):
                v = _f(o.get(k))
                tick = _f(c.get("tick_size")) or (nse_tick(v) if v else 0.01)
                if v and abs(v / tick - round(v / tick)) > 1e-6:
                    reasons.append("format: %s %s is not a multiple of the %s tick" % (k, o[k], _num(tick)))
        elif notional is not None and (typ != "market" or tif != "day"):
            reasons.append("format: a notional (dollar) order must be a market order with time_in_force day")
        if typ in ("limit", "stop_limit") and o.get("limit_price") is None:
            reasons.append("format: a %s order needs a limit_price" % typ)
        if typ in ("stop", "stop_limit") and o.get("stop_price") is None:
            reasons.append("format: a %s order needs a stop_price" % typ)
        if o.get("extended_hours") and not (typ == "limit" and tif == "day"):
            reasons.append("format: extended hours needs a limit order with time_in_force day")
        if o.get("order_class") or o.get("advanced_instructions"):
            warns.append("advanced order (%s): check every leg before you say yes"
                         % (o.get("order_class") or "advanced_instructions"))

        # asset
        if india:
            if sym and (IN_FNO.search(sym) or not IN_SYMBOL.match(sym)):
                reasons.append("asset: %s does not look like an NSE symbol or BSE scrip code; "
                               "cash equities only (no F&O)" % sym)
        elif sym and OCC.match(sym.replace(" ", "")):
            if not c.get("allow_options"):
                reasons.append("asset: %s is an option contract; options are off "
                               "(\"allow_options\": false)" % sym)
            else:
                warns.append("option order: options can lose 100%% of what you pay")
        elif sym and ("/" in sym or not TICKER.match(sym)):
            reasons.append("asset: %s does not look like a US stock or ETF ticker; "
                           "this pack trades stocks and ETFs only" % sym)

        # blocked list
        if sym in blocked:
            reasons.append("blocked: %s is on your blocked list" % sym)

        # dollar value of the order
        ref = None
        if typ in ("limit", "stop_limit"):
            ref = _f(o.get("limit_price"))
        elif typ == "stop":
            ref = _f(o.get("stop_price"))
        if ref is None:
            ref = prices.get(sym)
            if ref and india and str(prices_as_of or "")[:10] != today:
                reasons.append("price: prices.json is dated %s, not today; refresh the quotes before "
                               "sizing a market order" % (str(prices_as_of)[:10] if prices_as_of else "nowhere"))
        if notional is not None and _f(notional):
            value = _f(notional)
        elif qty is not None and _f(qty):
            if ref:
                value = _f(qty) * ref
            else:
                reasons.append("price: no price for %s to size a %s-share order; add it to "
                               "trader/prices.json (trader-alerts: alerts.py quote %s --write)"
                               % (sym, qty, sym))

        if value is not None:
            if value < float(c.get("min_order_usd") or 0) - CENT:
                reasons.append("size: %s is under your %s minimum order"
                               % (money(value), money(c["min_order_usd"])))
            if c.get("max_order_usd") and value > float(c["max_order_usd"]) + CENT:
                reasons.append("size: %s is over your %s max order"
                               % (money(value), money(c["max_order_usd"])))

        # account effects, simulated in order
        cash = acct["cash"]
        held = acct["shares"].get(sym, 0.0)
        held_value = acct["values"].get(sym, 0.0)
        total = cash + sum(acct["values"].values())
        buffer_usd = total * float(c.get("cash_buffer_pct") or 0) / 100.0
        if day_trade and value is not None and not exiting:
            r2, max_loss = intraday_checks(o, c, sym, side, qty, ref, prices.get(sym), day_state, now_hm, weekday)
            reasons.extend(r2)
        if value is not None and side == "buy" and not exiting:
            after_cash = cash - value
            if after_cash < -CENT and not c.get("allow_margin"):
                reasons.append("cash: needs %s but only %s cash; that would be margin (borrowed money)"
                               % (money(value), money(cash)))
            elif after_cash < buffer_usd - CENT:
                reasons.append("cash: leaves %s cash, under your %s%% buffer of %s"
                               % (money(max(after_cash, 0)), _pct(c["cash_buffer_pct"]), money(buffer_usd)))
            pos_after = held_value + value
            limit = total * float(c.get("max_position_pct") or 100) / 100.0
            if total > 0 and pos_after > limit + CENT:
                reasons.append("position: %s would be %s, %.1f%% of the %s account, over your %s%% cap"
                               % (sym, money(pos_after), 100.0 * pos_after / total, money(total),
                                  _pct(c["max_position_pct"])))
        if side == "sell" and sym and not day_trade:
            if qty is not None and _f(qty):
                over = _f(qty) > held + 1e-9
            elif value is not None:
                over = value > held_value + CENT
            else:
                over = held <= 0
            if over and not c.get("allow_short"):
                reasons.append("short: selling more %s than you hold (%s shares); short selling is off"
                               % (sym, _num(held)))

        # duplicates and the daily limit
        key = (sym, side)
        if key in seen:
            reasons.append("duplicate: a second %s %s in this batch" % (side, sym))
        if key in placed_keys and not day_trade:
            reasons.append("duplicate: a %s %s was already placed today" % (side, sym))
        passed_so_far = sum(1 for r in results if r["verdict"] == "PASS" and r.get("intent") != "exit")
        cap_n = int(c.get("max_orders_per_day") or 0)
        if cap_n and not exiting and count_today + passed_so_far >= cap_n:
            reasons.append("daily limit: %d placed today plus %d passed earlier in this batch, "
                           "your limit is %d a day" % (count_today, passed_so_far, cap_n))
        seen.add(key)

        verdict = "BLOCK" if reasons else "PASS"
        if verdict == "PASS" and day_trade and not exiting:
            day_state["trades"] += 1
            day_state["risk"] += max_loss or 0
            acct["cash"] -= value or 0  # the entry ties up cash until it is squared off
        if verdict == "PASS" and value is not None and not day_trade:
            if side == "buy":
                acct["cash"] -= value
                acct["values"][sym] = acct["values"].get(sym, 0.0) + value
                if ref:
                    acct["shares"][sym] = held + value / ref
            else:
                acct["cash"] += value
                acct["values"][sym] = max(acct["values"].get(sym, 0.0) - value, 0.0)
                if qty is not None:
                    acct["shares"][sym] = held - _f(qty)
                elif ref:
                    acct["shares"][sym] = held - value / ref
        results.append({
            "index": i, "symbol": sym, "side": side,
            "amount": money(_f(notional) or 0) if notional is not None else ("%s shares" % qty),
            "value_usd": round(value, 2) if value is not None else None,
            "fingerprint": fingerprint(o), "verdict": verdict,
            "reasons": reasons, "warnings": warns,
        })
        if day_trade:
            results[-1].update({"product": "MIS", "intent": intent, "max_loss": max_loss})

    return {
        "date": today,
        "market": "IN" if india else "US",
        "currency": cur,
        "paper": bool(c.get("paper", True)),
        "results": results,
        "pass": sum(1 for r in results if r["verdict"] == "PASS"),
        "block": sum(1 for r in results if r["verdict"] == "BLOCK"),
        "warnings": top_warn,
        "cash_after": round(acct["cash"], 2),
    }


def _pct(x):
    x = float(x)
    return str(int(x)) if x == int(x) else ("%.2f" % x)


def _num(x):
    x = float(x)
    return str(int(x)) if x == int(x) else ("%.4f" % x).rstrip("0")


def report(res):
    lines = []
    for w in res["warnings"]:
        lines.append("WARNING: " + w)
    if res["warnings"]:
        lines.append("")
    for r in res["results"]:
        lines.append("%-5s #%d %s %s %s" % (r["verdict"], r["index"], r["side"], r["symbol"], r["amount"]))
        for x in r["reasons"]:
            lines.append("        - " + x)
        for x in r["warnings"]:
            lines.append("        ~ " + x)
    lines.append("")
    lines.append("%d passed, %d blocked. Cash after the passed orders: %s (%s account)."
                 % (res["pass"], res["block"], _money(res["cash_after"], res.get("currency", "$")), "paper" if res["paper"] else "LIVE"))
    if res["block"]:
        lines.append("Blocked orders do not go to the broker. Fix the order or your rules, then check again.")
    else:
        lines.append("Every order passed. trader-broker still asks you yes or no for each one.")
    lines.append("Education and tooling, not financial advice.")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check proposed orders against your limits (trader-risk).")
    ap.add_argument("--orders", default="trader/orders.json")
    ap.add_argument("--config", default="trader/config.json")
    ap.add_argument("--portfolio", default="trader/portfolio.json",
                    help="your account; if missing, a fresh account funded with the budget")
    ap.add_argument("--prices", default="trader/prices.json")
    ap.add_argument("--state", default="trader/state/broker.json", help="what trader-broker placed today")
    ap.add_argument("--today", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--now", help="HH:MM India time for the day-trade time checks (default: the clock)")
    ap.add_argument("--out", default="trader/state/risk.json", help="where the verdicts are recorded")
    ap.add_argument("--no-write", action="store_true", help="do not record the verdicts")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        doc = read_json(a.orders, "orders file (run trader-budget or trader-rebalance first)")
        orders = doc.get("orders", doc) if isinstance(doc, dict) else doc
        if not isinstance(orders, list) or not orders:
            raise RiskError("no orders in %s" % a.orders)
        cfg = read_json(a.config, "config", required=False) or {}
        portfolio = read_json(a.portfolio, "portfolio", required=False)
        pdoc = read_json(a.prices, "prices", required=False) or {}
        prices = pdoc.get("prices", pdoc) if isinstance(pdoc, dict) else {}
        state = read_json(a.state, "broker state", required=False)
        res = check(orders, cfg, portfolio, prices, state, a.today, pdoc.get("as_of"), a.now)
        if pdoc.get("as_of"):
            res["prices_as_of"] = pdoc["as_of"]
        if not a.no_write:
            d = os.path.dirname(a.out)
            if d:
                os.makedirs(d, exist_ok=True)
            rec = dict(res)
            rec["checked_at"] = datetime.datetime.now().replace(microsecond=0).isoformat()
            rec["orders_file"] = a.orders
            with open(a.out, "w", encoding="utf-8") as fh:
                json.dump(rec, fh, indent=2)
                fh.write("\n")
    except RiskError as e:
        print("check.py: %s" % e, file=sys.stderr)
        return 1
    print(json.dumps(res, indent=2) if a.json else report(res))
    return 1 if res["block"] else 0


if __name__ == "__main__":
    sys.exit(main())
