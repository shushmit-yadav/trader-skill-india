#!/usr/bin/env python3
"""Run algo-lab's agent commands for the intraday skills. Standard library only.

The intraday skills (trader-scanner, trader-entry, trader-exit, trader-timemachine) do their work in
algo-lab (github.com/shushmit-yadav/algo-lab): its NIFTY 500 1-minute database, its strategies, its NSE
MIS cost model and its backtester. This wrapper finds that checkout, uses its virtual environment, and
runs `python -m agent ...` there, so a signal here is the signal algo-lab's backtest and live runner see.

    python3 algolab.py scan premarket --out trader/watchlist.json
    python3 algolab.py entry RELIANCE --strategy orb --live --out trader/entry.json
    python3 algolab.py plan --entry-file trader/entry.json --stop mid --out trader/plan.json
    python3 algolab.py replay RELIANCE --strategy bb_break --out trader/replay.json
    python3 algolab.py where                    # which algo-lab and Python it would use

trader-broker uses it too, for INDmoney and Groww orders (`agent order`): ticket.py send calls it for you,
only after trader-risk passed the order and you said yes. Never run `order send` by hand.

Where algo-lab is: --algo-lab DIR, else $ALGO_LAB_DIR, else "algo_lab_dir" in trader/config.json.
File paths you pass (--out, --entry-file) are relative to YOUR project, not to algo-lab.
This file is the same in every skill folder that uses algo-lab (scanner, entry, exit, timemachine, broker).
"""

import json
import os
import subprocess
import sys

PATH_FLAGS = ("--out", "--entry-file", "--order-file")


class AlgoLabError(Exception):
    pass


def find_dir(argv, env=None, config_path="trader/config.json"):
    env = os.environ if env is None else env
    if "--algo-lab" in argv:
        i = argv.index("--algo-lab")
        if i + 1 >= len(argv):
            raise AlgoLabError("--algo-lab needs a directory")
        d = argv[i + 1]
        del argv[i:i + 2]
    else:
        d = env.get("ALGO_LAB_DIR")
        if not d and os.path.exists(config_path):
            try:
                with open(config_path, encoding="utf-8") as fh:
                    d = (json.load(fh) or {}).get("algo_lab_dir")
            except ValueError:
                raise AlgoLabError("%s is not valid JSON" % config_path)
    if not d:
        raise AlgoLabError("where is algo-lab? set ALGO_LAB_DIR, or \"algo_lab_dir\" in trader/config.json, "
                           "or pass --algo-lab DIR (a checkout of github.com/shushmit-yadav/algo-lab)")
    d = os.path.abspath(os.path.expanduser(d))
    if not os.path.isfile(os.path.join(d, "agent", "__main__.py")):
        raise AlgoLabError("%s has no agent/ package: update algo-lab (git pull) or point at the right folder" % d)
    return d


def find_python(d):
    for rel in (os.path.join(".venv", "bin", "python"), os.path.join(".venv", "Scripts", "python.exe")):
        p = os.path.join(d, rel)
        if os.path.exists(p):
            return p
    raise AlgoLabError("no virtual environment in %s: run ./setup.sh there first" % d)


def absolute_paths(argv, cwd=None):
    cwd = cwd or os.getcwd()
    out = list(argv)
    for i, a in enumerate(out):
        for flag in PATH_FLAGS:
            if a == flag and i + 1 < len(out):
                out[i + 1] = os.path.join(cwd, out[i + 1])
            elif a.startswith(flag + "="):
                out[i] = flag + "=" + os.path.join(cwd, a[len(flag) + 1:])
    return out


def command(argv, env=None, config_path="trader/config.json"):
    argv = list(argv)
    d = find_dir(argv, env, config_path)
    return [find_python(d), "-m", "agent"] + absolute_paths(argv), d


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if argv[:1] == ["where"]:
            cmd, d = command(argv[1:] + ["--help"])
            print(json.dumps({"algo_lab": d, "python": cmd[0]}, indent=2))
            return 0
        if not argv or argv[0] in ("-h", "--help"):
            print(__doc__)
            return 0
        cmd, d = command(argv)
    except AlgoLabError as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 2
    return subprocess.call(cmd, cwd=d)


if __name__ == "__main__":
    sys.exit(main())
