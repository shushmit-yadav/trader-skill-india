#!/usr/bin/env python3
"""Price alerts and the NYSE clock for trader-alerts. Standard library only.

    python3 alerts.py clock                          # is the NYSE open? next open / close
    python3 alerts.py holidays --refresh             # load NSE's newest holiday list (India)
    python3 alerts.py quote AAPL KO --write          # quotes -> trader/prices.json
    python3 alerts.py quote --holdings --write       # every ticker in your portfolio and targets
    python3 alerts.py add --symbol AAPL --above 350  # rules live in trader/alerts.json
    python3 alerts.py add --symbol BAC --stop 50
    python3 alerts.py add --symbol KO --pct 3
    python3 alerts.py add --opening-bell
    python3 alerts.py check                          # rings what hit, once; exit 1 if nothing rang
    python3 alerts.py list
    python3 alerts.py reset aapl-above-350

Rule types:
  above         the price is at or above "price" (a target)
  below / stop  the price is at or below "price" (a stop or a dip to buy)
  pct_move      the price moved "pct" percent or more from the previous close
                (or from "ref" if you give one); "direction": "up" or "down"
  opening_bell  the NYSE opened today (rings once per trading day)

An above / below alert rings ONCE and then stays quiet until you reset it,
unless the rule has "rearm": true (it re-arms when the price crosses back).
A pct_move alert rings at most once per day.

Quotes (free, delayed, for alerts only, never for placing orders):
  yahoo   https://query1.finance.yahoo.com/v8/finance/chart/AAPL (unofficial
          JSON, one request per ticker; the default)
  stooq   https://stooq.com/q/l/?s=aapl.us&f=sd2t2ohlcv&h&e=csv (Stooq's free
          CSV; it answered 404 on 2026-10-13, kept for when it is back)
  --offline DIR reads DIR/<source>-<TICKER>.json|csv instead of the network.

NYSE calendar: the 2026 and 2027 holidays and 1:00 p.m. early closes as
published at https://www.nyse.com/markets/hours-calendars (read 2026-10-13).
Outside those years the clock says the holiday list is unknown.

India (--market IN, or "market": "IN" in trader/config.json): the NSE clock,
09:15 to 15:30 IST (UTC+05:30, no daylight saving), with the 2026 trading
holidays from NSE's own holiday master (CM segment, read 2026-11-04). Later
years: "alerts.py holidays --refresh" downloads NSE's list (or --from-file a
saved copy) into trader/state/nse_holidays.json, which the clock then reads;
until then it says the year's holidays are unknown. The
Diwali Muhurat session is listed but its timings are set by NSE circular each
year. Prices are in rupees. Quotes: --source file reads trader/prices.json,
written by Claude from your INDmoney or Kite connector (the preferred way);
--source yahoo asks Yahoo for SYMBOL.NS (or .BO with "exchange": "BSE").
"""

import argparse
import csv
import datetime
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (compatible; trader-skill-india/1.0; +https://github.com/shushmit-yadav/trader-skill-india)"
PAUSE = 0.5  # seconds between requests: be polite to free endpoints

NYSE_HOLIDAYS = {
    "2026-01-01": "New Year's Day",
    "2026-01-19": "Martin Luther King, Jr. Day",
    "2026-02-16": "Washington's Birthday",
    "2026-04-03": "Good Friday",
    "2026-05-25": "Memorial Day",
    "2026-06-19": "Juneteenth National Independence Day",
    "2026-07-03": "Independence Day (observed)",
    "2026-09-07": "Labor Day",
    "2026-11-26": "Thanksgiving Day",
    "2026-12-25": "Christmas Day",
    "2027-01-01": "New Year's Day",
    "2027-01-18": "Martin Luther King, Jr. Day",
    "2027-02-15": "Washington's Birthday",
    "2027-03-26": "Good Friday",
    "2027-05-31": "Memorial Day",
    "2027-06-18": "Juneteenth National Independence Day (observed)",
    "2027-07-05": "Independence Day (observed)",
    "2027-09-06": "Labor Day",
    "2027-11-25": "Thanksgiving Day",
    "2027-12-24": "Christmas Day (observed)",
}
NYSE_EARLY_CLOSE = {  # 1:00 p.m. ET
    "2026-11-27": "day after Thanksgiving",
    "2026-12-24": "Christmas Eve",
    "2027-11-26": "day after Thanksgiving",
}
CALENDAR_YEARS = (2026, 2027)
OPEN = datetime.time(9, 30)
CLOSE = datetime.time(16, 0)
EARLY = datetime.time(13, 0)

# NSE capital market segment, https://www.nseindia.com/api/holiday-master?type=trading (read 2026-11-04)
NSE_HOLIDAYS = {
    "2026-01-15": "Municipal Corporation Election - Maharashtra",
    "2026-01-26": "Republic Day",
    "2026-02-15": "Mahashivratri",
    "2026-03-03": "Holi",
    "2026-03-21": "Id-Ul-Fitr (Ramadan Eid)",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id",
    "2026-06-26": "Muharram",
    "2026-08-15": "Independence Day",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-08": "Diwali Laxmi Pujan",
    "2026-11-10": "Diwali-Balipratipada",
    "2026-11-24": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2026-12-25": "Christmas",
}
NSE_SPECIAL = {"2026-11-08": "Muhurat trading session (Diwali); timings are set by NSE circular"}
NSE_YEARS = {2026}  # grows when a newer holiday list is loaded (alerts.py holidays --refresh / --from-file)
NSE_CACHE = "trader/state/nse_holidays.json"
NSE_HOLIDAY_API = "https://www.nseindia.com/api/holiday-master?type=trading"
NSE_OPEN = datetime.time(9, 15)
NSE_CLOSE = datetime.time(15, 30)
IST = datetime.timedelta(hours=5, minutes=30)
MARKETS = {
    "US": {"exchange": "NYSE", "city": "New York", "currency": "$", "holidays": NYSE_HOLIDAYS,
           "years": CALENDAR_YEARS, "site": "nyse.com"},
    "IN": {"exchange": "NSE", "city": "Mumbai", "currency": "\u20b9", "holidays": NSE_HOLIDAYS,
           "years": NSE_YEARS, "site": "nseindia.com"},
}


class AlertError(Exception):
    pass


# ---------------------------------------------------------------- time

def _nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(weeks=n - 1)


def eastern_offset(utc):
    """Hours from UTC for New York: -4 in daylight time, -5 otherwise.
    DST runs from 2:00 a.m. on the second Sunday of March to 2:00 a.m. on the
    first Sunday of November (US rule since 2007)."""
    y = utc.year
    start = datetime.datetime.combine(_nth_sunday(y, 3, 2), datetime.time(7, 0))   # 2:00 EST
    end = datetime.datetime.combine(_nth_sunday(y, 11, 1), datetime.time(6, 0))    # 2:00 EDT
    naive = utc.replace(tzinfo=None)
    return -4 if start <= naive < end else -5


def to_eastern(utc):
    return utc.replace(tzinfo=None) + datetime.timedelta(hours=eastern_offset(utc))


def eastern_to_utc(local):
    for off in (-4, -5):
        utc = local - datetime.timedelta(hours=off)
        if eastern_offset(utc) == off:
            return utc
    return local + datetime.timedelta(hours=5)


def to_local(utc, market="US"):
    return utc.replace(tzinfo=None) + IST if market == "IN" else to_eastern(utc)


def parse_now(text, market="US"):
    """ISO time -> naive UTC. A time without an offset is the market's local time (New York or IST)."""
    if not text:
        return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)
    t = text.strip().replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise AlertError("--now wants an ISO time like 2026-10-13T09:31 (New York) or ...Z (UTC)")
    if dt.tzinfo is None:
        return dt - IST if market == "IN" else eastern_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def trading_day(d, market="US"):
    """(is_trading_day, reason). Weekends and the exchange's holiday list."""
    m = MARKETS[market]
    if d.weekday() >= 5:
        return False, "weekend"
    name = m["holidays"].get(d.isoformat())
    if name:
        return False, "%s holiday: %s" % (m["exchange"], name)
    return True, ""


def session(d, market="US"):
    """(open_time, close_time) in local exchange time, or None if closed all day."""
    ok, _ = trading_day(d, market)
    if not ok:
        return None
    if market == "IN":
        return NSE_OPEN, NSE_CLOSE
    return OPEN, (EARLY if d.isoformat() in NYSE_EARLY_CLOSE else CLOSE)


def market_status(now_utc, market="US"):
    m = MARKETS[market]
    local = to_local(now_utc, market)
    d = local.date()
    ok, reason = trading_day(d, market)
    st = {"market": market, "exchange": m["exchange"], "city": m["city"], "currency": m["currency"],
          "now_local": local.strftime("%Y-%m-%d %H:%M"), "date": d.isoformat(),
          "weekday": local.strftime("%A"), "calendar_known": d.year in m["years"],
          "open": False, "reason": reason,
          "early_close": NYSE_EARLY_CLOSE.get(d.isoformat()) if market == "US" else None}
    if market == "US":
        st["now_new_york"] = st["now_local"]
    if market == "IN" and d.isoformat() in NSE_SPECIAL:
        st["special_session"] = NSE_SPECIAL[d.isoformat()]
    s = session(d, market)
    if s:
        o, c = s
        st["opens"], st["closes"] = o.strftime("%H:%M"), c.strftime("%H:%M")
        if o <= local.time() < c:
            st["open"] = True
            st["reason"] = "regular session"
        elif local.time() < o:
            st["reason"] = "before the open"
        else:
            st["reason"] = "after the close"
    # next open
    nd = d if (s and local.time() < s[0]) else d + datetime.timedelta(days=1)
    for _ in range(15):
        nxt = session(nd, market)
        if nxt:
            st["next_open"] = "%s %s" % (nd.isoformat(), nxt[0].strftime("%H:%M"))
            break
        nd += datetime.timedelta(days=1)
    return st


# ---------------------------------------------------------------- quotes

def stooq_url(sym):
    return "https://stooq.com/q/l/?s=%s.us&f=sd2t2ohlcv&h&e=csv" % sym.lower().replace(".", "-")


def yahoo_url(sym, suffix=""):
    """suffix ".NS" (NSE) or ".BO" (BSE) for India; US share classes use a dash (BRK-B)."""
    s = urllib.parse.quote(sym.upper()) + suffix if suffix else sym.upper().replace(".", "-")
    return "https://query1.finance.yahoo.com/v8/finance/chart/%s?range=1d&interval=1d" % s


def parse_stooq(text, sym):
    """Symbol,Date,Time,Open,High,Low,Close,Volume -> quote. N/D means no data."""
    rows = list(csv.DictReader(io.StringIO(text.strip())))
    if not rows:
        raise AlertError("Stooq returned no rows for %s" % sym)
    r = {k.strip().lower(): (v or "").strip() for k, v in rows[0].items() if k}
    close = r.get("close", "")
    if not close or close.upper() == "N/D":
        raise AlertError("Stooq has no data for %s (check the ticker)" % sym)

    def f(k):
        v = r.get(k, "")
        try:
            return float(v)
        except ValueError:
            return None
    return {"symbol": sym.upper(), "price": float(close), "open": f("open"), "high": f("high"),
            "low": f("low"), "prev_close": None, "time": ("%s %s" % (r.get("date", ""), r.get("time", ""))).strip(),
            "source": "stooq"}


def parse_yahoo(text, sym):
    try:
        data = json.loads(text)
        res = data["chart"]["result"]
    except (ValueError, KeyError, TypeError):
        raise AlertError("Yahoo returned something unexpected for %s" % sym)
    if not res:
        err = (data.get("chart") or {}).get("error") or {}
        raise AlertError("Yahoo has no data for %s: %s" % (sym, err.get("description", "unknown ticker")))
    m = res[0].get("meta", {})
    price = m.get("regularMarketPrice")
    if price is None:
        raise AlertError("Yahoo has no price for %s" % sym)
    t = m.get("regularMarketTime")
    when = (datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if t else "")
    q = (res[0].get("indicators", {}).get("quote") or [{}])[0]
    opens = [x for x in (q.get("open") or []) if x is not None]
    return {"symbol": sym.upper(), "price": float(price), "open": opens[-1] if opens else None,
            "high": m.get("regularMarketDayHigh"), "low": m.get("regularMarketDayLow"),
            "prev_close": m.get("previousClose") or m.get("chartPreviousClose"), "time": when,
            "currency": m.get("currency"), "source": "yahoo"}


def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise AlertError("%s answered HTTP %d" % (url.split("?")[0], e.code))
    except urllib.error.URLError as e:
        raise AlertError("could not reach %s: %s" % (url.split("/")[2], e.reason))


def file_quotes(symbols, path, today):
    """Quotes from a prices.json that Claude wrote from a broker connector."""
    doc = _read(path, None)
    if not doc:
        raise AlertError("no %s: fetch quotes with your connector's quote tool and write it first" % path)
    prices, detail = doc.get("prices", {}), doc.get("detail", {})
    quotes, errors = {}, []
    if str(doc.get("as_of", ""))[:10] != today:
        errors.append("%s is from %s, not today: refresh it from your connector" % (path, doc.get("as_of") or "an unknown date"))
    for sym in symbols:
        sym = sym.upper()
        if prices.get(sym) is None:
            errors.append("no price for %s in %s" % (sym, path))
            continue
        d = detail.get(sym, {})
        quotes[sym] = {"symbol": sym, "price": float(prices[sym]), "prev_close": d.get("prev_close"),
                       "time": d.get("time") or doc.get("as_of", ""), "source": doc.get("source") or "file"}
    return quotes, errors


def get_quotes(symbols, source="yahoo", offline=None, pause=PAUSE, suffix=""):
    """{SYM: quote} and [errors]. One request per ticker, with a pause between."""
    quotes, errors = {}, []
    for i, sym in enumerate(symbols):
        sym = sym.upper()
        try:
            if offline:
                ext = "csv" if source == "stooq" else "json"
                path = os.path.join(offline, "%s-%s.%s" % (source, sym, ext))
                if not os.path.exists(path):
                    raise AlertError("no offline quote file %s" % path)
                with open(path, encoding="utf-8") as fh:
                    text = fh.read()
            else:
                if i and pause:
                    time.sleep(pause)
                text = fetch(stooq_url(sym) if source == "stooq" else yahoo_url(sym, suffix))
            quotes[sym] = parse_stooq(text, sym) if source == "stooq" else parse_yahoo(text, sym)
        except AlertError as e:
            errors.append(str(e))
    return quotes, errors


def write_prices(path, quotes, now_utc, source):
    old = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                old = json.load(fh)
        except (ValueError, OSError):
            old = {}
    prices = dict(old.get("prices", {}))
    detail = dict(old.get("detail", {}))
    for s, q in quotes.items():
        prices[s] = q["price"]
        detail[s] = {"prev_close": q.get("prev_close"), "time": q.get("time"), "source": q.get("source")}
    doc = {"as_of": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "source": source,
           "note": "Delayed quotes for alerts and sizing checks. Your broker's price is the one that fills.",
           "prices": prices, "detail": detail}
    _write(path, doc)
    return doc


def _write(path, doc):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")


def _read(path, default):
    if not path or not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError as e:
        raise AlertError("%s is not valid JSON: %s" % (path, e))


# ---------------------------------------------------------------- rules

PRICE_TYPES = {"above", "below", "stop", "target", "pct_move", "opening_bell"}


def validate(rule):
    t = rule.get("type")
    if t not in PRICE_TYPES:
        raise AlertError("rule %s: unknown type %r" % (rule.get("id"), t))
    if t != "opening_bell" and not rule.get("symbol"):
        raise AlertError("rule %s needs a symbol" % rule.get("id"))
    if t in ("above", "below", "stop", "target") and not isinstance(rule.get("price"), (int, float)):
        raise AlertError("rule %s needs a numeric price" % rule.get("id"))
    if t == "pct_move" and not isinstance(rule.get("pct"), (int, float)):
        raise AlertError("rule %s needs a numeric pct" % rule.get("id"))


def evaluate(rules, quotes, status, state, now_utc):
    """Pure function. Returns (rings, new_state). Each ring: {id, symbol, message}."""
    state = json.loads(json.dumps(state or {}))
    rung = state.setdefault("rung", {})
    today = status["date"]
    cur = status.get("currency", "$")
    rings = []
    for r in rules:
        validate(r)
        rid = r.get("id") or "%s-%s" % (r.get("symbol", "market"), r["type"])
        typ = {"stop": "below", "target": "above"}.get(r["type"], r["type"])
        if typ == "opening_bell":
            if status["open"] and rung.get(rid, "")[:10] != today:
                rings.append({"id": rid, "symbol": "", "message": "Opening bell: the %s is open (%s %s)%s."
                              % (status.get("exchange", "NYSE"), status.get("now_local", status.get("now_new_york")),
                                 status.get("city", "New York"), (", early close at 1:00 p.m. today, "
                                                          + status["early_close"]) if status.get("early_close") else "")})
                rung[rid] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            continue
        sym = r["symbol"].upper()
        q = quotes.get(sym)
        if not q:
            continue
        p = q["price"]
        if typ in ("above", "below"):
            hit = p >= r["price"] if typ == "above" else p <= r["price"]
            if hit and rid not in rung:
                word = "at or above" if typ == "above" else "at or below"
                label = {"stop": "stop", "target": "target"}.get(r["type"], typ)
                rings.append({"id": rid, "symbol": sym, "message": "%s %s %s%.2f is %s your %s %s%s%s."
                              % (sym, "is" if status["open"] else "last", cur, p, word, label, cur, _n(r["price"]),
                                 (" (" + r["note"] + ")") if r.get("note") else "")})
                rung[rid] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            elif not hit and rid in rung and r.get("rearm"):
                del rung[rid]
        elif typ == "pct_move":
            ref = r.get("ref") or q.get("prev_close") or q.get("open")
            if not ref:
                continue
            move = 100.0 * (p / float(ref) - 1)
            want = r.get("direction")
            hit = abs(move) >= r["pct"] and (not want or (want == "up") == (move > 0))
            if hit and rung.get(rid, "")[:10] != today:
                rings.append({"id": rid, "symbol": sym, "message": "%s moved %+.2f%% to %s%.2f (from %s%.2f)."
                              % (sym, move, cur, p, cur, float(ref))})
                rung[rid] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    state["last_check"] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    return rings, state


def _n(x):
    x = float(x)
    return str(int(x)) if x == int(x) else "%.2f" % x


# ---------------------------------------------------------------- commands

def holdings(a):
    syms = []
    pf = _read(a.portfolio, {})
    for p in pf.get("positions", []):
        syms.append(str(p.get("ticker") or p.get("symbol") or "").upper())
    tg = _read(a.targets, {})
    for w in tg.get("weights", []) if isinstance(tg, dict) else []:
        syms.append(str(w.get("ticker") or w.get("symbol") or "").upper())
    return [s for s in syms if s]


def _dedupe(items):
    out = []
    for s in items:
        if s and s not in out:
            out.append(s)
    return out


def market_of(a):
    """--market, else "market" in trader/config.json, else US. India also loads a saved NSE holiday list."""
    m = getattr(a, "market", None) or (_read("trader/config.json", {}) or {}).get("market") or "US"
    m = str(m).upper()
    if m not in MARKETS:
        raise AlertError("unknown market %r (US or IN)" % m)
    if m == "IN":
        load_nse_cache(getattr(a, "holidays_file", None) or NSE_CACHE)
    return m


# ---------------------------------------------------------------- NSE holiday list

def parse_holiday_master(doc):
    """{ISO date: name} from NSE's holiday-master JSON (capital market segment, "CM")."""
    rows = (doc or {}).get("CM") if isinstance(doc, dict) else None
    if not isinstance(rows, list) or not rows:
        raise AlertError("no CM (capital market) rows in the NSE holiday list")
    out = {}
    for r in rows:
        try:
            d = datetime.datetime.strptime(str(r["tradingDate"]).strip(), "%d-%b-%Y").date()
        except (KeyError, ValueError):
            raise AlertError("unreadable tradingDate in the NSE holiday list: %r" % r.get("tradingDate"))
        out[d.isoformat()] = str(r.get("description") or "holiday").strip()
    return out


def merge_nse_holidays(hols):
    """Add a loaded list to the clock. A year counts as known once any of its holidays is loaded."""
    for d, name in hols.items():
        NSE_HOLIDAYS.setdefault(d, name)
        NSE_YEARS.add(int(d[:4]))


def load_nse_cache(path):
    doc = _read(path, None)
    if doc:
        merge_nse_holidays(doc.get("holidays") or {})
    return doc


def fetch_holiday_master(timeout=20):
    """NSE's site wants a browser session: open the home page for its cookies, then ask the API."""
    import http.cookiejar
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    hdrs = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/131.0 Safari/537.36", "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-IN,en;q=0.9", "Referer": "https://www.nseindia.com/resources/exchange-communication-holidays"}
    try:
        opener.open(urllib.request.Request("https://www.nseindia.com/", headers=hdrs), timeout=timeout).read()
        time.sleep(1)
        with opener.open(urllib.request.Request(NSE_HOLIDAY_API, headers=hdrs), timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise AlertError("NSE answered HTTP %d for the holiday list; save it from %s in a browser and use "
                         "--from-file" % (e.code, NSE_HOLIDAY_API))
    except (urllib.error.URLError, ValueError) as e:
        raise AlertError("could not read NSE's holiday list (%s); save it from %s in a browser and use "
                         "--from-file" % (getattr(e, "reason", e), NSE_HOLIDAY_API))


def cmd_holidays(a):
    a.market = "IN"
    if a.refresh or a.from_file:
        doc = _read(a.from_file, None) if a.from_file else fetch_holiday_master()
        if not doc:
            raise AlertError("no holiday list in %s" % a.from_file)
        hols = parse_holiday_master(doc)
        years = sorted({int(d[:4]) for d in hols})
        old = _read(a.holidays_file, {}) or {}
        keep = dict(old.get("holidays") or {})
        keep.update(hols)
        rec = {"source": a.from_file or NSE_HOLIDAY_API, "fetched": datetime.date.today().isoformat(),
               "years": sorted(set(old.get("years") or []) | set(years)), "holidays": dict(sorted(keep.items()))}
        d = os.path.dirname(a.holidays_file)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(a.holidays_file, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, indent=2)
            fh.write("\n")
        print("Saved %d NSE holidays for %s to %s." % (len(hols), ", ".join(map(str, years)), a.holidays_file))
    market_of(a)
    year = a.year or to_local(parse_now(a.now, "IN"), "IN").year
    rows = [(d, n) for d, n in sorted(NSE_HOLIDAYS.items()) if d.startswith(str(year))]
    known = year in NSE_YEARS
    if a.json:
        print(json.dumps({"year": year, "known": known, "holidays": dict(rows)}, indent=2))
        return 0 if known else 1
    if not known:
        print("NSE %d holiday list: not loaded. NSE publishes it by circular, usually in December. Run "
              "alerts.py holidays --refresh once it is out (or --from-file with the saved JSON)." % year)
        return 1
    print("NSE trading holidays %d (capital market):" % year)
    for d, n in rows:
        wd = datetime.date.fromisoformat(d).strftime("%a")
        print("  %s %s  %s%s" % (d, wd, n, "  (weekend)" if wd in ("Sat", "Sun") else ""))
    return 0


def suffix_of(market):
    if market != "IN":
        return ""
    exch = str((_read("trader/config.json", {}) or {}).get("exchange") or "NSE").upper()
    return ".BO" if exch == "BSE" else ".NS"


def quotes_for(a, syms, market, now):
    if a.source == "file":
        return file_quotes(syms, a.prices_in, to_local(now, market).date().isoformat())
    return get_quotes(syms, a.source, a.offline, suffix=suffix_of(market))


def cmd_clock(a):
    mk = market_of(a)
    st = market_status(parse_now(a.now, mk), mk)
    if a.json:
        print(json.dumps(st, indent=2))
    else:
        print("%s %s (%s): %s %s, %s." % (st["city"], st["now_local"], st["weekday"], st["exchange"],
                                          "OPEN" if st["open"] else "closed", st["reason"]))
        if st.get("special_session"):
            print("Special session today: %s." % st["special_session"])
        if st.get("opens"):
            print("Today's session: %s to %s%s." % (st["opens"], st["closes"],
                                                    (" (early close: %s)" % st["early_close"]) if st.get("early_close") else ""))
        if not st["open"] and st.get("next_open"):
            print("Next open: %s %s." % (st["next_open"], st["city"]))
        if not st["calendar_known"]:
            print("Holiday list covers %s only: check %s for this date."
                  % (" and ".join(map(str, MARKETS[mk]["years"])), MARKETS[mk]["site"]))
    return 0 if st["open"] else 1


def cmd_quote(a):
    syms = _dedupe([s.upper() for s in a.symbols] + (holdings(a) if a.holdings else []))
    if not syms:
        raise AlertError("which tickers? alerts.py quote AAPL KO, or --holdings")
    mk = market_of(a)
    now = parse_now(a.now, mk)
    cur = MARKETS[mk]["currency"]
    quotes, errors = quotes_for(a, syms, mk, now)
    if a.write and quotes:
        write_prices(a.write, quotes, now, a.source)
    if a.json:
        print(json.dumps({"quotes": quotes, "errors": errors}, indent=2))
    else:
        for s in syms:
            q = quotes.get(s)
            if q:
                chg = ""
                if q.get("prev_close"):
                    chg = " (%+.2f%% vs prev close %s%.2f)" % (100.0 * (q["price"] / q["prev_close"] - 1), cur,
                                                                q["prev_close"])
                print("%-6s %s%.2f%s  %s  [%s]" % (s, cur, q["price"], chg, q.get("time", ""), q["source"]))
        for e in errors:
            print("error: " + e)
        if a.write and quotes:
            print("Wrote %d price(s) to %s." % (len(quotes), a.write))
        print("Quotes are delayed and for alerts only. Your broker's price is the one that fills.")
    return 0 if quotes else 1


def cmd_check(a):
    doc = _read(a.rules, None)
    if not doc or not doc.get("rules"):
        raise AlertError("no rules in %s: add one with alerts.py add --symbol AAPL --above 350" % a.rules)
    rules = doc["rules"]
    mk = market_of(a)
    now = parse_now(a.now, mk)
    status = market_status(now, mk)
    syms = _dedupe([str(r.get("symbol", "")).upper() for r in rules if r.get("type") != "opening_bell"])
    quotes, errors = (quotes_for(a, syms, mk, now) if syms else ({}, []))
    state = _read(a.state, {})
    rings, state = evaluate(rules, quotes, status, state, now)
    if not a.no_write:
        _write(a.state, state)
        if quotes and a.source != "file":
            write_prices(a.prices_out, quotes, now, a.source)
    if a.json:
        print(json.dumps({"market": status, "rings": rings, "errors": errors,
                          "quotes": {s: q["price"] for s, q in quotes.items()}}, indent=2))
    else:
        print("%s %s (%s %s, %s)." % (status["exchange"], "OPEN" if status["open"] else "closed",
                                      status["now_local"], status["city"], status["reason"]))
        for r in rings:
            print("ALERT " + r["message"])
        if not rings:
            print("Nothing hit. %d rule(s) watched." % len(rules))
        for e in errors:
            print("error: " + e)
        if rings:
            print("An alert is information, not an order. To act on one, size it (trader-budget or "
                  "trader-rebalance), check it (trader-risk) and say yes to it (trader-broker).")
    return 0 if rings else 1


def cmd_add(a):
    doc = _read(a.rules, {"rules": []})
    doc.setdefault("rules", [])
    if a.opening_bell:
        rule = {"id": a.id or "opening-bell", "type": "opening_bell"}
    else:
        if not a.symbol:
            raise AlertError("--symbol is required (or --opening-bell)")
        sym = a.symbol.upper()
        if a.above is not None:
            rule = {"type": "above", "price": a.above}
        elif a.below is not None:
            rule = {"type": "below", "price": a.below}
        elif a.stop is not None:
            rule = {"type": "stop", "price": a.stop}
        elif a.pct is not None:
            rule = {"type": "pct_move", "pct": a.pct}
            if a.direction:
                rule["direction"] = a.direction
        else:
            raise AlertError("give one of --above, --below, --stop or --pct")
        val = rule.get("price", rule.get("pct"))
        rule = dict({"id": a.id or ("%s-%s-%s" % (sym.lower(), rule["type"], _n(val)))}, symbol=sym, **rule)
        if a.rearm:
            rule["rearm"] = True
        if a.note:
            rule["note"] = a.note
    validate(rule)
    if any(r.get("id") == rule["id"] for r in doc["rules"]):
        raise AlertError("a rule with id %s already exists" % rule["id"])
    doc["rules"].append(rule)
    _write(a.rules, doc)
    print("Added %s: %s" % (rule["id"], json.dumps(rule)))
    return 0


def cmd_list(a):
    doc = _read(a.rules, {"rules": []})
    state = _read(a.state, {})
    if not doc.get("rules"):
        print("No rules yet.")
        return 1
    for r in doc["rules"]:
        rid = r.get("id")
        rung = state.get("rung", {}).get(rid)
        print("%-24s %s%s" % (rid, json.dumps({k: v for k, v in r.items() if k != "id"}),
                              ("  (rang %s)" % rung) if rung else ""))
    return 0


def cmd_reset(a):
    state = _read(a.state, {})
    if a.id not in state.get("rung", {}):
        print("%s has not rung (nothing to reset)." % a.id)
        return 1
    del state["rung"][a.id]
    _write(a.state, state)
    print("Re-armed %s." % a.id)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Price alerts and the NYSE clock (trader-alerts).")
    sub = ap.add_subparsers(dest="cmd")

    def net(p):
        p.add_argument("--market", choices=["US", "IN", "us", "in"], help="default: \"market\" in trader/config.json, else US")
        p.add_argument("--source", default="yahoo", choices=["yahoo", "stooq", "file"],
                       help="file = read --prices-in (quotes your connector wrote)")
        p.add_argument("--prices-in", default="trader/prices.json")
        p.add_argument("--offline", metavar="DIR", help="read <source>-<TICKER>.json|csv files, no network")
        p.add_argument("--now", help="pretend it is this time (ISO; no offset = New York time)")
        p.add_argument("--json", action="store_true")

    p = sub.add_parser("clock", help="is the NYSE (or NSE) open?")
    p.add_argument("--market", choices=["US", "IN", "us", "in"])
    p.add_argument("--now")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("holidays", help="list NSE holidays, or load a newer list (--refresh / --from-file)")
    p.add_argument("--year", type=int)
    p.add_argument("--refresh", action="store_true", help="download NSE's holiday master now")
    p.add_argument("--from-file", metavar="PATH", help="a holiday-master JSON saved from nseindia.com")
    p.add_argument("--holidays-file", default=NSE_CACHE, help="where the loaded list is kept")
    p.add_argument("--now")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("quote", help="latest delayed quotes")
    net(p)
    p.add_argument("symbols", nargs="*")
    p.add_argument("--holdings", action="store_true", help="add tickers from your portfolio and targets")
    p.add_argument("--portfolio", default="trader/portfolio.json")
    p.add_argument("--targets", default="trader/targets.json")
    p.add_argument("--write", nargs="?", const="trader/prices.json", metavar="PATH",
                   help="save to prices.json (default trader/prices.json)")
    p = sub.add_parser("check", help="check every rule, ring what hit")
    net(p)
    p.add_argument("--rules", default="trader/alerts.json")
    p.add_argument("--state", default="trader/state/alerts.json")
    p.add_argument("--prices-out", default="trader/prices.json")
    p.add_argument("--no-write", action="store_true")
    p = sub.add_parser("add", help="add a rule")
    p.add_argument("--rules", default="trader/alerts.json")
    p.add_argument("--symbol")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--above", type=float)
    g.add_argument("--below", type=float)
    g.add_argument("--stop", type=float)
    g.add_argument("--pct", type=float)
    g.add_argument("--opening-bell", action="store_true")
    p.add_argument("--direction", choices=["up", "down"])
    p.add_argument("--rearm", action="store_true")
    p.add_argument("--note")
    p.add_argument("--id")
    p = sub.add_parser("list", help="list the rules")
    p.add_argument("--rules", default="trader/alerts.json")
    p.add_argument("--state", default="trader/state/alerts.json")
    p = sub.add_parser("reset", help="re-arm a rule that rang")
    p.add_argument("id")
    p.add_argument("--state", default="trader/state/alerts.json")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"clock": cmd_clock, "holidays": cmd_holidays, "quote": cmd_quote, "check": cmd_check, "add": cmd_add,
                "list": cmd_list, "reset": cmd_reset}[a.cmd](a)
    except AlertError as e:
        print("alerts.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
