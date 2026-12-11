import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import fake_oracle as fo


def test_statement_shapes_the_app_sends():
    fo.ENABLED = True
    try:
        fo.reset()
        rows = fo.run("SELECT * FROM (SELECT CVAL, POMSAI, QTOT, NCPTEOMSB, ROWIDTOCHAR(ROWID) FROM NSC_TOMA WHERE CVAL = :isin "
                      "AND (IMAJOM IS NULL OR IMAJOM NOT LIKE 'X%') ORDER BY POMSAI DESC NULLS LAST, IPRI ASC) WHERE ROWNUM <= 3",
                      {"isin": fo.INSTRUMENTS[0][0]})
        assert len(rows) == 3 and len(rows[0][4]) == 18
        back = fo.run("SELECT * FROM NSC_TOMA WHERE ROWID = CHARTOROWID(:rid)", {"rid": rows[0][4]})
        assert len(back) == 1 and back[0][0] == rows[0][0]
        assert fo.run("SELECT owner, table_name FROM all_tables WHERE table_name LIKE :q ESCAPE '\\'", {"q": "%NSC\\_TOM%"})
        assert fo.run("SELECT SYS_CONTEXT('USERENV','SESSION_USER'), 1 FROM DUAL")[0][0] == "MARKET"
        try:
            fo.run("DELETE FROM NSC_TOMA")
            assert False
        except RuntimeError as e:
            assert "ORA-00900" in str(e)
    finally:
        fo.ENABLED = False
        fo.reset()
