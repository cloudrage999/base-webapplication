import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("JWT_SECRET", "x"); os.environ.setdefault("ENVIRONMENT", "development")
import pytest
from security_utils import validate_password_strength, PasswordPolicyError

COMMON = ["Password1!", "Password123!", "Qwerty123!x", "Admin@12345", "P@ssw0rd123", "Welcome123!", "Summer2024!", "Iloveyou1!x", "Abcdef123!",
          "Passw0rd!!1", "Marketsim#1A", "Tehran2026!x", "123456Aa!!", "Aaaaaaaa1!A", "Xyzxyzxyz1!", "Letmein123!", "Changeme1!x", "1Qaz2wsx!A"]
GOOD = ["Fresh-Pass#2026x", "Tulip&Granite47", "r7!Kd9#vQm2z", "Blue-Harbor_58!"]


@pytest.mark.parametrize("pw", COMMON)
def test_common_rejected(pw):
    with pytest.raises(PasswordPolicyError):
        validate_password_strength(pw, "someone")


@pytest.mark.parametrize("pw", GOOD)
def test_good_accepted(pw):
    validate_password_strength(pw, "someone")


def test_username_variants_rejected():
    with pytest.raises(PasswordPolicyError):
        validate_password_strength("Zq9!bobby!Zq9", "bobby")
    with pytest.raises(PasswordPolicyError):
        validate_password_strength("Zq9!ybbob!Zq9", "bobby")   # reversed
