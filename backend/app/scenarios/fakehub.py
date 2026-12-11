"""Built-in simulated hub: a small, deterministic matching model for 0001 limit/market orders.

It exists for three reasons (plan section 9, "how the tester itself is tested"):
  * the engine's own tests and CI need responses without a real hub;
  * a user can try the whole Design Scenarios tab -- run, grade, certify, approve, compare -- with no hub;
  * a MUTATED variant (a changed reject rule, a different fill price) proves the comparison flags exactly
    what changed and nothing else.

It is a model, not the real hub: it mimics the response shapes and the kind of behaviour the tester has to
cope with (host order numbers, response sequence numbers, volatile dates/times, partial fills, rejects with
codes), nothing more.  Never read its results as statements about the real system.
"""
from __future__ import annotations

import heapq
import time
from typing import Dict, Iterator, Sequence, Tuple

from .fields import OrderFields, build

REJECT_QTY = "000102"      # quantity above maximum
REJECT_BAND = "000103"     # price outside the allowed band
REJECT_ZERO = "000101"     # zero / invalid quantity
REJECT_TEXT = {REJECT_QTY: "Quantity above the allowed maximum", REJECT_BAND: "Price outside the allowed band",
               REJECT_ZERO: "Invalid quantity"}

MUTATIONS = ("band_high", "fill_at_incoming")   # what the "mutated" hub changes


def make_order_0001(order_id: str = "0" * 16, isin: str = "FR0000000001", side: str = "A", qty: int = 100,
                    otype: str = "L", price: str = "2000010000", broker: str = "BRK00001") -> str:
    """A 227-char 0001 order.  price is the raw 10-char field (decimal-locator digit + 9 digits)."""
    return build("0001", {"LRfIntAdfMsg": order_id, "CFon": "0001", "CValISIN": isin, "ISensOM": side,
                          "QTitTotOM": str(qty), "YPLimSaiOM": otype, "PLimSaiOM": price, "CIdAdfEmet": broker,
                          "YValiOmNSC": "J", "NSeqOM": "0"}, 227)


def price_field(value: float, decimals: int = 2) -> str:
    return f"{decimals}{int(round(value * 10 ** decimals)):09d}"


class SimHub:
    """variant 'clean' behaves as the reference build; 'mutated' behaves differently in exactly the ways
    listed in MUTATIONS.  start_seq lets a test simulate a hub that is NOT fresh (host numbers continue)."""

    def __init__(self, variant: str = "clean", start_seq: int = 1, max_qty: int = 1_000_000,
                 band_low: float = 1.0, band_high: float = 1000.0):
        if variant not in ("clean", "mutated"):
            raise ValueError("variant must be clean or mutated")
        self.variant = variant
        self.host_seq = start_seq - 1
        self.resp_seq = 0
        self.trade_no = 0
        self.max_qty = max_qty
        self.band_low = int(band_low * 1e6)
        self.band_high = int((900.0 if variant == "mutated" else band_high) * 1e6)
        self.fill_at_incoming = variant == "mutated"
        self.books: Dict[str, Tuple[list, list]] = {}
        self._seq = 0

    # -- helpers ---------------------------------------------------------------------------------------
    def _stamp(self):
        t = time.time()
        return time.strftime("%Y%m%d", time.gmtime(t)), time.strftime("%H%M%S", time.gmtime(t))

    def _next_resp(self) -> str:
        self.resp_seq = self.resp_seq % 999999 + 1
        return str(self.resp_seq)

    def _reject(self, oid: str, code: str) -> str:
        return build("0144", {"LRfIntAdfMsg": oid, "CFon": "0144", "CFonOrg": "0001", "CEr": code,
                              "LEr": REJECT_TEXT[code]}, 101)

    def _ack(self, oid: str, o: OrderFields, host: int, msg: str) -> str:
        d, h = self._stamp()
        return build("0172", {"LRfIntAdfMsg": oid, "CFon": "0172", "DSaiOM": d, "NSeqOM": str(host), "YMajOmNSC": "A",
                              "CValISIN": o.isin, "QTitTotOM": str(o.qty), "ISensOM": o.side,
                              "PLimSaiOM": msg[60:70], "CIdAdfEmet": o.broker, "NMsgRepoN": self._next_resp(),
                              "HMsgRepoN": h, "YPLimSaiOM": o.otype, "QTitXteIntrOM": "0", "CFonOrg": "0001",
                              "YValiOmNSC": "J", "QTitRestOmIni": str(o.qty), "DHPriOM": d + h + "000000"}, 289)

    def _fill(self, oid: str, o: OrderFields, host: int, qty: int, price_raw: str, rest: int, cp_broker: str) -> str:
        d, h = self._stamp()
        self.trade_no += 1
        return build("0105", {"LRfIntAdfMsg": oid, "CFon": "0105", "DSaiOM": d, "NSeqOM": str(host), "CValISIN": o.isin,
                              "CIdGrc": "01", "ISensOM": o.side, "QTitTran": str(qty), "PTran": price_raw,
                              "IPrsQTitRest": "1" if rest else "0", "QTitRestOm": str(rest), "CIdAdfCie": cp_broker,
                              "YOM": "X", "NMsgRepoN": self._next_resp(), "DMsgRepoN": d, "HMsgRepoN": h,
                              "NTran": str(self.trade_no), "DTran": d, "YPLimSaiOM": o.otype, "YValiOmNSC": "J",
                              "CGdsVal": "1", "NTranKL": str(self.trade_no), "ZProdCpsTran": "0"}, 227)

    # -- the model --------------------------------------------------------------------------------------
    def respond(self, items: Sequence[Tuple[str, str]], base_pos: int = 0) -> Iterator[Tuple[int, str, str]]:
        """items: [(order_id, message)] in send order.  Yields (position, response type, response data) in the
        order the hub would emit them."""
        for k, (oid, msg) in enumerate(items):
            pos = base_pos + k
            o = OrderFields(msg)
            if o.qty <= 0:
                yield pos, "0144", self._reject(oid, REJECT_ZERO)
                continue
            if o.qty > self.max_qty:
                yield pos, "0144", self._reject(oid, REJECT_QTY)
                continue
            if o.otype == "L" and not (self.band_low <= o.price <= self.band_high):
                yield pos, "0144", self._reject(oid, REJECT_BAND)
                continue
            self.host_seq += 1
            host = self.host_seq
            yield pos, "0172", self._ack(oid, o, host, msg)
            bids, asks = self.books.setdefault(o.isin, ([], []))
            remaining = o.qty
            buy = o.side == "A"
            book = asks if buy else bids
            while remaining > 0 and book:
                key, _, rpos, roid, rhost, rrem, rprice_raw, rbroker, rside = book[0]
                rprice = abs(key)
                if o.otype == "L" and ((buy and rprice > o.price) or (not buy and rprice < o.price)):
                    break
                q = min(remaining, rrem)
                trade_raw = msg[60:70] if self.fill_at_incoming and o.otype == "L" else rprice_raw
                remaining -= q
                rem2 = rrem - q
                ro = OrderFields.__new__(OrderFields)
                ro.isin, ro.side, ro.otype = o.isin, rside, "L"
                yield pos, "0105", self._fill(oid, o, host, q, trade_raw, remaining, rbroker)
                yield rpos, "0105", self._fill(roid, ro, rhost, q, trade_raw, rem2, o.broker)
                if rem2 == 0:
                    heapq.heappop(book)
                else:
                    book[0] = (key, book[0][1], rpos, roid, rhost, rem2, rprice_raw, rbroker, rside)
            if remaining > 0 and o.otype == "L":
                self._seq += 1
                key = o.price if not buy else -o.price      # asks: lowest first; bids: highest first
                own = bids if buy else asks
                heapq.heappush(own, (-o.price if buy else o.price, self._seq, pos, oid, host, remaining, msg[60:70], o.broker, o.side))
