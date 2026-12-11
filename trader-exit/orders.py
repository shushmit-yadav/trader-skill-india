#!/usr/bin/env python3
"""Turn a day-trade plan (trader/plan.json) into proposed NSE intraday orders. Standard library only.

    python3 orders.py                         # trader/plan.json -> trader/orders.json
    python3 orders.py --limit                 # enter with a limit at the plan's entry, not at market
    python3 orders.py --plan P --out O --exchange BSE

It writes two MIS orders, as proposals for /trader-risk and /trader-broker (nothing is placed):
  1. the entry ("intent": "entry"): buy for a long, sell for a short, carrying the plan's stop as
     stop_loss_stop_price and its target as take_profit_limit_price, so trader-risk can check the
     max loss, reward:risk and the day limits on it;
  2. the protective stop ("intent": "exit"): an SL-M order the other way at the stop, to place right
     after the entry fills. NSE brokers have no bracket order for stocks, so the stop is its own order.
The target and the square-off are watched by /trader-alerts (alerts.py add --symbol S --above T).
"""

import argparse
import json
import os
import sys


class OrdersError(Exception):
    pass


def money(x):
    return "%.2f" % float(x)


def build(plan, limit=False, exchange="NSE"):
    for k in ("symbol", "direction", "entry", "stop", "target", "qty"):
        if plan.get(k) in (None, ""):
            raise OrdersError("plan.json has no %s; run the plan step again" % k)
    if plan["direction"] not in ("long", "short"):
        raise OrdersError("direction must be long or short, got %r" % plan["direction"])
    qty = int(plan["qty"])
    if qty < 1:
        raise OrdersError("the plan sizes 0 shares")
    side = "buy" if plan["direction"] == "long" else "sell"
    back = "sell" if side == "buy" else "buy"
    sym = str(plan["symbol"]).upper()
    entry = {"symbol": sym, "exchange": exchange, "side": side, "qty": str(qty),
             "type": "limit" if limit else "market", "time_in_force": "day", "product": "MIS", "intent": "entry",
             "stop_loss_stop_price": money(plan["stop"]), "take_profit_limit_price": money(plan["target"])}
    if limit:
        entry["limit_price"] = money(plan["entry"])
    stop = {"symbol": sym, "exchange": exchange, "side": back, "qty": str(qty), "type": "stop",
            "stop_price": money(plan["stop"]), "time_in_force": "day", "product": "MIS", "intent": "exit"}
    return {"source": "trader-exit plan", "day": plan.get("day"), "square_off": plan.get("square_off"),
            "note": "Proposals only. Place the stop (order 2) right after the entry fills. Flat by %s IST."
                    % (plan.get("square_off") or "15:00"),
            "orders": [entry, stop]}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Day-trade plan -> proposed MIS orders (trader-exit).")
    ap.add_argument("--plan", default="trader/plan.json")
    ap.add_argument("--out", default="trader/orders.json")
    ap.add_argument("--limit", action="store_true", help="limit entry at the plan's price")
    ap.add_argument("--exchange", default="NSE", choices=["NSE", "BSE"])
    a = ap.parse_args(argv)
    try:
        if not os.path.exists(a.plan):
            raise OrdersError("no %s: plan the trade first (algolab.py plan ... --out %s)" % (a.plan, a.plan))
        with open(a.plan, encoding="utf-8") as fh:
            plan = json.load(fh)
        doc = build(plan, a.limit, a.exchange)
    except (OrdersError, ValueError) as e:
        print("orders.py: %s" % e, file=sys.stderr)
        return 1
    d = os.path.dirname(a.out)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    e, s = doc["orders"]
    print("1. %s %s %s at %s, MIS (stop %s, target %s)" % (e["side"].upper(), e["qty"], e["symbol"],
          e.get("limit_price", "market"), e["stop_loss_stop_price"], e["take_profit_limit_price"]))
    print("2. %s %s %s SL-M at %s, MIS, after the entry fills" % (s["side"].upper(), s["qty"], s["symbol"],
                                                                 s["stop_price"]))
    print("Written to %s. Next: /trader-risk, then /trader-broker. Not financial advice." % a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
