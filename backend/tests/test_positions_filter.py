import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest
from app.oracle_refdata import parse_positions_filter as pf

GOOD = [
    "CISIN='IRO1ABC0001'", "WHERE OWNERSHIPPOS > 100 AND SHORTSELLPOS = 0", "(CIDADC='X' OR CIDADC='Y') AND OWNERSHIPPOS>=5",
    "NCPTEOMSB LIKE 'A%'", "CISIN='O''Neil'", "CIDADC IN ('A','B','C')", "OWNERSHIPPOS BETWEEN 1 AND 50",
    "SHORTSELLPOS IS NULL", "CISIN NOT LIKE 'X%' AND CIDADC NOT IN ('Z')", "", "   ",
]
BAD = [
    "1=2 UNION SELECT USERNAME FROM ALL_USERS", "1=2) UNION SELECT PASSWORD FROM SYS.USER$ WHERE (1=1", "DBMS_LOCK.SLEEP(30)=0",
    "UTL_HTTP.REQUEST('http://x')='x'", "(SELECT COUNT(*) FROM ALL_OBJECTS)>0", "1=(SELECT 1 FROM DUAL)", "1=1 -- x",
    "1=1; DROP TABLE X", "CISIN='a' OR 1=1", "CISIN = ALL_USERS", "CISIN='a'\nUNION", "WHERE_X=1", "SYS.USER$ = 1",
    "CISIN='a' /* c */", "CIDADC IN (SELECT 1 FROM DUAL)", "x" * 201, "(CISIN='a'", "CISIN='a')", "CISIN='a' AND",
]

@pytest.mark.parametrize("t", GOOD)
def test_good(t):
    sql, binds = pf(t)
    assert "'" not in sql and all(f":{k}" in sql for k in binds)

@pytest.mark.parametrize("t", BAD)
def test_bad(t):
    with pytest.raises(ValueError):
        pf(t)

def test_literals_are_binds_not_sql():
    sql, b = pf("CISIN='x'' OR 1=1 --'")
    assert sql == "CISIN = :pf0" and b == {"pf0": "x' OR 1=1 --"}

def test_in_list_bound():
    sql, b = pf("CIDADC IN ('A','B')")
    assert sql == "CIDADC IN (:pf0, :pf1)" and b == {"pf0": "A", "pf1": "B"}
