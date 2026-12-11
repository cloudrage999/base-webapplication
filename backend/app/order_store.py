"""Raw order frames, kept OUT of the per-order Redis record (tools-usage review #1).

The per-order record used to carry the whole raw order (~360 B) next to the status. Raw orders never change and are
only read for display / scenario capture, so they now live here in compressed runs of consecutive order ids:

    ordraw:{user}:{hub}:{first_id}   zlib(level 1) of the raw lines joined by "\\n"
    ordrawx:{user}:{hub}             zset  member "{first_id}:{count}"  score first_id   (lookup index)

One run = one bulk-send chunk (<= 500 orders), so a million orders is ~2 000 blobs and ~2 000 index entries instead of a
million string keys. Lookup of an id = ZREVRANGEBYSCORE on the index + one GET of the run; many ids of one run share the GET.
Everything expires with the same TTL as the order records.
"""
import bisect
import zlib
from typing import Dict, Iterable, List, Sequence, Tuple


_bin_clients: dict = {}


def _binary(redis):
    """The raw blobs are binary. The app's Redis client decodes every reply as UTF-8 (decode_responses=True), which would
    raise on a compressed blob, so blobs go through a twin client on the SAME connection settings without decoding."""
    key = id(redis.connection_pool)
    hit = _bin_clients.get(key)
    # keep the pool in the entry and compare identity: id() values are reused once a pool is garbage-collected,
    # which would hand back a client bound to a dead pool / closed event loop
    c = hit[1] if hit is not None and hit[0] is redis.connection_pool else None
    if c is None:
        import redis.asyncio as aredis
        pool = redis.connection_pool
        kw = dict(pool.connection_kwargs)
        if not kw.get("decode_responses"):
            c = redis
        else:
            kw["decode_responses"] = False
            c = aredis.Redis(connection_pool=type(pool)(connection_class=pool.connection_class, max_connections=getattr(pool, "max_connections", None), **kw))
        _bin_clients[key] = (redis.connection_pool, c)
    return c


def _runs(pairs: Sequence[Tuple[str, str]]) -> List[List[Tuple[int, str]]]:
    """Split (order_id, raw) pairs into runs of consecutive integer ids (non-numeric ids are skipped: not our orders)."""
    items = []
    for oid, raw in pairs:
        try:
            items.append((int(oid), raw))
        except (TypeError, ValueError):
            continue
    items.sort(key=lambda t: t[0])
    runs: List[List[Tuple[int, str]]] = []
    for it in items:
        if runs and it[0] == runs[-1][-1][0] + 1:
            runs[-1].append(it)
        else:
            runs.append([it])
    return runs


def _key(user_id, hub, first: int) -> str:
    return f"ordraw:{user_id}:{hub}:{first}"


def _idx(user_id, hub) -> str:
    return f"ordrawx:{user_id}:{hub}"


async def put(redis, user_id, hub, pairs: Sequence[Tuple[str, str]], ttl: int) -> None:
    """Store raw orders. One pipeline, no read-modify-write (nothing here is ever updated)."""
    runs = _runs(pairs)
    if not runs:
        return
    pipe = _binary(redis).pipeline(transaction=False)
    members = {}
    for run in runs:
        first = run[0][0]
        if any("\n" in raw for _, raw in run):      # a frame with a newline would break the line split: store each alone
            for i, raw in run:
                pipe.set(_key(user_id, hub, i), zlib.compress(raw.encode("utf-8"), 1), ex=ttl)
                members[f"{i}:1"] = i
            continue
        blob = zlib.compress("\n".join(r for _, r in run).encode("utf-8"), 1)
        pipe.set(_key(user_id, hub, first), blob, ex=ttl)
        members[f"{first}:{len(run)}"] = first
    pipe.zadd(_idx(user_id, hub), members)
    pipe.expire(_idx(user_id, hub), ttl)
    await pipe.execute()


async def get_many(redis, user_id, hub, order_ids: Iterable[str]) -> Dict[str, str]:
    """{order_id: raw} for the ids that are still stored (expired / never stored ids are simply absent)."""
    want: List[Tuple[str, int]] = []
    for oid in order_ids:
        try:
            want.append((oid, int(oid)))
        except (TypeError, ValueError):
            continue
    if not want:
        return {}
    pipe = redis.pipeline(transaction=False)
    for _, n in want:
        pipe.zrevrangebyscore(_idx(user_id, hub), n, "-inf", start=0, num=1)
    found = await pipe.execute()
    runs: Dict[int, int] = {}
    for (_, n), res in zip(want, found):
        if not res:
            continue
        m = res[0].decode() if isinstance(res[0], bytes) else res[0]
        first_s, count_s = m.split(":")
        first, count = int(first_s), int(count_s)
        if first <= n < first + count:
            runs[first] = count
    if not runs:
        return {}
    firsts = list(runs)
    blobs = await _binary(redis).mget([_key(user_id, hub, f) for f in firsts])
    lines: Dict[int, List[str]] = {}
    for f, blob in zip(firsts, blobs):
        if blob:
            try:
                text = zlib.decompress(blob).decode("utf-8")
                lines[f] = [text] if runs[f] == 1 else text.split("\n")   # a single frame may itself contain newlines
            except Exception:
                continue
    starts = sorted(lines)
    out: Dict[str, str] = {}
    for oid, n in want:
        k = bisect.bisect_right(starts, n) - 1
        if k >= 0:
            f = starts[k]
            ls = lines[f]
            if n < f + runs[f] and n - f < len(ls):
                out[oid] = ls[n - f]
    return out


async def delete_all(redis, user_id, hub) -> None:
    """Drop every raw run of this user+hub (session start / end). UNLINK in batches so Redis is never blocked."""
    idx = _idx(user_id, hub)
    members = await redis.zrange(idx, 0, -1)
    keys = []
    for m in members:
        m = m.decode() if isinstance(m, bytes) else m
        first, count = m.split(":")
        keys.append(_key(user_id, hub, int(first)))
    for i in range(0, len(keys), 1000):
        await redis.unlink(*keys[i:i + 1000])
    await redis.unlink(idx)
