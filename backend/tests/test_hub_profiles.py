"""Per-hub profiles (window, rate) and the hub-config schema."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
import hub_profiles as hp  # noqa: E402


def test_presets():
    assert hp.preset("app")["window_size"] == 10000 and hp.preset("app")["rate_limit"] == 0
    cap = hp.preset("cap")
    assert cap["window_size"] == 50 and cap["rate_limit"] == 15 and cap["rate_mode"] == "shape"
    assert hp.preset("custom")["window_size"] is None
    with pytest.raises(ValueError):
        hp.preset("nope")


def test_resolve_explicit_values_win_over_the_profile():
    r = hp.resolve("cap", None, None, None, None)
    assert (r["window_size"], r["rate_limit"]) == (50, 15)
    r = hp.resolve("cap", 80, 0, None, "refuse")
    assert (r["window_size"], r["rate_limit"], r["rate_mode"]) == (80, 0, "refuse")   # an explicit 0 means unlimited, it is not "left out"


@pytest.mark.parametrize("kw", [dict(window_size=0), dict(window_size=100001), dict(rate_limit=-1), dict(rate_mode="burst"),
                                dict(rate_burst=2_000_000)])
def test_validate_rejects_bad_values(kw):
    base = dict(window_size=None, rate_limit=0, rate_burst=0, rate_mode="shape")
    base.update(kw)
    with pytest.raises(ValueError):
        hp.validate(**base)


def test_schema_accepts_and_rejects():
    from pydantic import ValidationError
    from schemas import HubConfigCreate
    ok = dict(hub_name="hubname", server_ip="10.0.0.1", sender_port=20010, receiver_port=20020, sender_username="SENDER1",
              receiver_username="RCV1", sender_password="password1", receiver_password="password2")
    c = HubConfigCreate(**ok)
    assert c.profile == "custom" and c.window_size is None and c.rate_limit is None and c.allow_fault_injection is False
    c = HubConfigCreate(**ok, profile="cap", rate_limit=20, rate_mode="refuse")
    assert (c.profile, c.rate_limit, c.rate_mode) == ("cap", 20, "refuse")
    for bad in (dict(profile="x"), dict(rate_mode="nope"), dict(window_size=0), dict(rate_limit=-5)):
        with pytest.raises(ValidationError):
            HubConfigCreate(**ok, **bad)


def test_loopback_preset_points_at_the_compose_service():
    p = hp.LOOPBACK_PRESET
    assert p["server_ip"] == "loopback" and p["sender_port"] == 20010 and p["receiver_port"] == 20020


def test_model_columns_and_defaults():
    from models import HubConfig
    cols = HubConfig.__table__.c
    for name in ("window_size", "rate_limit", "rate_burst", "hub_rate_limit", "rate_mode", "profile", "allow_fault_injection"):
        assert name in cols, name
    assert cols.window_size.nullable and not cols.rate_limit.nullable


def test_migration_and_schema_sql_agree():
    root = os.path.join(os.path.dirname(__file__), "..")
    mig = open(os.path.join(root, "scripts", "migrations", "0002_hub_rate_profile_fault.sql")).read()
    schema = open(os.path.join(root, "schema.sql")).read()
    for col in ("window_size", "rate_limit", "rate_burst", "hub_rate_limit", "rate_mode", "profile", "allow_fault_injection"):
        assert f"ADD COLUMN IF NOT EXISTS {col} " in mig and f"ADD COLUMN IF NOT EXISTS {col} " in schema, col
