#!/usr/bin/env python3
"""Quarterly results for NSE/BSE companies, for trader-analyst. Standard library only.

    python3 india.py TCS INFY RELIANCE
    python3 india.py TCS --metrics trader/metrics.json    # rows for trader-screener
    python3 india.py TCS --json
    python3 india.py TCS --offline tests/fixtures/indianapi

Source: IndianAPI (indianapi.in), GET /historical_stats?stock_name=<SYMBOL>&stats=quarter_results.
It is a third-party aggregator, not the exchange, and says its data comes "as is".
Your own key goes in the INDIANAPI_KEY environment variable, never in a file
or the chat. The base URL depends on your plan: INDIANAPI_BASE, or
"indianapi_base" in trader/config.json (default https://stock.indianapi.in).

Figures are in rupees crore, as reported (Sales, Operating Profit, Net Profit,
EPS in Rs). "Operating Profit" here is before depreciation and other income
(OPM), so operating_margin is not the US EBIT margin. Growth compares the
latest quarter with the same quarter a year earlier; TTM sums the last four.
Offline: --offline DIR reads DIR/quarter_results-<SYMBOL>.json.
"""

import argparse
import calendar
import datetime as _dt
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

UA = "trader-skill-india/1.0 (+https://github.com/shushmit-yadav/trader-skill-india)"
DEFAULT_BASE = "https://stock.indianapi.in"
CRORE = 10 ** 7
SOURCE = "IndianAPI quarter_results (rupees crore, as reported)"


class IndiaError(Exception):
    pass


def base_url(config="trader/config.json"):
    if os.environ.get("INDIANAPI_BASE"):
        return os.environ["INDIANAPI_BASE"].rstrip("/")
    try:
        with open(config, encoding="utf-8") as fh:
            return str(json.load(fh).get("indianapi_base") or DEFAULT_BASE).rstrip("/")
    except (OSError, ValueError):
        return DEFAULT_BASE


def fetch_quarters(symbol, offline=None, base=DEFAULT_BASE):
    if offline:
        path = os.path.join(offline, "quarter_results-%s.json" % symbol)
        if not os.path.isfile(path):
            raise IndiaError("offline: no file %s" % path)
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    key = os.environ.get("INDIANAPI_KEY")
    if not key:
        raise IndiaError("set INDIANAPI_KEY to your IndianAPI key (in your shell, not in the chat)")
    url = "%s/historical_stats?%s" % (base, urllib.parse.urlencode(
        {"stock_name": symbol, "stats": "quarter_results"}))
    req = urllib.request.Request(url, headers={"User-Agent": UA, "X-Api-Key": key})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise IndiaError("IndianAPI answered HTTP %d for %s%s" % (
            e.code, symbol, " (out of credits or rate limited)" if e.code == 429 else ""))
    except urllib.error.URLError as e:
        raise IndiaError("could not reach IndianAPI: %s" % e.reason)
    except ValueError:
        raise IndiaError("IndianAPI sent something that is not JSON for %s" % symbol)


def month_end(label):
    """"Sep 2026" -> "2026-09-30"."""
    d = _dt.datetime.strptime(label, "%b %Y")
    return "%04d-%02d-%02d" % (d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def pct(a, b):
    if a is None or b in (None, 0):
        return None
    return round(100.0 * (a - b) / abs(b), 1)


def analyse(data):
    """{"rows": newest first, "ttm": {...}} from a quarter_results object."""
    if not isinstance(data, dict) or not isinstance(data.get("Sales"), dict):
        raise IndiaError("no quarterly Sales in the response (wrong symbol, or the API changed)")
    line = {k: data.get(k) or {} for k in ("Sales", "Operating Profit", "Net Profit", "EPS in Rs")}
    ends = sorted(line["Sales"], key=month_end, reverse=True)
    by_end = {month_end(q): q for q in ends}

    def val(item, q):
        v = line[item].get(q) if q else None
        return float(v) if isinstance(v, (int, float)) else None

    rows = []
    for q in ends:
        e = month_end(q)
        y = _dt.date.fromisoformat(e)
        prior = by_end.get(month_end("%s %d" % (q.split()[0], y.year - 1)))
        sales, op, ni, eps = (val(k, q) for k in ("Sales", "Operating Profit", "Net Profit", "EPS in Rs"))
        rows.append({"quarter": q, "end": e, "sales_cr": sales, "operating_profit_cr": op,
                     "net_profit_cr": ni, "eps": eps,
                     "operating_margin": round(100.0 * op / sales, 1) if op is not None and sales else None,
                     "net_margin": round(100.0 * ni / sales, 1) if ni is not None and sales else None,
                     "sales_yoy": pct(sales, val("Sales", prior)),
                     "net_profit_yoy": pct(ni, val("Net Profit", prior)),
                     "eps_yoy": pct(eps, val("EPS in Rs", prior))})
    ttm = {}
    last4 = rows[:4]
    if len(last4) == 4:
        for k in ("sales_cr", "net_profit_cr", "eps"):
            if all(r[k] is not None for r in last4):
                ttm[k] = round(sum(r[k] for r in last4), 2)
    return {"rows": rows, "ttm": ttm}


def metrics_row(symbol, result, name=None):
    """Same keys as facts.py so trader-screener rules work unchanged; money in rupees."""
    cur = result["rows"][0] if result["rows"] else {}
    t = result["ttm"]
    return {"ticker": symbol, "name": name or symbol, "market": "IN", "currency": "INR",
            "period_end": cur.get("end"),
            "revenue_ttm": t["sales_cr"] * CRORE if "sales_cr" in t else None,
            "net_income_ttm": t["net_profit_cr"] * CRORE if "net_profit_cr" in t else None,
            "eps_ttm": t.get("eps"),
            "revenue_growth_yoy": cur.get("sales_yoy"), "eps_growth_yoy": cur.get("eps_yoy"),
            "net_income_growth_yoy": cur.get("net_profit_yoy"),
            "gross_margin": None, "operating_margin": cur.get("operating_margin"),
            "net_margin": cur.get("net_margin"), "source": SOURCE}


def _c(v):
    return "" if v is None else "{:,.0f}".format(v)


def _p(v):
    return "" if v is None else "%+.1f%%" % v


def render(symbol, result, quarters=6):
    out = ["%s, quarterly results (rupees crore, %s)" % (symbol, SOURCE.split(" (")[0]),
           "%-9s %10s %8s %10s %8s %8s %7s %7s" % ("quarter", "sales", "yoy", "net profit", "yoy", "EPS", "OPM", "NPM")]
    for r in result["rows"][:quarters]:
        out.append("%-9s %10s %8s %10s %8s %8s %7s %7s" % (
            r["quarter"], _c(r["sales_cr"]), _p(r["sales_yoy"]), _c(r["net_profit_cr"]), _p(r["net_profit_yoy"]),
            "" if r["eps"] is None else "%.2f" % r["eps"],
            "" if r["operating_margin"] is None else "%.1f%%" % r["operating_margin"],
            "" if r["net_margin"] is None else "%.1f%%" % r["net_margin"]))
    t = result["ttm"]
    if t:
        out.append("TTM: sales %s cr, net profit %s cr, EPS %s" % (_c(t.get("sales_cr")), _c(t.get("net_profit_cr")),
                                                                  t.get("eps")))
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Quarterly results for NSE/BSE companies (trader-analyst, India).")
    ap.add_argument("symbols", nargs="+", help="NSE symbols, e.g. TCS INFY")
    ap.add_argument("--metrics", metavar="FILE", help="merge a row per symbol into this JSON (trader-screener reads it)")
    ap.add_argument("--quarters", type=int, default=6)
    ap.add_argument("--offline", metavar="DIR")
    ap.add_argument("--config", default="trader/config.json")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    base = base_url(a.config)
    results, rows, errors = {}, [], []
    for s in [x.upper() for x in a.symbols]:
        try:
            results[s] = analyse(fetch_quarters(s, a.offline, base))
            rows.append(metrics_row(s, results[s]))
        except IndiaError as e:
            errors.append("%s: %s" % (s, e))
    if a.json:
        print(json.dumps({"results": results, "metrics": rows, "errors": errors}, indent=2))
    else:
        for s, r in results.items():
            print(render(s, r, a.quarters))
            print()
        for e in errors:
            print("error: " + e, file=sys.stderr)
        if results:
            print("Reported numbers from a third-party aggregator; check the company's filing on NSE/BSE "
                  "before relying on one. Not financial advice.")
    if a.metrics and rows:
        existing = {}
        if os.path.isfile(a.metrics):
            with open(a.metrics, encoding="utf-8") as fh:
                existing = {r["ticker"]: r for r in json.load(fh).get("companies", [])}
        for r in rows:
            existing[r["ticker"]] = r
        folder = os.path.dirname(a.metrics)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(a.metrics, "w", encoding="utf-8") as fh:
            json.dump({"as_of": _dt.date.today().isoformat(),
                       "companies": sorted(existing.values(), key=lambda r: r["ticker"])}, fh, indent=2)
            fh.write("\n")
        if not a.json:
            print("wrote %s (%d companies)" % (a.metrics, len(existing)))
    return 0 if results and not errors else (1 if results else 2)


if __name__ == "__main__":
    sys.exit(main())
