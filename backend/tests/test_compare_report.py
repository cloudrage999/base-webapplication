from app.scenarios import report


def _run(i):
    return {"id": i, "name": i, "status": "done", "order_count": 2, "started_at": 1, "finished_at": 2, "hub": "h", "summary": {}, "outcomes": {}}


def test_comparison_has_field_and_db_tables_and_respects_selection():
    cmp = {"identical": False, "diff_orders": 1, "classes": [
        {"kind": "field", "key": "field|SLE0172|REJECT_REASON", "description": "d", "count": 1, "examples": [{"pos": 0, "from": "0", "to": "5"}], "top_values": [{"from": "0", "to": "5", "count": 1}]},
        {"kind": "field", "key": "field|SLE0172|PRICE", "description": "d", "count": 1, "examples": [{"pos": 1, "from": "1", "to": "2"}], "top_values": [{"from": "1", "to": "2", "count": 1}]}]}
    da = [{"table": "T", "column": "C", "key_value": "1", "after_order": 1, "expected": "9", "actual": ["9"], "result": "pass"}]
    db = [{"table": "T", "column": "C", "key_value": "1", "after_order": 1, "expected": "9", "actual": ["8"], "result": "fail"}]
    opt = report.compare_options(cmp, da, db)
    assert {f["key"] for f in opt["fields"]} == {"SLE0172.REJECT_REASON", "SLE0172.PRICE"}
    assert len(opt["db"]) == 1
    rep = report.build_comparison(_run("a"), _run("b"), cmp, "S", {"SLE0172.PRICE"}, da, db, None)
    assert [c["key"] for c in rep["classes"]] == ["field|SLE0172|PRICE"]
    assert rep["db_compare"][0]["same"] is False
    html = report.render_html(rep)
    assert "PRICE" in html and "REJECT_REASON" not in html and "differs" in html
    assert report.build_comparison(_run("a"), _run("b"), cmp, "S", None, da, db, set())["db_compare"] == []
