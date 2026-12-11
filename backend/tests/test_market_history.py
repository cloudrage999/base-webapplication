"""Market View history: what is taken from an order book, and when a tick is (not) stored."""
import sys, os, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import market_history as mh


def book(**kw):
    b = {"last_price": 101.0, "buy_orders": [{"price": 100, "quantity": 5}, {"price": 100, "quantity": 3}, {"price": 99, "quantity": 10}, {"price": None, "quantity": 7}],
         "sell_orders": [{"price": 102, "quantity": 4}, {"price": 105, "quantity": 20}]}
    b.update(kw)
    return b


def test_snapshot_numbers():
    s = mh.snapshot(book())
    assert (s["last"], s["bid"], s["ask"], s["bq"], s["aq"], s["px"]) == (101.0, 100, 102, 18, 24, 101.0)     # a priceless (market) order is not on the ladder
    assert s["lv"][0] == [100, 8] and [102, -4] in s["lv"]                                                    # buys positive, sells negative, nearest the middle first


def test_price_falls_back_to_the_middle_until_something_trades():
    s = mh.snapshot(book(last_price=None))
    assert s["last"] is None and s["px"] == 101.0


def test_empty_book_is_nothing():
    assert mh.snapshot({"buy_orders": [], "sell_orders": [], "last_price": None}) is None


def test_record_throttles_and_dedupes(monkeypatch):
    mh._buf.clear(); mh._last.clear()
    monkeypatch.setattr(mh, "_start", lambda: None)
    mh.record("X", book()); mh.record("X", book())            # same second: one row
    assert len(mh._buf) == 1
    mh._last["X"] = (int(time.time()) - 2, mh._last["X"][1], mh._last["X"][2])
    mh.record("X", book())                                    # nothing changed: no new row (a heartbeat comes every 30 s)
    assert len(mh._buf) == 1
    mh.record("X", book(last_price=102.0))                    # the price changed: stored
    assert len(mh._buf) == 2
    mh._buf.clear(); mh._last.clear()
