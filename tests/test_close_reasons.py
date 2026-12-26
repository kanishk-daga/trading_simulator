"""Every declared close reason has a path that produces it."""

import portfolio as pf

from conftest import (
    BNF, IV, TICKER, age, market, open_equity, resume, seed, start, stored_trades,
)


def test_every_declared_close_reason_can_occur(price):
    produced = set()

    def reasons(portfolio):
        produced.update(t["close_reason"] for t in portfolio["trade_history"])

    p = open_equity()
    pf.sell_equity(p, TICKER, 100.0)                             # manual
    reasons(p)
    for quote in (97.0, 106.0):                                  # stop, target
        p = open_equity()
        pf.run_protective_exits(p, market(quote), None, IV)
        reasons(p)
    p = open_equity()
    age(p["equity_positions"][TICKER], minutes=31)               # time limit
    pf.run_protective_exits(p, market(100.0), None, IV)
    reasons(p)
    p = open_equity()
    pf.sell_all_equity(p, market(100.0))
    reasons(p)
    p = open_equity()
    pf.kill_all(p, market(100.0), BNF, IV)
    reasons(p)

    price["signal"] = "sell"                                     # MA exit, in app.py
    seed(open_equity(), halted=False)
    resume(start())
    produced.update(t["close_reason"] for t in stored_trades())

    declared = {value for name, value in vars(pf).items() if name.startswith("CLOSE_")}
    assert produced == declared
