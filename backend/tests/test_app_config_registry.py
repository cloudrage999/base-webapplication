"""The settings shown in Configuration > Settings: every one has the words the page needs, values are checked by kind,
and install settings (the Redis URL) are not editable from the web page."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("ENVIRONMENT", "development")
import app_config as ac  # noqa: E402


def test_every_setting_is_described_for_people():
    for key, m in ac.REGISTRY.items():
        assert m.get("label") and m.get("description") and m.get("group") in ac.GROUPS, key
        assert m["kind"] in ("int", "choice", "text", "secret"), key
        if m["kind"] == "int":
            assert m["min"] <= int(m["default"]) <= m["max"] and m.get("unit"), key
        if m["kind"] == "choice":
            assert m["default"] in [c[0] for c in m["choices"]], key
        assert (m["kind"] == "secret") == m["secret"], key


def test_install_settings_are_not_editable_from_the_page():
    assert "REDIS_URL" not in ac.REGISTRY
    with pytest.raises(ValueError):
        import asyncio
        asyncio.run(ac.set_config("REDIS_URL", "redis://elsewhere:6379/0", updated_by="t"))


def test_numbers_are_checked_against_their_range():
    assert ac.normalize_value("BACKUP_INTERVAL_HOURS", " 12 ") == "12"
    for bad in ("0", "169", "6h", "", "1.5"):
        with pytest.raises(ValueError) as e:
            ac.normalize_value("BACKUP_INTERVAL_HOURS", bad)
        assert "Time between automatic backups" in str(e.value)      # the message names the setting as the page does


def test_a_choice_accepts_only_its_choices():
    assert ac.normalize_value("MFA_REQUIRED", "admins") == "admins"
    for bad in ("Admins", "yes", "", "everyone"):
        with pytest.raises(ValueError):
            ac.normalize_value("MFA_REQUIRED", bad)


def test_text_is_one_line_and_bounded():
    assert ac.normalize_value("CAPTCHA_SITE_KEY", "  abc  ") == "abc"
    for bad in ("a\nb", "x" * 257):
        with pytest.raises(ValueError):
            ac.normalize_value("CAPTCHA_SITE_KEY", bad)


def test_a_product_can_register_its_own_setting():
    ac.register("TEST_PRODUCT_LIMIT", {"default": "5", "label": "Test limit", "description": "d", "kind": "int",
                                       "min": 1, "max": 9, "unit": "items", "group": "Test product"})
    try:
        assert "Test product" in ac.GROUPS
        assert ac.normalize_value("TEST_PRODUCT_LIMIT", "9") == "9"
        with pytest.raises(ValueError):
            ac.normalize_value("TEST_PRODUCT_LIMIT", "10")
    finally:
        ac.REGISTRY.pop("TEST_PRODUCT_LIMIT", None)
        ac.GROUPS.remove("Test product")
