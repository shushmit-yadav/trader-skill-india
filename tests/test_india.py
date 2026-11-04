"""India mode ("market": "IN"): budget -> risk -> broker with connectors and paper simulation."""
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

from _load import load, ROOT, FIX

size = load("trader-budget", "size")
check = load("trader-risk", "check")
ticket = load("trader-broker", "ticket")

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
        for b in ("indmoney", "upstox", "ibkr"):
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
        self.assertAlmostEqual(pf["cash"], 100000 - 8 * 3000 * 1.0012, places=2)
        code, out = self.t("simulate", "--index", "1", "--prices", self.p["prices.json"],
                           "--portfolio", self.p["portfolio.json"])
        self.assertEqual(code, 1)
        self.assertIn("no yes recorded", out)

    def test_readonly_connector_live_gives_a_manual_ticket(self):
        self.flow(paper=False)
        code, out = self.t("show", "--index", "1")
        self.assertIn("Place it yourself in the INDmoney app", out)
        self.assertIn("simulate is for paper mode only",
                      self.t("simulate", "--index", "1", "--prices", self.p["prices.json"],
                             "--portfolio", self.p["portfolio.json"])[1])


if __name__ == "__main__":
    unittest.main()
