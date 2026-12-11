"""
order_generator.py
===================
Generates batches of SLE-0001 (Order Entry) messages for the "Generate
Orders" tab: buy, sell, cross, or mixed (random buy+sell, no cross).

Reuses sle_message_parser.build_message() for the actual wire encoding --
this module's only job is to produce a correct {field_name: value} dict per
order and hand it to that existing, already-tested encoder.

Field-by-field rules implemented exactly as specified:
  LRfIntAdfMsg = name (<=6 chars, zero-padded/truncated) + zero-padded
                 incrementing counter, filling the remaining bytes -- unique
                 per order in a batch since the counter always increases.
  CFon         = "0001"
  DSaiOM       = date portion of the user-chosen datetime
  NSeqOM       = all zeros
  CValISIN     = the chosen instrument
  ISensOM      = 'A' (buy) / 'V' (sell) / '2' (cross)
  QTitTotOM, PLimSaiOM = sampled from the chosen distribution, clamped to
                 the instrument's own bounds from NSC_TVALREF
  CIdAdfEmet   = derived automatically: first 3 bytes of the chosen account
                 (NCptePosIptOm) + 5 padding spaces — never entered manually
  CIdNgSai     = first 3 bytes of CIdAdfEmet + CVilMbr + CSec
  NCptePosIptOm = for buy/sell/cross alike: any account from the loaded
                 NSC_TCCPOSITIONS query pool. No ownership/short-sell
                 filtering happens here — the user's own WHERE clause on
                 that query already selects exactly the clients they want.
                 The only automatic rule is for cross orders: the buy-leg
                 account is matched to share the sell-leg account's broker
                 prefix (same broker required on both legs).
  DHSaiOmAdf   = date+time of the user-chosen datetime, concatenated
  CBq          = first 3 chars of CIdAdfEmet + "-"
  CPyMbr       = "IR"
  CVilMbr      = "98" or "96"
  CSec         = "001"
  Cross orders: buyer and seller side both use the SAME broker; the extra
                11 "_cross" fields (added to the parser for cross-order
                support) mirror the same derivation for the sell side.

Every field also accepts a manual override (field_overrides dict) that
takes precedence over all of the above -- lets the user type any value
they want for any field, including ones normally driven by distributions
or reference-data lookups.
"""

import asyncio
import logging
import math
import os
import random
from datetime import datetime
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

import numpy as np

import cpu_pool
import gen_dispatch
from sle_message_parser import (
    SLEMessageParser,
    SLE0001_0002,
    SLE0001_0002_FIELDS_WITH_CROSS,
)

logger = logging.getLogger(__name__)

# PERFORMANCE (2026-09, multi-user investigation): the per-order encoding
# loop below (_build_order_lines) is pure CPU work with no I/O in it at
# all -- see cpu_pool.py's own header for why that means it needs to run
# in a separate PROCESS (not just an async task) to actually get
# multi-core parallelism instead of serializing behind every other user's
# request on the single event-loop thread. generate_orders() now hands
# this loop to cpu_pool in chunks of this size -- large enough that the
# per-call executor overhead (~1ms) is negligible next to the work done,
# small enough that progress can be reported between chunks and a very
# large generation doesn't tie up one worker process for its entire
# duration (letting other chunks -- this user's own continuation, or
# another user's job -- interleave on the pool instead).
_GEN_CHUNK = 5000

ADMIN_DATA_SIZE = 362
# 1-indexed bytes 175-177 in the doc's convention == 0-indexed [174:177]
BROKER_CODE_ADMIN_OFFSET = 174
BROKER_CODE_ADMIN_LENGTH = 3


# ============================================================================
# DISTRIBUTIONS
# ============================================================================
# Each takes exactly 2 params (per your requirement) and is applied ONCE per
# generation run -- the shape is fixed, then `size` samples are drawn from
# it (not re-picked per order).

DISTRIBUTION_INFO = {
    "uniform": {
        "params": ["min", "max"],
        "tooltip": ["Lower bound of the range", "Upper bound of the range"],
    },
    "normal": {
        "params": ["mean", "std_dev"],
        "tooltip": ["Center of the distribution", "How spread out values are around the mean"],
    },
    "exponential": {
        "params": ["scale", "offset"],
        "tooltip": ["Average distance between the offset and typical values (larger = more spread)", "Minimum value everything is shifted up from"],
    },
    "poisson": {
        "params": ["lambda", "offset"],
        "tooltip": ["Expected average value (also controls spread)", "Minimum value everything is shifted up from"],
    },
    "binomial": {
        "params": ["n_trials", "probability"],
        "tooltip": ["Number of independent trials summed together", "Probability of success on each trial (0-1)"],
    },
    "lognormal": {
        "params": ["mean", "sigma"],
        "tooltip": ["Mean of the underlying normal distribution (in log-space)", "Std. dev. of the underlying normal distribution (in log-space)"],
    },
}


def sample_distribution(distribution: str, params: List[float], size: int) -> np.ndarray:
    p = params
    if distribution == "uniform":
        return np.random.uniform(p[0], p[1], size)
    elif distribution == "normal":
        return np.random.normal(p[0], p[1], size)
    elif distribution == "exponential":
        return p[1] + np.random.exponential(max(p[0], 1e-9), size)
    elif distribution == "poisson":
        return p[1] + np.random.poisson(max(p[0], 1e-9), size)
    elif distribution == "binomial":
        return np.random.binomial(max(int(p[0]), 1), min(max(p[1], 0.0), 1.0), size)
    elif distribution == "lognormal":
        return np.random.lognormal(p[0], max(p[1], 1e-9), size)
    else:
        raise ValueError(f"Unknown distribution: {distribution}")


def sample_values(value_spec: Dict, size: int, min_bound: Optional[float], max_bound: Optional[float]) -> List[float]:
    """value_spec is either {"mode": "manual", "value": X} or {"mode": "distribution", ...}.
    min_clamp/max_clamp in the spec (from the range slider) further narrow the bounds."""
    if value_spec.get("mode") == "manual":
        return [float(value_spec["value"])] * size

    slider_lo = value_spec.get("min_clamp")
    slider_hi = value_spec.get("max_clamp")
    if slider_lo is not None:
        min_bound = slider_lo if min_bound is None else max(min_bound, float(slider_lo))
    if slider_hi is not None:
        max_bound = slider_hi if max_bound is None else min(max_bound, float(slider_hi))

    samples = sample_distribution(value_spec["distribution"], value_spec["params"], size)
    if min_bound is not None:
        samples = np.clip(samples, min_bound, None)
    if max_bound is not None:
        samples = np.clip(samples, None, max_bound)
    return samples.tolist()


def tick_align_bounds(min_bound: Optional[float], max_bound: Optional[float], qtick: float) -> Tuple[Optional[float], Optional[float]]:
    """
    BUG FIX (2026-08, item 2 -- QTick/price-distribution range guarantee):
    sample_values() clips samples to [min_bound, max_bound] BEFORE
    encode_price() rounds the result to the nearest multiple of qtick --
    so a sample clipped right at max_bound (or min_bound) could round
    PAST it after encoding (e.g. max_price=195 with qtick=10: a sample
    clipped to 195 rounds to 200 at encode time, exceeding the
    instrument's real max price). That's a real bound violation, not
    just a display quirk -- the wire-encoded price can end up outside
    the range the user configured.

    Fix: round the BOUNDS themselves onto the tick grid before sampling
    (ceil the low end up, floor the high end down) so every sample that
    survives clipping already sits inside a range whose edges are
    themselves valid tick multiples -- encode_price()'s rounding can
    then never push a sample outside [min_bound, max_bound]. This also
    avoids an artificial pile-up of samples exactly AT the raw boundary,
    which a naive "clamp the final encoded value back into range" fix
    would cause -- the distribution still samples and rounds naturally
    across the tick-aligned range instead.

    qtick <= 0 (shouldn't happen, but defensively) or a range narrower
    than one tick step are handled by falling back to the original
    bound(s) unchanged / collapsing to a single valid value respectively.
    """
    if not qtick or qtick <= 0:
        return min_bound, max_bound
    lo = math.ceil(min_bound / qtick) * qtick if min_bound is not None else None
    hi = math.floor(max_bound / qtick) * qtick if max_bound is not None else None
    if lo is not None and hi is not None and lo > hi:
        # Configured range is narrower than one tick step -- collapse to
        # a single valid tick value rather than leaving an inverted range.
        lo = hi
    return lo, hi


# ============================================================================
# FIELD ENCODING HELPERS
# ============================================================================

def zfill_numeric(value, length: int) -> str:
    """Right-justified, zero-padded -- for genuinely numeric (9-type)
    fields. build_message()'s generic padding is left-justify-with-spaces,
    which is correct for alphanumeric (X-type) fields but wrong for
    fixed-width numeric ones, so numeric fields are pre-formatted here.

    'value' may arrive as a plain int/float (internal defaults) OR as a
    string (every field_overrides value from the frontend is a string,
    since it comes straight from an HTML input's .value) -- coerce safely
    either way instead of crashing on round(str)."""
    try:
        numeric_value = float(value)
    except (TypeError, ValueError):
        numeric_value = 0
    return str(int(round(numeric_value))).zfill(length)[-length:]


def encode_price(value: float, decimals: int = 2, qtick: float = 1) -> Tuple[str, str]:
    """Returns (IFt, QMt) for a PRICE_AGGREGATE-shaped field. IFt encodes
    sign + decimal count (0-9 positive, A-J negative); QMt is the value's
    digits with the decimal point removed, zero-padded to 9 chars.

    QTICK (2026-08): the authorized price fluctuation / minimum tick
    size. The encoded price is rounded to the nearest multiple of QTICK
    in REAL terms -- a fixed, real-world price step -- regardless of how
    many decimals THIS particular message happens to encode with (IFt).
    Worked out from the exact examples given: QTick=10 must produce 120,
    120.0, 120.00, 120.000 at IFt=0,1,2,3 respectively -- the real tick
    (10) stays constant; only how many trailing zeros are actually
    written shifts with the decimal count. In the scaled/QMt integer
    domain (value * 10**decimals), this means rounding to the nearest
    multiple of (qtick * 10**decimals), not a hardcoded 10 -- the
    previous version of this function unconditionally rounded to a
    hardcoded 10 regardless of context, which is exactly what was wrong.
    qtick=1 (the default) means "no coarser step than the decimal
    precision itself" -- e.g. at decimals=2, prices can land on any cent,
    matching the ORIGINAL pre-tick-size behavior for anyone not using
    this field yet.
    """
    negative = value < 0
    scaled = int(round(abs(value) * (10 ** decimals)))
    granularity = int(round(qtick * (10 ** decimals)))
    if granularity > 0:
        scaled = int(round(scaled / granularity)) * granularity
    ift_positive = "0123456789"
    ift_negative = "ABCDEFGHIJ"
    ift = (ift_negative if negative else ift_positive)[decimals]
    qmt = str(scaled).zfill(9)[-9:]
    return ift, qmt


def make_lrf_int_adf_msg(name_prefix: str, counter: int) -> str:
    """name (<=6 chars, zero-padded/truncated) + zero-padded counter filling
    the remaining bytes of the 16-byte field."""
    name_part = (name_prefix or "ORD")[:6].ljust(6, "0")
    counter_part = str(counter).zfill(16 - len(name_part))[-(16 - len(name_part)):]
    return name_part + counter_part


def derive_broker_from_account(account: str) -> str:
    """CIdAdfEmet is no longer independently searched/selected -- it's
    ALWAYS derived from the chosen account (NCptePosIptOm): first 3 bytes
    + 5 padding spaces = 8 bytes total, matching CIdAdfEmet's field width."""
    return (str(account or "")[:3].ljust(3, " ") + " " * 5)[:8]


def derive_cid_ng_sai(broker: str, cvilmbr: str, csec: str) -> str:
    return (broker[:3].ljust(3, " ") + cvilmbr + csec)[:8]


def derive_cbq(broker: str) -> str:
    return (broker[:3].ljust(3, " ") + "-")[:4]


# ============================================================================
# CORE GENERATION
# ============================================================================

ACCOUNT_POOL_MAX = int(os.getenv("ACCOUNT_POOL_MAX", "200000"))


def plan_accounts(pool: List, start: int, sides: str, seed: int) -> Tuple[List[str], List[str]]:
    """Which client each order uses, so that clients are used as EVENLY as possible instead of drawn at random with replacement.

    Order number k (counted over the whole job, `start` is the first index of this chunk) takes the client at place k % N of a shuffled
    list of the N distinct clients; every full run of N orders reshuffles the list. So the first N orders use every client exactly once,
    the next N again every client once, and so on -- no client is used a second time before all the others have been used, and the
    counts of any two clients never differ by more than one. The result depends only on (seed, k): chunks can be built in any order,
    by Python or by the Go workers, and still deal exactly the same cards.

    Returns (account per order, buyer account per order). The second list is only filled for cross orders ('2'), where the buyer must
    share the first three characters (the broker) of the seller: the seller comes from the shuffled stream above, the buyer is rotated
    through the OTHER accounts of that broker, one step further each cycle, so a seller meets a different buyer every time."""
    pool = list(dict.fromkeys(str(a) for a in (accounts for accounts in pool if accounts not in (None, ""))))
    n = len(sides)
    if not pool:
        return [""] * n, [""] * n
    c = len(pool)
    by_broker: Dict[str, List[str]] = {}
    for a in pool:
        by_broker.setdefault(a[:3], []).append(a)
    rank = {a: r for grp in by_broker.values() for r, a in enumerate(grp)}
    acct: List[str] = []
    buyer: List[str] = []
    perm_cache: Dict[int, np.ndarray] = {}

    def raw_perm(cycle: int) -> np.ndarray:
        return np.random.default_rng([seed & 0xFFFFFFFF, (seed >> 32) & 0x3FFFFFFF, cycle]).permutation(c)

    def perm_for(cycle: int) -> np.ndarray:
        # No back-to-back repeat at the seam between two rounds (demand 3): when a round would start with the client the previous round
        # ended with, its first two places are swapped. Swapping places 0 and 1 never changes a round's LAST place when c >= 3, so the fix
        # depends only on (seed, cycle) and every chunk -- Python or Go -- still deals the same cards. Two clients simply alternate.
        if c == 2:
            return np.array([0, 1])
        p = raw_perm(cycle)
        if cycle > 0 and c >= 3 and p[0] == raw_perm(cycle - 1)[-1]:
            p = p.copy(); p[0], p[1] = p[1], p[0]
        return p

    for off in range(n):
        k = start + off
        cycle, pos = divmod(k, c)
        perm = perm_cache.get(cycle)
        if perm is None:
            if len(perm_cache) > 8:
                perm_cache.clear()
            perm = perm_cache[cycle] = perm_for(cycle)
        seller = pool[int(perm[pos])]
        acct.append(seller)
        if sides[off] == "2":
            others = [a for a in by_broker.get(seller[:3], []) if a != seller] or by_broker.get(seller[:3], [seller])
            buyer.append(others[(rank[seller] + cycle) % len(others)])        # one step further every cycle: a seller meets each other account of its broker in turn
        else:
            buyer.append("")
    return acct, buyer


def cross_pool_warning(pool: List) -> bool:
    """True when some broker has fewer than two accounts in the pool (its cross orders must then use one account on both legs)."""
    groups: Dict[str, set] = {}
    for a in pool:
        if a not in (None, ""):
            groups.setdefault(str(a)[:3], set()).add(str(a))
    return any(len(g) < 2 for g in groups.values())


def _build_order_lines(
    sides: List[str],
    qty_samples_raw: List[float],
    price_samples: List[float],
    stop_price_samples: List[float],
    qty_bound_by_side: Dict[str, Optional[float]],
    price_decimals: int, price_is_blank: bool, price_qtick: float,
    stop_price_decimals: int, stop_price_is_blank: bool, stop_price_qtick: float,
    isin: str, date_str: str, datetime_str: str,
    overrides: Dict, accounts_pool: List, name_prefix: str,
    counter_offset: int,
    acct_plan: Optional[Tuple[List[str], List[str]]] = None,
) -> Tuple[List[str], List[str]]:
    """Pure, picklable CPU-only body of the per-order encoding loop --
    everything generate_orders() needs BEFORE this (instrument lookup,
    account-pool fetch, numpy sampling) stays in generate_orders() itself
    since those touch async I/O (Oracle) that can't cross a process
    boundary. This function only does in-memory field derivation +
    SLEMessageParser.build() -- no I/O, no shared state -- which is
    exactly what makes it safe (and worthwhile) to run inside a
    cpu_pool worker process. See cpu_pool.py and _GEN_CHUNK's comment
    for why.

    `counter_offset` is this chunk's starting index within the FULL
    order list (0 for the first chunk, _GEN_CHUNK for the second, ...)
    so LRfIntAdfMsg's embedded counter stays globally unique/sequential
    across chunks exactly as it was when this was one single loop.
    """
    warnings: List[str] = []
    cross_broker_mismatch_warned = [False]  # mutable single-item list used as a closure-safe flag
    lines: List[str] = []

    def qty_bound_for_side(side: str):
        if side == "A":
            return qty_bound_by_side.get("buy")
        return qty_bound_by_side.get("sell")  # V or cross use sell-side cap

    for i, side in enumerate(sides):
        qty_bound = qty_bound_for_side(side)
        qty = max(0, min(qty_samples_raw[i], qty_bound) if qty_bound is not None else qty_samples_raw[i])
        price = price_samples[i]

        # ── Broker + account resolution ─────────────────────────────────────
        # CIdAdfEmet is no longer independently chosen -- it's ALWAYS derived
        # from whichever account (NCptePosIptOm) gets picked for this order.
        if acct_plan is not None:
            # Balanced assignment decided up front (plan_accounts): the clients are dealt out evenly, not drawn at random
            account = acct_plan[0][i]
            if side == "2":
                broker = derive_broker_from_account(account)
                sell_account = account
                account = acct_plan[1][i] or sell_account
            else:
                broker = derive_broker_from_account(account)
        elif side == "2":
            # Cross: buyer and seller MUST share the same broker (same
            # first-3-byte prefix of NCPTEOMSB). Pick a seller account first,
            # then restrict the buyer pick to accounts sharing that prefix.
            sell_account = random.choice(accounts_pool) if accounts_pool else ""
            broker = derive_broker_from_account(sell_account)
            broker_prefix = str(sell_account)[:3] if sell_account else ""

            matching_buy_accounts = (
                [a for a in accounts_pool if str(a)[:3] == broker_prefix and a != sell_account]
                if broker_prefix else []
            )
            if not matching_buy_accounts:
                # No OTHER account shares this broker -- allow the same
                # account on both legs rather than breaking the "same
                # broker" rule, but only warn about it once.
                matching_buy_accounts = (
                    [a for a in accounts_pool if str(a)[:3] == broker_prefix] if broker_prefix else accounts_pool
                )
                if accounts_pool and not cross_broker_mismatch_warned[0]:
                    warnings.append(
                        "Cross orders need at least two DIFFERENT accounts sharing the same broker prefix in "
                        "the loaded pool — some cross orders may reuse the same account on both legs. Load a "
                        "broader query (e.g. matching more NCPTEOMSB values under that broker) to fix this."
                    )
                    cross_broker_mismatch_warned[0] = True
            account = random.choice(matching_buy_accounts) if matching_buy_accounts else sell_account
        else:  # buy or sell — identical treatment, order side does not restrict the account pool
            account = random.choice(accounts_pool) if accounts_pool else ""
            broker = derive_broker_from_account(account)

        # BUG FIX (item 3, 2026-08): `or` treats an intentionally-sent
        # empty string (blank) the SAME as "no override provided at all",
        # silently replacing a genuine "blank" choice with a random/
        # default value instead of respecting it -- exactly the opposite
        # of "blank simply means spaces". Explicit None-checks fix it,
        # matching the pattern used everywhere else in this function.
        cvilmbr_raw = overrides.get("AdonCompOmAplKL_CBIC_CVilMbr")
        cvilmbr = cvilmbr_raw if cvilmbr_raw is not None else random.choice(["98", "96"])
        csec_raw = overrides.get("AdonCompOmAplKL_CBIC_CSec")
        csec = csec_raw if csec_raw is not None else "001"

        ift, qmt = (' ', ' ' * 9) if price_is_blank else encode_price(price, price_decimals, price_qtick)
        stop_ift, stop_qmt = (' ', ' ' * 9) if stop_price_is_blank else encode_price(stop_price_samples[i], stop_price_decimals, stop_price_qtick)

        fields = {
            "LRfIntAdfMsg": make_lrf_int_adf_msg(name_prefix, counter_offset + i + 1),
            "CFon": "0001",
            "DSaiOM": overrides.get("DSaiOM", date_str),
            "NSeqOM": zfill_numeric(0, 6),
            "CValISIN": isin,
            "ISensOM": side,
            "QTitTotOM": zfill_numeric(qty, 12),
            "YPLimSaiOM": overrides.get("YPLimSaiOM", "L"),
            "PLimSaiOM_IFt": ift,
            "PLimSaiOM_QMt": qmt,
            "YValiOmNSC": overrides.get("YValiOmNSC", "J"),
            "DValiOM": overrides.get("DValiOM", date_str),
            "QTitMinOM": zfill_numeric(overrides.get("QTitMinOM", 0), 12),
            "QTitDvlOM": zfill_numeric(overrides.get("QTitDvlOM", 0), 12),
            "CIdAdfEmet": broker,
            "YOM": overrides.get("YOM", " "),
            "ICfmOM": overrides.get("ICfmOM", "0"),
            "IOMTrtPov": overrides.get("IOMTrtPov", "0"),
            "PDchOmStop_IFt": overrides.get("PDchOmStop_IFt", stop_ift),
            "PDchOmStop_QMt": overrides.get("PDchOmStop_QMt", stop_qmt),
            "QRestModAtd": zfill_numeric(overrides.get("QRestModAtd", 0), 12),
            "AdonCompOmAplKL_CIdNgSai": derive_cid_ng_sai(broker, cvilmbr, csec),
            "AdonCompOmAplKL_YCpteOM": overrides.get("AdonCompOmAplKL_YCpteOM", "1"),
            "AdonCompOmAplKL_NCptePosIptOm": account,
            "AdonCompOmAplKL_CIdOmNg": overrides.get("AdonCompOmAplKL_CIdOmNg", ""),
            "AdonCompOmAplKL_DHSaiOmAdf": overrides.get("AdonCompOmAplKL_DHSaiOmAdf", datetime_str),
            "AdonCompOmAplKL_CBIC_CBq": derive_cbq(broker),
            "AdonCompOmAplKL_CBIC_CPyMbr": overrides.get("AdonCompOmAplKL_CBIC_CPyMbr", "IR"),
            "AdonCompOmAplKL_CBIC_CVilMbr": cvilmbr,
            "AdonCompOmAplKL_CBIC_CSec": csec,
            "AdonCompOmAplKL_LSaiOM": overrides.get("AdonCompOmAplKL_LSaiOM", ""),
            "AdonCompOmAplKL_CIdMbrDestGupOm": overrides.get("AdonCompOmAplKL_CIdMbrDestGupOm", ""),
        }

        if side == "2":
            fields.update({
                "CIdNgSai_cross": derive_cid_ng_sai(broker, cvilmbr, csec),
                "YCpteOM_cross": overrides.get("YCpteOM_cross", "1"),
                "NCptePosIptOm_cross": sell_account,
                "CIdOmNg_cross": overrides.get("CIdOmNg_cross", ""),
                "DHSaiOmAdf_cross": overrides.get("AdonCompOmAplKL_DHSaiOmAdf", datetime_str),
                "CBq_cross": derive_cbq(broker),
                "CPyMbr_cross": fields["AdonCompOmAplKL_CBIC_CPyMbr"],
                "CVilMbr_cross": cvilmbr,
                "CSec_cross": csec,
                "LSaiOM_cross": overrides.get("LSaiOM_cross", ""),
                "CIdMbrDestGupOm_cross": overrides.get("CIdMbrDestGupOm_cross", ""),
            })

        # Manual overrides win over everything computed above, for any field
        # the user typed a literal value for (per your "custom manual value
        # entry for every field" requirement).
        for key, value in overrides.items():
            if key in fields:
                fields[key] = str(value)

        if side == "2":
            app_data = SLEMessageParser.build(fields, SLE0001_0002_FIELDS_WITH_CROSS, SLE0001_0002.MAX_SIZE)
        else:
            # BUG FIX: previously this always built at MAX_SIZE (311 bytes,
            # padded with spaces) via build_message()'s existing behavior
            # for message_type '0001'/'0002' — harmless for the single-order
            # Parse/Edit UI path (where that convention already existed),
            # but for bulk-generated files this would make EVERY plain
            # buy/sell order 311 bytes long, indistinguishable BY LENGTH
            # from a real cross order to any receiver that checks length
            # (including our own parser's is_cross_order_length check).
            # Non-cross orders must build at the true 227-byte minimum size.
            app_data = SLEMessageParser.build(fields, SLE0001_0002.FIELDS, SLE0001_0002.MIN_SIZE)

        admin_data = [" "] * ADMIN_DATA_SIZE
        broker_code = broker[:BROKER_CODE_ADMIN_LENGTH].ljust(BROKER_CODE_ADMIN_LENGTH)
        for j, ch in enumerate(broker_code):
            admin_data[BROKER_CODE_ADMIN_OFFSET + j] = ch

        lines.append("".join(admin_data) + app_data)

    return lines, warnings


async def generate_orders(
    spec: Dict, refdata,
    progress_cb: Optional[Callable[[int, int], Awaitable[None]]] = None,
    line_sink: Optional[Callable[[List[str]], Awaitable[None]]] = None,
    file_sink: Optional[Callable[[str], Awaitable[int]]] = None,
) -> Tuple[List[str], List[str]]:
    """
    line_sink: optional async callback(chunk_lines). When given, finished chunks are handed to it (the HTTP endpoint writes them
    to a spool file) and NOT kept in memory, so a 1,000,000-order generation needs a few MB instead of ~2 GB (the old
    all-in-memory path got the backend OOM-killed -> nginx "HTTP 502"). The returned list is then empty.

    file_sink: optional async callback(path) -> number_of_lines. When Go workers produced a chunk it already sits in the
    spool volume as a finished file; the sink appends it to the output and deletes it (no per-line Python work at all).
    Without a file_sink such a chunk is read back into lines and handed to line_sink.

    progress_cb: optional async callback(done_count, total_count), invoked
    after each _GEN_CHUNK-sized chunk finishes. Used by the caller (see
    main.py's /api/order-generator/generate) to push live progress over
    the user's existing WebSocket connection during a large generation --
    purely a UI convenience, generation proceeds identically without it.

    spec keys:
      order_mode: 'buy' | 'sell' | 'cross' | 'mixed'
      count: int
      instrument: str (ISIN)
      datetime: str, "YYYY-MM-DDTHH:MM:SS"
      broker: str (required for buy/cross; optional filter for sell)
      name_prefix: str
      account_mode: {"mode": "manual", "value": str} | {"mode": "auto"}
      price: value_spec (see sample_values)
      quantity: value_spec
      field_overrides: {field_name: literal_value, ...} -- applied last,
        wins over everything else, for ANY field (including derived ones).
      price_decimals: int (default 2)
      price_qtick: float (default 1) -- authorized price fluctuation /
        minimum tick size for PLimSaiOM, see encode_price()'s docstring
      stop_price_decimals: int (default 2)
      stop_price_qtick: float (default 1) -- same, for PDchOmStop

    Returns (lines, warnings). Each line = 362-byte admin data + SLE app
    data, ready to write one-per-line to the output file.
    """
    warnings: List[str] = []
    order_mode = spec["order_mode"]
    count = int(spec["count"])
    isin = spec["instrument"]
    overrides = spec.get("field_overrides", {}) or {}
    # BUG FIX (item 18, 2026-08): "(blank)" in the IFt dropdown was being
    # treated as "no explicit override, fall back to a default decimal
    # count" (2 for price_decimals, or price_decimals itself for
    # stop_price_decimals) -- meaning selecting blank NEVER actually
    # produced a blank field, it silently became "2" (or whatever the
    # main price used). That's exactly the bug you reported. Blank is now
    # a genuinely distinct state: the WHOLE PRICE_AGGREGATE field (both
    # IFt and QMt, all 10 bytes) is written as spaces -- no price is
    # encoded at all -- matching the same "truly blank, not a fallback
    # default" pattern used for DValiOM (item 17).
    price_decimals_raw = spec.get("price_decimals")
    price_is_blank = price_decimals_raw is None
    price_decimals = int(price_decimals_raw) if not price_is_blank else 2
    # QTick (2026-08): authorized price fluctuation / minimum tick size --
    # see encode_price()'s own docstring for the exact rule. Defaults to 1
    # (no coarser step than price_decimals itself) if the frontend doesn't
    # send it, matching behavior from before this field existed.
    price_qtick = float(spec.get("price_qtick") or 1)

    dt = datetime.fromisoformat(spec["datetime"])
    date_str = dt.strftime("%Y%m%d")
    datetime_str = dt.strftime("%Y%m%d%H%M%S")

    instrument = await refdata.get_instrument(isin)
    if not instrument:
        warnings.append(f"Instrument {isin} not found in synced reference data — proceeding without bounds clamping.")
        instrument = {"min_price": None, "max_price": None, "max_qty_buy": None, "max_qty_sell": None}

    # ── Decide the side of each of the `count` orders ───────────────────────
    # One BYTE per order (not one Python str in a list): 100 million orders cost 100 MB here instead of ~800 MB, and the
    # per-order samples below are drawn chunk by chunk (they are independent draws, so this is statistically identical to
    # drawing all of them up front) -- memory no longer grows with the size of the file.
    if order_mode == "mixed":
        # Random split close to 50/50, not exactly 50/50, per spec.
        p_buy = random.uniform(0.45, 0.55)
        num_buy = round(count * p_buy)
        sides_arr = np.full(count, ord("V"), dtype=np.uint8)
        sides_arr[:num_buy] = ord("A")
        np.random.shuffle(sides_arr)
    elif order_mode == "buy":
        sides_arr = np.full(count, ord("A"), dtype=np.uint8)
    elif order_mode == "sell":
        sides_arr = np.full(count, ord("V"), dtype=np.uint8)
    elif order_mode == "cross":
        sides_arr = np.full(count, ord("2"), dtype=np.uint8)
    else:
        raise ValueError(f"Unknown order_mode: {order_mode}")

    # ── Sample price/qty once per side that appears (independent bounds) ────
    # (per-side qty bound is now applied inside _build_order_lines, since
    # that's where each order's side is actually known -- see
    # qty_bound_by_side below, built right before the chunk-dispatch loop.)

    # BUG FIX (2026-08, item 2): bounds are tick-aligned BEFORE sampling --
    # see tick_align_bounds()'s own docstring for why (a sample clipped
    # right at the raw max/min could otherwise round PAST it once
    # encode_price() snaps it to the nearest qtick multiple below).
    price_lo, price_hi = tick_align_bounds(instrument.get("min_price"), instrument.get("max_price"), price_qtick)
    price_spec, qty_spec = spec["price"], spec["quantity"]            # sampled per chunk, see _slice() below

    # Stop trigger price (PDchOmStop) -- optional, same sampling machinery as
    # price/quantity. If the frontend didn't send a "stop_price" spec at all
    # (older callers), fall back to a manual 0 for every order, matching the
    # previous default behavior exactly.
    stop_price_spec = spec.get("stop_price", {"mode": "manual", "value": 0})
    stop_price_qtick = float(spec.get("stop_price_qtick") or 1)
    # Same tick-alignment fix as price above, applied before sampling.
    stop_price_lo, stop_price_hi = tick_align_bounds(instrument.get("min_price"), instrument.get("max_price"), stop_price_qtick)
    stop_price_decimals_raw = spec.get("stop_price_decimals")
    stop_price_is_blank = stop_price_decimals_raw is None
    stop_price_decimals = int(stop_price_decimals_raw) if not stop_price_is_blank else 2

    for _sp, _lo, _hi in ((price_spec, price_lo, price_hi), (qty_spec, 0, None), (stop_price_spec, stop_price_lo, stop_price_hi)):
        sample_values(_sp, 1, _lo, _hi)          # a bad distribution spec must fail here, before anything is written

    # ── Account pool ─────────────────────────────────────────────────────────
    # No eligibility/ownership filtering happens here at all any more — the
    # user's own WHERE clause against NSC_TCCPOSITIONS (typed in the
    # Positions & Accounts panel) already returns exactly the clients they
    # want for this generation run, for whichever side. Order side (buy/
    # sell/mixed) does NOT further filter or restrict which accounts are
    # usable — every account in the pool is equally valid for any side.
    #
    # The ONLY constraint enforced here is for Cross orders: buyer and
    # seller must share the same broker, which is derived from the first
    # 3 bytes of NCPTEOMSB (the account number) — not looked up from any
    # other column.
    preloaded_accounts = spec.get("accounts_pool")
    if preloaded_accounts:
        accounts_pool = preloaded_accounts
    else:
        # as many distinct clients as there are orders (demand 3: use the most clients, the fewest repeats), within a sane ceiling
        accounts_pool = await refdata.search_accounts("", limit=min(max(int(count), 1000), ACCOUNT_POOL_MAX))
    if not accounts_pool:
        warnings.append("No accounts loaded — press Load in the Positions & Accounts panel first, or accounts will be blank unless overridden.")

    counter_start = spec.get("counter_start", 1)
    name_prefix = spec.get("name_prefix", "")
    qty_bound_by_side = {"buy": instrument.get("max_qty_buy"), "sell": instrument.get("max_qty_sell")}

    # PERFORMANCE (2026-09, multi-user investigation -- see cpu_pool.py and
    # _GEN_CHUNK's own comments for the full "why"): the actual per-order
    # encoding work now runs in cpu_pool's worker PROCESSES, not inline on
    # this event loop. Dispatched in chunks rather than one call for the
    # whole batch so that (a) a very large generation doesn't monopolize
    # one pool worker for its entire duration -- other chunks, including
    # another user's, can interleave across the pool's workers -- and
    # (b) progress_cb can report real progress between chunks. `await
    # loop.run_in_executor(...)` itself yields this coroutine back to the
    # event loop for the whole duration of each chunk, which is a strictly
    # stronger guarantee than the old asyncio.sleep(0)-every-2000-orders
    # yield it replaces -- the event loop is completely free (not just
    # occasionally checked back in on) while a chunk is being built.
    loop = asyncio.get_event_loop()
    pool = cpu_pool.get_pool()
    total = count
    lines: List[str] = []
    produced = 0
    acct_seed = int(spec.get("account_seed") or random.getrandbits(62))              # one per job: the dealing order of the clients is random, but the same for every chunk
    if order_mode == "cross" and cross_pool_warning(accounts_pool):
        warnings.append("Cross orders need at least two DIFFERENT accounts sharing the same broker prefix in the loaded pool — some cross orders may reuse the same account on both legs. Load a broader query (e.g. matching more NCPTEOMSB values under that broker) to fix this.")
    warnings_seen = set(warnings)  # de-dupe the cross-broker-mismatch warning, which each chunk can independently raise

    def _args(start: int, end: int):
        n = end - start
        sides_chunk = sides_arr[start:end].tobytes().decode("latin-1")
        return (sides_chunk, sample_values(qty_spec, n, 0, None),   # clamp per-order below (bound varies by side)
                sample_values(price_spec, n, price_lo, price_hi), sample_values(stop_price_spec, n, stop_price_lo, stop_price_hi),
                qty_bound_by_side, price_decimals, price_is_blank, price_qtick,
                stop_price_decimals, stop_price_is_blank, stop_price_qtick,
                isin, date_str, datetime_str, overrides, accounts_pool, name_prefix, counter_start - 1 + start,
                plan_accounts(accounts_pool, start, sides_chunk, acct_seed))

    async def _local(index: int):
        start = index * _GEN_CHUNK
        return await loop.run_in_executor(pool, _build_order_lines, *_args(start, min(start + _GEN_CHUNK, total)))

    async def _chunks():
        """Yields (kind, value, warnings) in order: Go workers through the job distributor when some are alive,
        otherwise the local process pool."""
        nchunks = (total + _GEN_CHUNK - 1) // _GEN_CHUNK
        ctl = None
        try:
            import auth as _auth
            ctl = _auth.ctl()
        except Exception:
            ctl = None
        spool = os.getenv("GEN_SPOOL_DIR", "")
        capacity = await gen_dispatch.enabled(ctl, spool) if nchunks > 1 else 0
        if capacity:
            meta = {
                "qty_bound_by_side": qty_bound_by_side, "price_decimals": price_decimals, "price_is_blank": price_is_blank,
                "price_qtick": price_qtick, "stop_price_decimals": stop_price_decimals, "stop_price_is_blank": stop_price_is_blank,
                "stop_price_qtick": stop_price_qtick, "isin": isin, "date_str": date_str, "datetime_str": datetime_str,
                "overrides": gen_dispatch.normalise_overrides(overrides), "accounts_pool": [str(a) for a in accounts_pool],
                "name_prefix": name_prefix,
            }

            def _payload(i: int) -> dict:
                st = i * _GEN_CHUNK
                en = min(st + _GEN_CHUNK, total)
                a = _args(st, en)
                sd, q, pr, stp = a[:4]
                return {"sides": sd, "qty": q, "price": pr, "stop": stp, "counter_offset": counter_start - 1 + st, "acct": a[-1][0], "acct_buy": a[-1][1]}

            done = 0
            try:
                async for _i, kind, value, warns in gen_dispatch.run_chunks(ctl, spool, meta, nchunks, _payload, _local, capacity):
                    yield kind, value, warns
                    done += 1
                return
            except Exception as e:  # noqa: BLE001 -- distributor trouble must never fail a generation
                logger.warning("job distributor failed (%s); finishing the remaining chunks locally", e, exc_info=True)
        else:
            done = 0
        for index in range(done, nchunks):
            chunk_lines, chunk_warnings = await _local(index)
            yield "lines", chunk_lines, chunk_warnings

    async for kind, value, chunk_warnings in _chunks():
        if kind == "file":
            if file_sink is not None:
                produced += await file_sink(value)
            else:
                chunk_lines = gen_dispatch.read_lines(value)
                os.unlink(value)
                if line_sink is not None:
                    await line_sink(chunk_lines)
                    produced += len(chunk_lines)
                else:
                    lines.extend(chunk_lines)
                    produced = len(lines)
        else:
            chunk_lines = value
            if line_sink is not None:
                await line_sink(chunk_lines)
                produced += len(chunk_lines)
            else:
                lines.extend(chunk_lines)
                produced = len(lines)
        for w in chunk_warnings:
            if w not in warnings_seen:
                warnings.append(w)
                warnings_seen.add(w)
        if progress_cb is not None:
            try:
                await progress_cb(produced, total)
            except Exception as e:
                logger.warning(f"generate_orders: progress_cb failed (generation continues): {e}")

    return lines, warnings
