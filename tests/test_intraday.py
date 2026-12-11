"""Intraday skills: day-trade risk checks, plan -> orders, and the algo-lab wrapper."""
import filecmp
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from _load import ROOT, load

check = load("trader-risk", "check")
ticket = load("trader-broker", "ticket")
orders = load("trader-exit", "orders")
algolab = load("trader-scanner", "algolab")

TODAY = "2026-12-14"  # a Monday
CFG = {"market": "IN", "exchange": "NSE", "budget": 200000, "cash_buffer_pct": 0, "max_position_pct": 100,
       "max_order": 150000, "min_order": 500, "allow_intraday": True, "max_loss_per_trade": 1500,
       "min_rr": 1.5, "daily_loss_limit": 3000, "max_trades_per_day": 3}
PRICES = {"RELIANCE": 1015.0, "TCS": 3200.0}
PLAN = {"symbol": "RELIANCE", "direction": "long", "entry": 1015.0, "stop": 1005.0, "target": 1035.0, "qty": 98,
        "day": TODAY, "square_off": "15:00"}


def entry(**over):
    o = orders.build(PLAN)["orders"][0]
    o.update(over)
    return o


def run(order_list, now="10:05", cfg=None, state=None, prices=None):
    c = dict(CFG)
    c.update(cfg or {})
    return check.check(order_list, c, None, prices or PRICES, state, TODAY, TODAY, now)


def reasons(res, i=0):
    return " | ".join(res["results"][i]["reasons"])


class PlanToOrders(unittest.TestCase):
    def test_entry_and_protective_stop(self):
        e, s = orders.build(PLAN)["orders"]
        self.assertEqual((e["side"], e["qty"], e["type"], e["product"], e["intent"]), ("buy", "98", "market", "MIS", "entry"))
        self.assertEqual((e["stop_loss_stop_price"], e["take_profit_limit_price"]), ("1005.00", "1035.00"))
        self.assertEqual((s["side"], s["type"], s["stop_price"], s["intent"]), ("sell", "stop", "1005.00", "exit"))

    def test_short_and_limit(self):
        e, s = orders.build(dict(PLAN, direction="short", stop=1025.0, target=995.0), limit=True)["orders"]
        self.assertEqual((e["side"], e["limit_price"], s["side"]), ("sell", "1015.00", "buy"))

    def test_missing_fields_refused(self):
        with self.assertRaises(orders.OrdersError):
            orders.build({"symbol": "X"})


class DayTradeRisk(unittest.TestCase):
    def test_a_planned_long_and_its_stop_pass(self):
        res = run(orders.build(PLAN)["orders"])
        self.assertEqual([r["verdict"] for r in res["results"]], ["PASS", "PASS"], res)
        self.assertEqual(res["results"][0]["max_loss"], 980.0)  # 98 x (1015 - 1005)
        self.assertEqual(res["results"][1]["intent"], "exit")

    def test_stop_is_required_and_on_the_right_side(self):
        self.assertIn("needs a stop", reasons(run([entry(stop_loss_stop_price=None)])))
        self.assertIn("not below", reasons(run([entry(stop_loss_stop_price="1020.00")])))

    def test_max_loss_uses_the_worse_of_plan_and_quote(self):
        # the quote ran to 1025: 98 x 20 = 1,960 at risk, over the 1,500 cap
        self.assertIn("max loss", reasons(run([entry()], prices={"RELIANCE": 1025.0})))
        self.assertEqual(run([entry(type="limit", limit_price="1015.00")])["results"][0]["verdict"], "PASS")

    def test_reward_to_risk(self):
        self.assertIn("reward:risk", reasons(run([entry(take_profit_limit_price="1025.00")])))  # 1R < 1.5
        self.assertIn("no target", reasons(run([entry(take_profit_limit_price=None)])))

    def test_time_window_cutoff_and_closed_market(self):
        self.assertIn("entry window", reasons(run([entry()], now="09:16")))
        self.assertIn("cutoff", reasons(run([entry()], now="15:12", cfg={"entry_window": ["09:20", "15:20"]})))
        self.assertIn("closed", reasons(run([entry()], now="16:00")))

    def test_exits_are_never_blocked_by_day_limits(self):
        stop = orders.build(PLAN)["orders"][1]
        res = run([stop], now="15:25", cfg={"max_trades_per_day": 0, "max_orders_per_day": 1},
                  state={"orders": [{"status": "placed", "date": TODAY, "symbol": "TCS", "side": "buy",
                                     "intent": "entry", "max_loss": 2900}]})
        self.assertEqual(res["results"][0]["verdict"], "PASS", res)

    def test_daily_loss_limit_and_trades_per_day_add_up(self):
        placed = {"orders": [{"status": "placed", "date": TODAY, "symbol": "TCS", "side": "buy",
                              "intent": "entry", "max_loss": 2500}]}
        self.assertIn("daily loss limit", reasons(run([entry()], state=placed)))
        two = {"orders": [dict(placed["orders"][0], max_loss=100) for _ in range(3)]}
        self.assertIn("trades/day", reasons(run([entry()], state=two)))

    def test_short_entries_need_permission(self):
        short = orders.build(dict(PLAN, direction="short", stop=1025.0, target=995.0))["orders"][0]
        self.assertIn("allow_short_intraday", reasons(run([short])))
        self.assertEqual(run([short], cfg={"allow_short_intraday": True})["results"][0]["verdict"], "PASS")

    def test_mis_still_needs_allow_intraday_and_intent_is_fingerprinted(self):
        self.assertIn("allow_intraday", reasons(run([entry()], cfg={"allow_intraday": False})))
        self.assertNotEqual(check.fingerprint(entry()), check.fingerprint(entry(intent="exit")))
        self.assertEqual(check.fingerprint(entry()), ticket.fingerprint(entry()))

    def test_delivery_orders_are_unchanged(self):
        cnc = {"symbol": "TCS", "exchange": "NSE", "side": "buy", "qty": "3", "type": "market",
               "time_in_force": "day", "product": "CNC"}
        r = run([cnc], now="16:00")["results"][0]
        self.assertEqual(r["verdict"], "PASS", r)
        self.assertNotIn("max_loss", r)


class Wrapper(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.lab = os.path.join(self.d, "algo-lab")
        os.makedirs(os.path.join(self.lab, "agent"))
        with open(os.path.join(self.lab, "agent", "__main__.py"), "w") as fh:
            fh.write("import json, os, sys\nprint(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd()}))\n")
        open(os.path.join(self.lab, "agent", "__init__.py"), "w").close()
        os.makedirs(os.path.join(self.lab, ".venv", "bin"))
        os.symlink(sys.executable, os.path.join(self.lab, ".venv", "bin", "python"))

    def test_finds_algo_lab_and_makes_paths_absolute(self):
        cmd, d = algolab.command(["plan", "--entry-file", "trader/entry.json", "--out=trader/plan.json"],
                                 env={"ALGO_LAB_DIR": self.lab}, config_path="nope.json")
        self.assertEqual(d, self.lab)
        self.assertEqual(cmd[1:4], ["-m", "agent", "plan"])
        self.assertEqual(cmd[5], os.path.join(os.getcwd(), "trader/entry.json"))
        self.assertEqual(cmd[6], "--out=" + os.path.join(os.getcwd(), "trader/plan.json"))

    def test_runs_inside_algo_lab(self):
        out = os.path.join(self.d, "out.txt")
        with open(out, "w") as fh:
            import subprocess
            code = subprocess.call([sys.executable, os.path.join(ROOT, "trader-entry", "algolab.py"),
                                    "--algo-lab", self.lab, "entry", "TCS"], stdout=fh, cwd=self.d)
        self.assertEqual(code, 0)
        with open(out) as fh:
            doc = json.loads(fh.read())
        self.assertEqual((doc["argv"], os.path.realpath(doc["cwd"])), (["entry", "TCS"], os.path.realpath(self.lab)))

    def test_config_key_and_helpful_errors(self):
        cfgp = os.path.join(self.d, "config.json")
        with open(cfgp, "w") as fh:
            json.dump({"algo_lab_dir": self.lab}, fh)
        self.assertEqual(algolab.find_dir([], env={}, config_path=cfgp), self.lab)
        with self.assertRaises(algolab.AlgoLabError) as e:
            algolab.find_dir([], env={}, config_path="nope.json")
        self.assertIn("ALGO_LAB_DIR", str(e.exception))
        with self.assertRaises(algolab.AlgoLabError) as e:
            algolab.find_dir([], env={"ALGO_LAB_DIR": self.d}, config_path="nope.json")
        self.assertIn("no agent/", str(e.exception))
        buf = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(buf):
            self.assertEqual(algolab.main(["--algo-lab", self.d, "scan", "orb"]), 2)
        self.assertIn("error", buf.getvalue())

    def test_every_copy_is_identical(self):
        base = os.path.join(ROOT, "trader-scanner", "algolab.py")
        for s in ("trader-entry", "trader-exit", "trader-timemachine", "trader-broker"):
            self.assertTrue(filecmp.cmp(base, os.path.join(ROOT, s, "algolab.py"), shallow=False), s)


if __name__ == "__main__":
    unittest.main()
