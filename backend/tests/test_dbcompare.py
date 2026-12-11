"""Database Comparison Studio: canonicalization, filters, suggestions, mapping validation, and a real comparison run
against a throw-away PostgreSQL (skipped when none can be started) covering every classification, pause/resume and
idempotent bucket redo."""
import asyncio
import datetime as dt
import os
import sys
from decimal import Decimal

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
from dbcompare import canon as C  # noqa: E402
from dbcompare import filters as F  # noqa: E402
from dbcompare import suggest as SG  # noqa: E402

POL = C.policy_of({})


# ---- canonicalization -------------------------------------------------------------------------------------------------------
def test_decimals_never_go_through_float():
    a = C.canon(Decimal("0.1") + Decimal("0.2"), "decimal", POL)
    b = C.canon(Decimal("0.3"), "decimal", POL)
    assert a == b == ("n", "0.3")
    assert C.canon(Decimal("1.50"), "decimal", POL) == C.canon(Decimal("1.5"), "decimal", POL) == ("n", "1.5")
    assert C.canon(Decimal("1E+2"), "decimal", POL) == ("n", "100")
    big = Decimal("12345678901234567890.123456789")
    assert C.canon(big, "decimal", POL) == ("n", "12345678901234567890.123456789")    # float would lose digits
    assert C.canon(5, "integer", POL) == C.canon(Decimal("5.000"), "decimal", POL)


def test_null_is_not_empty_unless_policy_says_so():
    assert C.canon("", "text", POL) == ("s", "") and C.canon(None, "text", POL) is None
    p = C.policy_of({"null_equals_empty": True})
    assert C.canon("", "text", p) is None
    p = C.policy_of({"null_equals_empty": True, "trim": "both"})
    assert C.canon("   ", "text", p) is None


def test_text_policies():
    assert C.canon("abc  ", "text", POL) != C.canon("abc", "text", POL)
    assert C.canon("abc  ", "text", C.policy_of({"trim": "right"})) == C.canon("abc", "text", POL)
    assert C.canon("ABC", "text", C.policy_of({"case_insensitive": True})) == C.canon("abc", "text", C.policy_of({"case_insensitive": True}))
    assert C.canon("é", "text", POL) == C.canon("é", "text", POL)      # Unicode NFC


def test_timestamps_round_like_the_database_and_compare_in_utc():
    p = C.policy_of({"timestamp_precision": "ms"})
    t = dt.datetime(2026, 1, 1, 10, 0, 0, 123500)
    assert C.canon(t, "timestamp", p) == ("t", "2026-01-01T10:00:00.124000")       # half up, as TIMESTAMP(3)
    assert C.canon(dt.datetime(2026, 1, 1, 23, 59, 59, 999600), "timestamp", p)[1] == "2026-01-02T00:00:00.000000"
    aware = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone(dt.timedelta(hours=3, minutes=30)))
    assert C.canon(aware, "timestamptz", POL) == C.canon(dt.datetime(2026, 1, 1, 8, 30), "timestamp", POL)
    assert C.canon_eq(C.canon(dt.date(2026, 1, 1), "date", POL), C.canon(dt.datetime(2026, 1, 1), "timestamp", POL))


def test_keys_are_collision_safe_and_null_keys_are_none():
    k1 = C.encode_key([("s", "ab"), ("s", "c")])
    k2 = C.encode_key([("s", "a"), ("s", "bc")])
    assert k1 != k2
    assert C.encode_key([("s", "1")]) != C.encode_key([("n", "1")])                 # typed
    assert C.encode_key([("s", "a"), None]) is None
    assert C.fingerprint([("s", "x"), None]) != C.fingerprint([None, ("s", "x")])


def test_transform_dsl_is_constrained():
    assert C.apply_transforms("  Abc ", C.validate_transforms([{"op": "trim"}, {"op": "upper"}])) == "ABC"
    assert C.apply_transforms(Decimal("2.675"), C.validate_transforms([{"op": "round", "args": [2]}])) == Decimal("2.68")
    assert C.apply_transforms(None, C.validate_transforms([{"op": "default", "args": ["n/a"]}])) == "n/a"
    for bad in ([{"op": "eval", "args": ["1"]}], [{"op": "round", "args": [99]}], [{"op": "substr", "args": [0, 1]}], "trim"):
        with pytest.raises(ValueError):
            C.validate_transforms(bad)


def test_families():
    assert C.family("NUMBER", "oracle", 2) == "decimal" and C.family("NUMBER", "oracle", 0) == "integer"
    assert C.family("DATE", "oracle") == "timestamp" and C.family("date", "postgres") == "date"
    assert C.family("character varying(50)") == "text" and C.family("timestamp(3) without time zone") == "timestamp"
    assert C.compatibility("integer", "decimal") == "compatible" and C.compatibility("boolean", "timestamp") == "incompatible"


# ---- filters ----------------------------------------------------------------------------------------------------------------
COLS = {"id": "integer", "name": "text", "at": "timestamp", "amt": "decimal"}


def test_filter_compiles_to_parameterized_sql_for_both_engines():
    tree = {"type": "group", "op": "and", "children": [
        {"type": "cond", "column": "id", "cmp": "between", "value": "1", "value2": 100},
        {"type": "group", "op": "or", "not": True, "children": [
            {"type": "cond", "column": "name", "cmp": "like", "value": "x'; DROP TABLE t; --%"},
            {"type": "cond", "column": "amt", "cmp": "in", "values": ["1.5", 2]},
            {"type": "cond", "column": "at", "cmp": "is_null"}]}]}
    v = F.validate(tree, COLS)
    exprs = {k: f'"t0"."{k}"' for k in COLS}
    p = F.Params("postgres")
    sql = F.compile_filter(v, exprs, p)
    assert "DROP" not in sql and "$1" in sql and "$5" in sql
    assert p.values == [1, 100, "x'; DROP TABLE t; --%", Decimal("1.5"), 2]
    po = F.Params("oracle")
    assert ":p1" in F.compile_filter(v, exprs, po) and len(po.values) == 5


def test_filter_validation():
    for bad, msg in (({"type": "cond", "column": "nope", "cmp": "="}, "unknown column"),
                     ({"type": "cond", "column": "id", "cmp": "like", "value": "1%"}, "LIKE works on text"),
                     ({"type": "cond", "column": "id", "cmp": "=", "value": "abc"}, "not a valid"),
                     ({"type": "cond", "column": "id", "cmp": "between", "value": 5, "value2": 1}, "must not be greater"),
                     ({"type": "cond", "column": "id", "cmp": "in", "values": list(range(1001))}, "limited")):
        with pytest.raises(F.FilterError, match=msg):
            F.validate(bad, COLS)
    with pytest.raises(F.FilterError):
        F.quote('x"; drop', "postgres")


def test_dataset_join_sql():
    side = {"tables": [{"alias": "o", "schema": "s", "table": "orders"}, {"alias": "d", "schema": "s", "table": "details"}],
            "joins": [{"type": "left", "right": "d", "on": [["o", "id", "d", "order_id"]]}]}
    frm, _ = F.dataset_from(side, "postgres")
    assert frm == '"s"."orders" "o" LEFT JOIN "s"."details" "d" ON "o"."id" = "d"."order_id"'
    with pytest.raises(F.FilterError, match="joined"):
        F.dataset_from({"tables": side["tables"], "joins": []}, "postgres")


# ---- suggestions / validation -------------------------------------------------------------------------------------------------
def _col(name, typ, fam, ordinal, **k):
    return {"name": name, "type": typ, "family": fam, "ordinal": ordinal, "nullable": True, "comment": "", **k}


SRC = {"name": "customers", "pk": ["id"], "uniques": [], "columns": [_col("id", "integer", "integer", 1), _col("name", "varchar(100)", "text", 2, length=100),
                                                                       _col("balance", "numeric(12,2)", "decimal", 3, precision=12, scale=2), _col("notes", "text", "text", 4)]}
TGT = {"name": "clients", "pk": ["client_id"], "uniques": [], "columns": [_col("client_id", "integer", "integer", 1), _col("full_name", "varchar(50)", "text", 2, length=50),
                                                                          _col("balance", "numeric(14,4)", "decimal", 3, precision=14, scale=4), _col("created", "timestamp", "timestamp", 4)]}


def test_column_suggestions_with_reasons_and_warnings():
    s = [{**c, "alias": "t0"} for c in SRC["columns"]]
    t = [{**c, "alias": "t0"} for c in TGT["columns"]]
    out = SG.suggest_columns(s, t, ["id"], ["client_id"])
    pairs = {m["source"]["column"]: m["target"]["column"] for m in out}
    assert pairs == {"id": "client_id", "name": "full_name", "balance": "balance"}         # notes has no plausible partner
    assert all(m["status"] == "suggested" for m in out)                                      # never accepted by itself
    nm = next(m for m in out if m["source"]["column"] == "name")
    assert any("shorter" in w for w in nm["warnings"])
    key, why = SG.suggest_key(out, SRC, TGT)
    assert why == "source primary key" and len(key) == 1
    learned = SG.suggest_columns(s, t, ["id"], ["client_id"], {(SG.norm("notes"), SG.norm("created")): (3, 0)})
    assert any(m["source"]["column"] == "notes" and "accepted before" in " ".join(m["reasons"]) for m in learned)


def test_table_diff():
    d = SG.table_diff(SRC, TGT)
    by = {(r["source"] or {}).get("name") or (r["target"] or {}).get("name"): r for r in d["rows"]}
    assert by["balance"]["status"] == "different" and "precision_scale" in by["balance"]["issues"]
    assert by["id"]["status"] == "renamed" and by["notes"]["status"] in ("missing", "renamed")
    assert d["keys"]["same"] is False


def test_precision_mismatch_is_warned_before_the_run():
    def meta(cols):
        return {"schemas": [{"name": "s", "tables": [{"name": "t", "columns": [{"name": n, "type": t, "family": f, "scale": sc} for n, t, f, sc in cols]}]}]}
    src = meta([("ts", "timestamp with time zone", "timestamptz", None), ("amt", "numeric(14,4)", "decimal", 4), ("d", "DATE", "timestamp", None), ("same", "numeric(10,2)", "decimal", 2)])
    tgt = meta([("ts", "timestamp(3) with time zone", "timestamptz", None), ("amt", "numeric(12,2)", "decimal", 2), ("d", "TIMESTAMP(6)", "timestamp", 6), ("same", "numeric(10,2)", "decimal", 2)])
    side = {"tables": [{"alias": "t0", "schema": "s", "table": "t"}], "joins": []}
    cm = lambda c, **k: {"id": c, "source": {"alias": "t0", "column": c}, "target": {"alias": "t0", "column": c}, "status": "accepted", "compare": True, **k}  # noqa: E731
    ds = {"source": side, "target": side, "columns": [cm("ts"), cm("amt"), cm("d"), cm("same")]}
    w = SG.precision_warnings(ds, src, tgt, {})
    assert len(w) == 3 and "‘ms’" in w[0] and "decimal places to 2" in w[1] and "‘s’" in w[2]
    assert SG.precision_warnings(ds, src, tgt, {"timestamp_precision": "s", "decimal_scale": 2}) == []
    ds["policy"] = {"timestamp_precision": "s", "decimal_scale": 2}                     # a dataset override counts too
    assert SG.precision_warnings(ds, src, tgt, {}) == []
    ds = {"source": side, "target": side, "columns": [cm("ts", source_transform=[{"op": "truncate_time", "args": ["second"]}]), cm("amt", status="rejected")]}
    assert SG.precision_warnings(ds, src, tgt, {}) == []                                # handled by a transform / not compared


def test_validation_blocks_unreviewed_suggestions_at_approval():
    meta_s = {"schemas": [{"name": "a", "tables": [SRC]}]}
    meta_t = {"schemas": [{"name": "b", "tables": [TGT]}]}
    s = [{**c, "alias": "t0"} for c in SRC["columns"]]
    t = [{**c, "alias": "t0"} for c in TGT["columns"]]
    cms = SG.suggest_columns(s, t, ["id"], ["client_id"])
    key, _ = SG.suggest_key(cms, SRC, TGT)
    doc = {"datasets": [{"id": "c", "name": "customers", "relation": "1:1", "source": {"tables": [{"alias": "t0", "schema": "a", "table": "customers"}]},
                         "target": {"tables": [{"alias": "t0", "schema": "b", "table": "clients"}]}, "columns": cms, "key": key}]}
    assert SG.validate_mapping(doc, meta_s, meta_t)["ok"]
    v = SG.validate_mapping(doc, meta_s, meta_t, for_approval=True)
    assert not v["ok"] and any("still suggested" in e for e in v["errors"])
    for c in cms:
        c["status"] = "accepted"
    assert SG.validate_mapping(doc, meta_s, meta_t, for_approval=True)["ok"]
    doc["datasets"][0]["key"] = []
    assert any("no matching key" in e for e in SG.validate_mapping(doc, meta_s, meta_t)["errors"])


# ---- a real run against a throw-away PostgreSQL ------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def pg():
    from pg_helper import TempPg
    t = TempPg()
    if not t.url:
        pytest.skip("no PostgreSQL available for the integration test")
    yield t
    t.stop()


def test_full_run_every_classification_pause_resume(pg, tmp_path, monkeypatch):
    import asyncpg
    from sqlalchemy.ext.asyncio import create_async_engine
    from dbcompare import engine as E
    from dbcompare.adapters import PostgresAdapter
    from dbcompare.store import Store, js
    from dbcompare.worker import Runner

    monkeypatch.setattr(E, "WORK_DIR", str(tmp_path))
    raw = pg.url.replace("postgresql+asyncpg://", "postgresql://")
    user_host, rest = raw.split("://", 1)[1].split("@", 1)
    host, port_db = rest.split(":", 1)
    port, dbn = port_db.split("/", 1)

    async def go():
        c = await asyncpg.connect(raw)
        await c.execute("""
        DROP SCHEMA IF EXISTS s CASCADE; DROP SCHEMA IF EXISTS t CASCADE; CREATE SCHEMA s; CREATE SCHEMA t;
        CREATE TABLE s.acct (id INT PRIMARY KEY, code VARCHAR(20), amt NUMERIC(12,2), at TIMESTAMP);
        CREATE TABLE t.acct (id INT, code VARCHAR(20), amt NUMERIC(14,4), at TIMESTAMP(3));
        INSERT INTO s.acct SELECT g, 'C' || g, g * 1.25, TIMESTAMP '2026-01-01' + g * INTERVAL '1 second' + INTERVAL '1234 microseconds' FROM generate_series(1, 3000) g;
        INSERT INTO t.acct SELECT id, code, amt, at FROM s.acct WHERE id NOT IN (5, 6, 7);          -- 3 missing in target
        UPDATE t.acct SET amt = amt + 1 WHERE id IN (10, 11);                                         -- 2 modified
        UPDATE t.acct SET code = code || ' ' WHERE id = 12;                                            -- trailing space: modified unless trimmed
        INSERT INTO t.acct VALUES (4000, 'X', 1, now()), (20, 'C20', 25.00, TIMESTAMP '2026-01-01 00:00:20.001'), (NULL, 'N', 1, now());   -- extra, duplicate, null key
        ANALYZE;""")
        await c.close()
        engine = create_async_engine(pg.url)
        s = Store(engine)
        await s.ensure_schema()
        await s.exec("INSERT INTO dbc_policies (key, value) VALUES ('rows_per_bucket', '1000') ON CONFLICT (key) DO UPDATE SET value = '1000'")
        params = {"host": host, "port": int(port), "database": dbn, "username": user_host, "tls": {"mode": "disable"}}
        idents, metas = {}, {}
        for sch in ("s", "t"):
            idents[sch], metas[sch] = await PostgresAdapter({**params, "schemas": [sch]}, "").discover()
        pid = (await s.returning("INSERT INTO dbc_projects (name, owner_id) VALUES ('t', 1) RETURNING id"))["id"]
        cid = {}
        for sch in ("s", "t"):
            cid[sch] = (await s.returning("INSERT INTO dbc_connections (project_id, name, engine, environment, params, created_by) VALUES (:p, :n, 'postgres', 'test', CAST(:pr AS JSONB), 1) RETURNING id",
                                          p=pid, n=sch, pr=js({**params, "schemas": [sch]})))["id"]
        snap = {sch: (await s.returning("INSERT INTO dbc_snapshots (connection_id, metadata_version, identity, meta, checksum, table_count, created_by) VALUES (:c, 1, CAST(:i AS JSONB), CAST(:m AS JSONB), 'x', 1, 1) RETURNING id",
                                        c=cid[sch], i=js(idents[sch]), m=js(metas[sch])))["id"] for sch in ("s", "t")}
        st, tt = SG.find_table(metas["s"], "s", "acct"), SG.find_table(metas["t"], "t", "acct")
        cms = SG.suggest_columns([{**x, "alias": "t0"} for x in st["columns"]], [{**x, "alias": "t0"} for x in tt["columns"]], st["pk"], tt["pk"])
        for m in cms:
            m["status"] = "accepted"
        key, _ = SG.suggest_key(cms, st, tt)
        doc = {"datasets": [{"id": "acct", "name": "acct", "relation": "1:1", "source": {"tables": [{"alias": "t0", "schema": "s", "table": "acct"}]},
                             "target": {"tables": [{"alias": "t0", "schema": "t", "table": "acct"}]}, "columns": cms, "key": key}]}
        assert SG.validate_mapping(doc, metas["s"], metas["t"], for_approval=True)["ok"]
        mid = (await s.returning("INSERT INTO dbc_mappings (project_id, name, source_connection_id, target_connection_id, draft, created_by) VALUES (:p, 'm', :a, :b, CAST(:d AS JSONB), 1) RETURNING id",
                                 p=pid, a=cid["s"], b=cid["t"], d=js(doc)))["id"]
        vid = (await s.returning("INSERT INTO dbc_mapping_versions (mapping_id, version, doc, doc_hash, status, source_snapshot_id, target_snapshot_id, created_by) "
                                 "VALUES (:m, 1, CAST(:d AS JSONB), 'h', 'approved', :a, :b, 1) RETURNING id", m=mid, d=js(doc), a=snap["s"], b=snap["t"]))["id"]

        async def run(policy, pause_after=None):
            rid = (await s.returning("INSERT INTO dbc_runs (project_id, mapping_id, mapping_version_id, config, config_hash, status, canon_version, hash_alg, created_by) "
                                     "VALUES (:p, :m, :v, CAST(:c AS JSONB), 'h', 'running', :cv, :ha, 1) RETURNING id",
                                     p=pid, m=mid, v=vid, c=js({"mode": "full", "policy": policy, "snapshot": "consistent"}), cv=C.CANON_VERSION, ha=C.HASH_ALG))["id"]
            if pause_after is not None:
                real = E.DatasetJob.compare_bucket
                seen = {"n": 0}

                async def counting(self, b):
                    seen["n"] += 1
                    if seen["n"] == pause_after:
                        await s.exec("UPDATE dbc_runs SET status = 'pause_requested' WHERE id = :r", r=rid)
                    return await real(self, b)
                monkeypatch.setattr(E.DatasetJob, "compare_bucket", counting)
                assert await Runner(s, rid, "test").run() == "paused"
                monkeypatch.setattr(E.DatasetJob, "compare_bucket", real)
                done = await s.val("SELECT COUNT(*) FROM dbc_partitions WHERE run_id = :r AND part_no >= 0 AND status = 'completed'", r=rid)
                assert 0 < done < 4
                await s.exec("UPDATE dbc_runs SET status = 'running' WHERE id = :r", r=rid)
            status = await Runner(s, rid, "test").run()
            d = await s.one("SELECT counts FROM dbc_run_datasets WHERE run_id = :r", r=rid)
            n = await s.val("SELECT COUNT(*) FROM dbc_differences WHERE run_id = :r", r=rid)
            return status, d["counts"], n, rid

        status, cnt, stored, rid = await run({"timestamp_precision": "ms"})
        assert status.startswith("completed")
        assert cnt["rows_source"] == 3000 and cnt["rows_target"] == 3000
        assert cnt["missing_in_target"] == 3 and cnt["missing_in_source"] == 1 and cnt["modified"] == 3
        assert cnt["duplicate_key"] == 1 and cnt["null_key"] == 1
        assert cnt["identical"] + cnt["identical_normalized"] == 3000 - 3 - 3 - 1                 # 2,993
        assert cnt["identical_normalized"] > 0                                                  # numeric scale / ms precision only
        assert stored == cnt["differences"] == 9
        # trailing whitespace ignored by policy: one modified fewer
        status, cnt2, _, _ = await run({"timestamp_precision": "ms", "trim": "right"})
        assert cnt2["modified"] == 2
        # microsecond precision: the TIMESTAMP(3) target differs on every row
        status, cnt3, _, _ = await run({"timestamp_precision": "us"})
        assert cnt3["modified"] > 2900
        # pause mid-compare, resume: the same result, no duplicated differences
        status, cnt4, stored4, rid4 = await run({"timestamp_precision": "ms"}, pause_after=2)
        assert status.startswith("completed") and cnt4 == cnt and stored4 == 9
        cons = await s.val("SELECT consistency FROM dbc_runs WHERE id = :r", r=rid4)
        assert cons["status"] == "mixed" and len(cons["epochs"]) == 2
        await engine.dispose()

    asyncio.run(go())
