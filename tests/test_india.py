"""India mode ("market": "IN"): budget -> risk -> broker with connectors and paper simulation."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, ROOT, FIX

size = load("trader-budget", "size")
check = load("trader-risk", "check")
ticket = load("trader-broker", "ticket")
alerts = load("trader-alerts", "alerts")
india = load("trader-analyst", "india")
news = load("trader-news", "news")
screen = load("trader-screener", "screen")
rebalance = load("trader-rebalance", "rebalance")
lots = load("trader-tax", "lots")
IA = os.path.join(FIX, "indianapi")

TODAY = "2026-11-04"
PRICES_PATH = os.path.join(FIX, "india", "prices.json")
WEIGHTS = {"RELIANCE": 40, "TCS": 30, "HDFCBANK": 30}
with open(os.path.join(ROOT, "trader-budget", "config.india.example.json")) as fh:
    CFG = json.load(fh)
with open(PRICES_PATH) as fh:
    PRICES = json.load(fh)["prices"]


def cfg(**over):
    c = dict(CFG)
    c.update(over)
    return c


def order(**over):
    o = {"symbol": "TCS", "exchange": "NSE", "side": "buy", "qty": "3", "type": "market",
         "time_in_force": "day", "product": "CNC"}
    o.update(over)
    return {k: v for k, v in o.items() if v is not None}


def why(o, c=None, as_of=TODAY):
    r = check.check([o], c or cfg(), prices=PRICES, today=TODAY, prices_as_of=as_of)["results"][0]
    return r["verdict"], " | ".join(r["reasons"])


class Budget(unittest.TestCase):
    def test_rupees_whole_shares_and_india_order_shape(self):
        r = size.size(size.parse_weights(WEIGHTS), cfg(max_position_pct=40), prices=PRICES)
        self.assertTrue(r["whole_shares"])
        self.assertEqual({p["ticker"]: p["shares"] for p in r["positions"]},
                         {"RELIANCE": 26, "TCS": 9, "HDFCBANK": 28})
        self.assertEqual((r["invested"], r["idle"]), (90000, 0))
        orders = size.orders_from(r)
        self.assertEqual(orders[0], {"symbol": "RELIANCE", "side": "buy", "exchange": "NSE", "product": "CNC",
                                     "qty": "26", "type": "market", "time_in_force": "day",
                                     "why": orders[0]["why"]})
        self.assertTrue(all("notional" not in o for o in orders))
        self.assertIn("₹", size.report(r, orders))

    def test_fractional_true_is_ignored_and_prices_are_required(self):
        with self.assertRaises(size.SizeError) as e:
            size.size(size.parse_weights(WEIGHTS), cfg(fractional=True), prices={})
        self.assertIn("INDmoney or Kite", str(e.exception))

    def test_min_order_alias(self):
        self.assertEqual(size.size(size.parse_weights(WEIGHTS), cfg(min_order=500), prices=PRICES)["min_order_usd"],
                         500)


class Risk(unittest.TestCase):
    def test_a_good_order_passes(self):
        self.assertEqual(why(order()), ("PASS", ""))

    def test_india_rules_block(self):
        cases = {
            "rupee amount": order(qty=None, notional="9000"),
            "whole shares": order(qty="2.5"),
            "allow_intraday": order(product="MIS"),
            "exchange must be NSE or BSE": order(exchange="NFO"),
            "no F&O": order(symbol="NIFTY26NOV24000CE"),
            "day or ioc": order(time_in_force="gtc"),
            "not used on NSE/BSE": order(type="trailing_stop"),
            "not today": order(),
        }
        for text, o in cases.items():
            v, r = why(o, as_of="2026-11-03T10:00:00Z" if text == "not today" else TODAY)
            self.assertEqual(v, "BLOCK", text)
            self.assertIn(text, r)

    def test_tick_size(self):
        self.assertIn("tick", why(order(type="limit", limit_price="3000.03"), cfg(tick_size=0.05))[1])
        self.assertEqual(why(order(type="limit", limit_price="3000.05"), cfg(tick_size=0.05))[0], "PASS")

    def test_tiered_nse_tick_without_a_config_tick(self):
        c = {k: v for k, v in CFG.items() if k != "tick_size"}
        # Rs 3,000 is in the 1,000-5,000 band: tick 0.10 since 15 Apr 2025
        self.assertIn("0.1 tick", why(order(type="limit", limit_price="3000.05"), c)[1])
        self.assertEqual(why(order(type="limit", limit_price="3000.10"), c)[0], "PASS")
        self.assertEqual(why(order(symbol="ITC", type="limit", limit_price="240.03"), c)[0], "PASS")  # under 250
        self.assertEqual([check.nse_tick(p) for p in (249, 250, 251, 1000, 1001, 5001, 10001, 20001)],
                         [0.01, 0.01, 0.05, 0.05, 0.10, 0.50, 1.00, 5.00])

    def test_symbols(self):
        self.assertEqual(why(order(symbol="M&M", qty="1"))[0], "PASS")
        self.assertEqual(why(order(symbol="500325", exchange="BSE", qty="1"))[0], "BLOCK")  # no price for it
        us = check.check([{"symbol": "M&M", "side": "buy", "qty": "1", "type": "market", "time_in_force": "day"}],
                         {"budget": 100000}, prices=PRICES, today=TODAY)["results"][0]
        self.assertIn("US stock", " ".join(us["reasons"]))

    def test_rupee_amounts_and_max_order_alias(self):
        res = check.check([order(qty="11")], cfg(max_order=30000), prices=PRICES, today=TODAY, prices_as_of=TODAY)
        self.assertIn("₹33,000 is over your ₹30,000 max order", res["results"][0]["reasons"][0])

    def test_exchange_and_product_are_in_the_fingerprint(self):
        self.assertNotEqual(check.fingerprint(order()), check.fingerprint(order(exchange="BSE")))
        self.assertEqual(check.fingerprint(order()), ticket.fingerprint(order()))


class Connectors(unittest.TestCase):
    def test_kite_call(self):
        o = order(type="stop_limit", limit_price="2990", stop_price="2995")
        self.assertEqual(ticket.tool_input(o, ticket.connector({"broker": "kite"})), {
            "variety": "regular", "tradingsymbol": "TCS", "exchange": "NSE", "transaction_type": "BUY",
            "quantity": 3, "order_type": "SL", "product": "CNC", "price": 2990, "trigger_price": 2995,
            "validity": "DAY"})
        self.assertEqual(ticket.order_tool({"broker": "kite"}), "place_order")

    def test_alpaca_unchanged_and_readonly_or_unknown_has_no_tool(self):
        self.assertEqual(ticket.order_tool({}), "place_stock_order")
        self.assertEqual(ticket.connector({"broker": "nse"})["reads"]["quote"], "cm_get_stock_quote")
        for b in ("indmoney", "nse", "upstox", "ibkr"):
            self.assertIsNone(ticket.order_tool({"broker": b}), b)

    def test_plain_english(self):
        self.assertEqual(ticket.plain(order(type="limit", limit_price="2990.5")),
                         "BUY 3 shares of TCS on NSE, limit order at ₹2,990.50, good for today, delivery (CNC)")


def run(mod, argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = mod.main(argv)
    return code, out.getvalue() + err.getvalue()


class PaperFlow(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = {k: os.path.join(self.d, k) for k in ("config.json", "orders.json", "portfolio.json",
                                                       "risk.json", "broker.json", "prices.json")}
        shutil.copy(PRICES_PATH, self.p["prices.json"])

    def tearDown(self):
        shutil.rmtree(self.d)

    def flow(self, **over):
        with open(self.p["config.json"], "w") as fh:
            json.dump(cfg(**over), fh)
        code, _ = run(size, ["--weights", "TCS=50,HDFCBANK=50", "--config", self.p["config.json"],
                             "--prices", self.p["prices.json"], "--write", self.p["orders.json"]])
        self.assertEqual(code, 0)
        code, out = run(check, ["--orders", self.p["orders.json"], "--config", self.p["config.json"],
                                "--portfolio", self.p["portfolio.json"], "--prices", self.p["prices.json"],
                                "--state", self.p["broker.json"], "--out", self.p["risk.json"], "--today", TODAY])
        self.assertEqual(code, 0, out)

    def t(self, *argv):
        return run(ticket, list(argv) + ["--orders", self.p["orders.json"], "--config", self.p["config.json"],
                                         "--risk", self.p["risk.json"], "--state", self.p["broker.json"],
                                         "--today", TODAY])

    def test_targets_budget_risk_yes_simulated_fill(self):
        self.flow()
        code, out = self.t("show", "--index", "1")
        self.assertIn("PAPER, simulated locally, INDmoney", out)
        self.assertIn("READY", out)
        self.assertEqual(self.t("approve", "--index", "1", "--reply", "yes")[0], 0)
        code, out = self.t("simulate", "--index", "1", "--prices", self.p["prices.json"],
                           "--portfolio", self.p["portfolio.json"])
        self.assertEqual(code, 0, out)
        with open(self.p["portfolio.json"]) as fh:
            pf = json.load(fh)
        pos = pf["positions"][0]
        self.assertEqual((pos["ticker"], pos["shares"]), ("TCS", 8.0))  # 25% cap = 25,000 -> 8 x 3,000
        # market buy: 0.02% slippage, then the real CNC charges (brokerage, STT, NSE, SEBI, stamp, GST)
        base = 3000 * 1.0002
        ch = ticket.nse_charges("buy", 8, base, "CNC", "NSE")
        self.assertAlmostEqual(pf["cash"], 100000 - 8 * round(base + ch["total"] / 8, 4), places=2)
        code, out = self.t("simulate", "--index", "1", "--prices", self.p["prices.json"],
                           "--portfolio", self.p["portfolio.json"])
        self.assertEqual(code, 1)
        self.assertIn("no yes recorded", out)

    def test_readonly_connector_live_gives_a_manual_ticket(self):
        self.flow(paper=False, broker="dalalos")
        code, out = self.t("show", "--index", "1")
        self.assertIn("Place it yourself in the DalalOS app", out)
        self.assertIn("simulate is for paper mode only",
                      self.t("simulate", "--index", "1", "--prices", self.p["prices.json"],
                             "--portfolio", self.p["portfolio.json"])[1])


FAKE_AGENT = """import json, os, sys
order = json.loads(sys.stdin.read())
with open(os.environ["FAKE_AGENT_LOG"], "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "order": order}) + "\\n")
if os.environ.get("FAKE_AGENT_FAIL"):
    print(json.dumps({"error": "INDmoney login failed (HTTP 401): bad TOTP"}), file=sys.stderr)
    sys.exit(3)
send = sys.argv[1:3] == ["order", "send"]
print(json.dumps({"broker": sys.argv[4], "sent": send, "endpoint": "POST /order",
                  "request": {"security_id": "11536", "qty": int(order["qty"])}, "order_id": "IND42" if send else None}))
"""


class BrokerSend(PaperFlow):
    """INDmoney / Groww orders go through algo-lab's agent order (a fake algo-lab here)."""

    def setUp(self):
        super().setUp()
        self.lab = os.path.join(self.d, "algo-lab")
        os.makedirs(os.path.join(self.lab, "agent"))
        with open(os.path.join(self.lab, "agent", "__main__.py"), "w") as fh:
            fh.write(FAKE_AGENT)
        open(os.path.join(self.lab, "agent", "__init__.py"), "w").close()
        os.makedirs(os.path.join(self.lab, ".venv", "bin"))
        os.symlink(sys.executable, os.path.join(self.lab, ".venv", "bin", "python"))
        self.log = os.path.join(self.d, "agent.log")
        os.environ["FAKE_AGENT_LOG"] = self.log
        self.addCleanup(os.environ.pop, "FAKE_AGENT_LOG", None)
        self.addCleanup(os.environ.pop, "FAKE_AGENT_FAIL", None)

    def send(self, *extra):
        return self.t("send", "--index", "1", "--algo-lab", self.lab, *extra)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as fh:
            return [json.loads(l) for l in fh]

    def state(self):
        with open(self.p["broker.json"]) as fh:
            return json.load(fh)["orders"]

    def test_live_indmoney_sends_only_after_risk_and_yes(self):
        self.flow(paper=False)
        code, out = self.t("show", "--index", "1")
        self.assertIn("ticket.py send --index 1", out)
        self.assertIn("LIVE ACCOUNT", out)
        code, out = self.send()
        self.assertEqual(code, 1)
        self.assertIn("no yes recorded", out)
        self.assertEqual(self.calls(), [])  # refused before algo-lab ran
        self.assertEqual(self.t("approve", "--index", "1", "--reply", "yes")[0], 0)
        code, out = self.send()
        self.assertEqual(code, 0, out)
        self.assertIn("IND42", out)
        call = self.calls()[0]
        self.assertEqual(call["argv"][:5], ["order", "send", "--broker", "indmoney", "--fingerprint"])
        self.assertEqual(call["argv"][-1], "--real")
        self.assertEqual(call["order"]["symbol"], "TCS")
        last = self.state()[-1]
        self.assertEqual((last["status"], last["broker_order_id"], last["broker"]), ("placed", "IND42", "indmoney"))
        code, out = self.send()  # the same yes cannot send twice
        self.assertEqual(code, 1)
        self.assertIn("already placed", out)
        self.assertEqual(len(self.calls()), 1)

    def test_paper_refuses_send_but_dry_run_shows_the_request(self):
        self.flow(broker="groww")
        self.t("approve", "--index", "1", "--reply", "yes")
        code, out = self.send()
        self.assertEqual(code, 1)
        self.assertIn("use ticket.py simulate", out)
        self.assertEqual(self.calls(), [])
        code, out = self.send("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("DRY RUN, nothing sent", out)
        self.assertEqual(self.calls()[0]["argv"][:4], ["order", "build", "--broker", "groww"])
        self.assertNotIn("--real", self.calls()[0]["argv"])

    def test_a_failed_send_is_recorded_as_failed(self):
        self.flow(paper=False)
        self.t("approve", "--index", "1", "--reply", "yes")
        os.environ["FAKE_AGENT_FAIL"] = "1"
        code, out = self.send()
        self.assertEqual(code, 1)
        self.assertIn("NOT placed: INDmoney login failed", out)
        self.assertEqual(self.state()[-1]["status"], "failed")

    def test_send_needs_an_algo_lab_broker_and_a_risk_pass(self):
        self.flow(paper=False, broker="kite")
        self.assertIn("send is for brokers that go through algo-lab", self.send()[1])
        self.flow(paper=False)
        os.remove(self.p["risk.json"])
        self.assertIn("no trader-risk PASS", self.send()[1])

    def test_indmoney_notes_on_the_ticket(self):
        o = order(type="stop", stop_price="2900", side="sell", stop_loss_stop_price=None)
        self.assertTrue(any("no stop-market" in w for w in ticket.via_warnings(o, "indmoney")))
        self.assertEqual(ticket.via_warnings(o, "groww"), [])
        e = order(stop_loss_stop_price="2950", take_profit_limit_price="3100")
        self.assertTrue(any("only the entry is sent" in w for w in ticket.via_warnings(e, "groww")))
        self.assertEqual(ticket.algolab_broker({"broker": "groww"}), "groww")
        self.assertIsNone(ticket.algolab_broker({"broker": "kite"}))


class NseCharges(unittest.TestCase):
    def test_delivery_buy_of_one_lakh(self):
        c = ticket.nse_charges("buy", 100, 1000.0, "CNC", "NSE")
        self.assertEqual((c["brokerage"], c["stt"], c["exchange"], c["sebi"], c["stamp"], c["dp"]),
                         (20.0, 100.0, 2.97, 0.1, 15.0, 0.0))
        self.assertAlmostEqual(c["gst"], (20 + 2.97 + 0.1) * 0.18, places=2)
        self.assertAlmostEqual(c["total"], 142.22, places=2)

    def test_delivery_sell_pays_stt_and_dp_but_no_stamp(self):
        c = ticket.nse_charges("sell", 100, 1000.0, "CNC", "NSE")
        self.assertEqual((c["stt"], c["stamp"], c["dp"]), (100.0, 0.0, 15.34))

    def test_intraday_pays_stt_on_the_sell_only(self):
        buy = ticket.nse_charges("buy", 100, 1000.0, "MIS", "NSE")
        sell = ticket.nse_charges("sell", 100, 1000.0, "MIS", "NSE")
        self.assertEqual((buy["stt"], buy["stamp"], sell["stt"], sell["stamp"], sell["dp"]), (0.0, 3.0, 25.0, 0.0, 0.0))

    def test_small_order_brokerage_and_overrides(self):
        self.assertEqual(ticket.nse_charges("buy", 1, 1000.0)["brokerage"], 0.3)  # 0.03% under the Rs 20 cap
        self.assertEqual(ticket.nse_charges("buy", 100, 1000.0, rates={"brokerage_per_order": 0, "brokerage_pct": 0})
                         ["brokerage"], 0.0)

    def test_limit_fill_has_no_slippage_and_legacy_flat_percent_still_works(self):
        o = order(type="limit", limit_price="3000.00", qty="10")
        fill, ch = ticket.sim_price(o, {}, {})
        self.assertEqual(ch["slippage_pct"], 0.0)
        self.assertAlmostEqual(fill, 3000 + ch["total"] / 10, places=3)
        self.assertEqual(ticket.sim_price(o, {}, {"sim_cost_pct": 0.12})[0], 3003.6)


class NseHolidayList(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.saved = (dict(alerts.NSE_HOLIDAYS), set(alerts.NSE_YEARS))
        self.addCleanup(self.restore)

    def restore(self):
        alerts.NSE_HOLIDAYS.clear()
        alerts.NSE_HOLIDAYS.update(self.saved[0])
        alerts.NSE_YEARS.clear()
        alerts.NSE_YEARS.update(self.saved[1])

    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            code = alerts.main(list(args))
        return code, buf.getvalue()

    def test_a_later_year_loads_from_a_saved_holiday_master(self):
        # same shape as NSE's holiday-master; the dates here are made up for the test, not NSE's 2027 list
        src = os.path.join(self.d, "hm.json")
        with open(src, "w") as fh:
            json.dump({"CM": [{"tradingDate": "26-Jan-2027", "weekDay": "Tuesday", "description": "Republic Day"},
                              {"tradingDate": "10-Mar-2027", "weekDay": "Wednesday", "description": "Test Day"}]}, fh)
        cache = os.path.join(self.d, "state", "nse_holidays.json")
        code, out = self.run_cli("holidays", "--year", "2027", "--holidays-file", cache)
        self.assertEqual(code, 1)
        self.assertIn("not loaded", out)
        code, out = self.run_cli("holidays", "--from-file", src, "--holidays-file", cache, "--year", "2027")
        self.assertEqual(code, 0, out)
        self.assertIn("Saved 2 NSE holidays for 2027", out)
        self.assertIn("2027-03-10 Wed  Test Day", out)
        st = alerts.market_status(alerts.parse_now("2027-03-10T10:00", "IN"), "IN")
        self.assertEqual((st["open"], st["reason"], st["calendar_known"]), (False, "NSE holiday: Test Day", True))

    def test_the_2026_fixture_parses_the_same_way(self):
        with open(os.path.join(FIX, "trader-alerts", "nse-holidays-2026.json")) as fh:
            hols = alerts.parse_holiday_master(json.load(fh))
        self.assertEqual(sorted(hols), sorted(k for k in self.saved[0] if k.startswith("2026")))

    def test_bad_lists_are_refused(self):
        with self.assertRaises(alerts.AlertError):
            alerts.parse_holiday_master({"FO": []})


class NseClock(unittest.TestCase):
    def st(self, ist):
        return alerts.market_status(alerts.parse_now(ist, "IN"), "IN")

    def test_holidays_match_nse_holiday_master(self):
        import datetime
        with open(os.path.join(FIX, "trader-alerts", "nse-holidays-2026.json")) as fh:
            cm = json.load(fh)["CM"]
        want = sorted(datetime.datetime.strptime(r["tradingDate"], "%d-%b-%Y").date().isoformat() for r in cm)
        self.assertEqual(sorted(alerts.NSE_HOLIDAYS), want)
        weekdays = [d for d in want if datetime.date.fromisoformat(d).weekday() < 5]
        self.assertEqual(len(weekdays), 16)

    def test_session_hours_in_ist(self):
        self.assertEqual(alerts.parse_now("2026-11-04T09:15", "IN").isoformat(), "2026-11-04T03:45:00")
        self.assertTrue(self.st("2026-11-04T09:15")["open"])
        before = self.st("2026-11-04T09:14")
        self.assertEqual((before["open"], before["reason"], before["next_open"]),
                         (False, "before the open", "2026-11-04 09:15"))
        self.assertEqual(self.st("2026-11-04T15:30")["reason"], "after the close")
        self.assertEqual(self.st("2026-11-04T10:00")["currency"], "\u20b9")

    def test_holidays_weekends_muhurat_and_unknown_years(self):
        hol = self.st("2026-11-10T10:00")
        self.assertEqual(hol["reason"], "NSE holiday: Diwali-Balipratipada")
        self.assertEqual(hol["next_open"], "2026-11-11 09:15")
        diwali = self.st("2026-11-08T18:00")
        self.assertFalse(diwali["open"])
        self.assertIn("Muhurat", diwali["special_session"])
        self.assertEqual(self.st("2026-11-23T16:00")["next_open"], "2026-11-25 09:15")  # 24th is Gurpurb
        self.assertFalse(self.st("2027-01-04T10:00")["calendar_known"])

    def test_us_clock_is_untouched(self):
        st = alerts.market_status(alerts.parse_now("2026-11-04T10:00"))
        self.assertEqual((st["exchange"], st["now_new_york"], st["open"]), ("NYSE", "2026-11-04 10:00", True))


class IndiaQuotes(unittest.TestCase):
    def test_yahoo_symbols(self):
        self.assertIn("/chart/RELIANCE.NS?", alerts.yahoo_url("reliance", ".NS"))
        self.assertIn("/chart/M%26M.BO?", alerts.yahoo_url("M&M", ".BO"))

    def test_connector_prices_file_and_rupee_rings(self):
        q, errors = alerts.file_quotes(["TCS", "INFY"], PRICES_PATH, "2026-11-04")
        self.assertEqual((q["TCS"]["price"], errors), (3000.0, ["no price for INFY in %s" % PRICES_PATH]))
        stale = alerts.file_quotes(["TCS"], PRICES_PATH, "2026-11-05")[1]
        self.assertIn("not today", stale[0])
        now = alerts.parse_now("2026-11-04T10:00", "IN")
        rings, _ = alerts.evaluate([{"id": "tcs", "type": "above", "symbol": "TCS", "price": 2950}], q,
                                   alerts.market_status(now, "IN"), {}, now)
        self.assertEqual(rings[0]["message"], "TCS is \u20b93000.00 is at or above your above \u20b92950.")
        bell = alerts.evaluate([{"id": "bell", "type": "opening_bell"}], {}, alerts.market_status(now, "IN"), {}, now)[0]
        self.assertEqual(bell[0]["message"], "Opening bell: the NSE is open (2026-11-04 10:00 Mumbai).")


class IndiaResults(unittest.TestCase):
    def setUp(self):
        self.r = india.analyse(india.fetch_quarters("TCS", IA))

    def test_quarter_growth_margins_and_ttm(self):
        q = self.r["rows"][0]
        self.assertEqual((q["quarter"], q["end"], q["sales_cr"]), ("Sep 2026", "2026-09-30", 73188.0))
        self.assertEqual((q["sales_yoy"], q["net_profit_yoy"], q["operating_margin"], q["net_margin"]),
                         (11.2, 14.9, 25.7, 19.0))
        self.assertEqual(self.r["ttm"], {"sales_cr": 283248.0, "net_profit_cr": 51858.0, "eps": 142.64})
        self.assertIsNone(self.r["rows"][-1]["sales_yoy"])  # oldest quarter has no year-ago match

    def test_metrics_row_feeds_the_screener(self):
        row = india.metrics_row("TCS", self.r)
        self.assertEqual((row["revenue_ttm"], row["currency"], row["period_end"]), (283248 * 10 ** 7, "INR", "2026-09-30"))
        spec = {"rules": [{"metric": "revenue_growth_yoy", "op": ">=", "value": 10},
                          {"metric": "operating_margin", "op": ">=", "value": 25}]}
        self.assertTrue(screen.screen([row], spec)[0]["passed"])

    def test_bad_response_and_missing_key(self):
        with self.assertRaises(india.IndiaError):
            india.analyse({"error": "Could not validate API key"})
        old = os.environ.pop("INDIANAPI_KEY", None)
        try:
            with self.assertRaises(india.IndiaError) as e:
                india.fetch_quarters("TCS")
            self.assertIn("INDIANAPI_KEY", str(e.exception))
        finally:
            if old is not None:
                os.environ["INDIANAPI_KEY"] = old


class IndiaNews(unittest.TestCase):
    def items(self, watch):
        with open(os.path.join(IA, "stock-TCS.json"), "rb") as fh:
            name, got = news.parse_indianapi(fh.read(), "TCS")
        watch = dict(watch, TCS=name)
        return [i for i in news.tag(got, watch, india=True) if i["touches"]]

    def test_only_headlines_naming_a_holding_survive(self):
        heads = [i["title"] for i in self.items({}) if i["kind"] == "headline"]
        self.assertEqual(len(heads), 5)
        self.assertFalse(any(h.startswith("Top dividend stocks") for h in heads))
        self.assertTrue(all(i["link"].startswith("https://www.livemint.com/") for i in self.items({})
                            if i["kind"] == "headline"))

    def test_other_holdings_are_tagged_by_bare_symbol(self):
        crash = next(i for i in self.items({"WIPRO": None}) if i["title"].startswith("IT stocks crash"))
        self.assertEqual(crash["touches"], ["TCS"])  # "Wipro" is not the symbol WIPRO in upper case
        rx = news.mention_patterns({"M&M": None}, india=True)["M&M"]
        self.assertTrue(rx.search("Tata Motors, M&M lead auto gains"))
        self.assertFalse(rx.search("SM&MX"))

    def test_corporate_actions_show_once(self):
        d = tempfile.mkdtemp()
        try:
            argv = ["--market", "IN", "--tickers", "TCS", "--offline", IA, "--now", "2026-10-28T00:00:00Z",
                    "--hours", "720", "--state", os.path.join(d, "news.json"), "--json"]
            code, out = run(news, argv)
            got = json.loads(out)["items"]
            self.assertEqual(code, 0)
            self.assertIn("TCS board meeting on 2026-10-08: Quarterly Results & Interim Dividend",
                          [i["title"] for i in got])
            self.assertEqual(len(got), 6)
            code, out = run(news, argv)
            self.assertEqual((code, json.loads(out)["items"]), (1, []))
        finally:
            shutil.rmtree(d)

    def test_needs_a_key_online(self):
        old = os.environ.pop("INDIANAPI_KEY", None)
        try:
            code, out = run(news, ["--market", "IN", "--tickers", "TCS", "--dry-run"])
            self.assertEqual(code, 2)
            self.assertIn("INDIANAPI_KEY", out)
        finally:
            if old is not None:
                os.environ["INDIANAPI_KEY"] = old


PF = {"cash": 10000, "positions": [
    {"ticker": "TCS", "shares": 10, "lots": [{"id": "TCS-1", "date": "2025-11-05", "shares": 10, "cost": 34000}]},
    {"ticker": "HDFCBANK", "shares": 20, "lots": [{"id": "HDFCBANK-1", "date": "2026-06-01", "shares": 20,
                                                   "cost": 18000}]}]}


class IndiaRebalance(unittest.TestCase):
    def test_whole_shares_nse_orders_and_t1_note(self):
        res = rebalance.plan(PF, PRICES, {"TCS": 30, "HDFCBANK": 30, "RELIANCE": 40}, cfg(max_position_pct=40))
        self.assertEqual(res["currency"], "\u20b9")
        for o in res["orders"]:
            self.assertNotIn("notional", o)
            self.assertEqual((o["exchange"], o["product"]), ("NSE", "CNC"))
            self.assertEqual(float(o["qty"]), int(float(o["qty"])))
        self.assertEqual([(o["side"], o["symbol"]) for o in res["orders"]][0][0], "sell")  # sells first
        text = rebalance.report(res)
        self.assertIn("settle T+1", text)
        self.assertIn("NSE/BSE delivery", text)


class IndiaTax(unittest.TestCase):
    def test_financial_year_and_term(self):
        d = lots.day
        self.assertEqual([lots.fy_start(d(x)) for x in ("2026-11-05", "2027-03-31", "2027-04-01")], [2026, 2026, 2027])
        self.assertEqual(lots.term(d("2025-11-05"), d("2026-11-05")), "short")  # exactly 12 months
        self.assertEqual(lots.term(d("2025-11-05"), d("2026-11-06")), "long")

    def test_set_off_and_ltcg_exemption(self):
        state = {"realized": [{"date": "2026-04-10", "short": 50000, "long": 0},
                              {"date": "2026-06-10", "short": -80000, "long": 0},
                              {"date": "2026-07-10", "short": 0, "long": 200000},
                              {"date": "2026-08-10", "short": 0, "long": -30000},
                              {"date": "2026-03-31", "short": 0, "long": 999999}]}  # last FY
        f = lots.india_year(state, lots.day("2026-11-05"))
        self.assertEqual((f["fy"], f["count"], f["stcg"], f["ltcg"]), ("FY 2026-27", 4, -30000, 170000))
        self.assertEqual((f["stcg_after_setoff"], f["ltcg_after_setoff"], f["stcl_carry_forward"]), (0, 140000, 0))
        self.assertEqual((f["exemption_used"], f["exemption_left"], f["ltcg_taxable"]), (125000, 0, 15000))
        f = lots.india_year({"realized": [{"date": "2026-05-01", "short": 10000, "long": -40000}]}, lots.day("2026-11-05"))
        self.assertEqual((f["stcg_after_setoff"], f["ltcg_after_setoff"], f["ltcl_carry_forward"]), (10000, 0, 40000))

    def test_harvest_has_no_wash_sale_and_nse_orders(self):
        d = tempfile.mkdtemp()
        try:
            paths = {k: os.path.join(d, k + ".json") for k in ("portfolio", "prices", "config", "orders", "state")}
            for k, v in (("portfolio", PF), ("prices", {"prices": PRICES}), ("config", cfg()),
                         ("orders", {"orders": [order(symbol="TCS")]})):
                with open(paths[k], "w") as fh:
                    json.dump(v, fh)
            common = ["--portfolio", paths["portfolio"], "--prices", paths["prices"], "--config", paths["config"],
                      "--orders", paths["orders"], "--state", paths["state"], "--today", "2026-11-05"]
            code, out = run(lots, ["harvest", "--min-loss", "1000", "--json"] + common)
            got = json.loads(out)
            self.assertEqual([c["ticker"] for c in got["candidates"]], ["TCS"])  # 10 x 3000 vs 34,000 cost
            self.assertEqual(got["candidates"][0]["wash"], [])  # a planned TCS buy is no wash sale in India
            self.assertEqual((got["orders"][0]["exchange"], got["orders"][0]["product"]), ("NSE", "CNC"))
            code, out = run(lots, ["harvest", "--min-loss", "1000"] + common)
            self.assertIn("\u20b94,000.00", out)
            self.assertIn("no wash-sale rule", out)
            code, out = run(lots, ["wash", "TCS"] + common)
            self.assertEqual(code, 0)
            self.assertEqual(lots.money(1), "$1.00")  # currency resets after an India run
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
