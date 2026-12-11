"""
Common / predictable password check, used by security_utils.validate_password_strength -- the ONE function every
place that sets an account password goes through (create user, admin edit, admin reset, self-service change,
forced change, `manage.sh reset-admin`). Offline by design: a built-in list plus pattern rules, no network lookup.

A password is rejected when, after normalising (lower-case, leet-speak decoded, digits/symbols trimmed from the
ends), it equals a known common password or word, contains a well-known weak sequence, is a keyboard/number walk,
a repeated character/chunk, or a season/month + year pattern.
"""
import re

_WORDS = """
password pass passwd passw0rd pa55word p4ssword letmein welcome welcome1 admin administrator root toor user guest test tester testing demo
login master superuser super secret secure secrets qwerty qwertyuiop qwert asdf asdfgh asdfghjkl zxcv zxcvbn zxcvbnm azerty qazwsx qazwsxedc
1qaz2wsx 1q2w3e 1q2w3e4r 1q2w3e4r5t zaq12wsx abc abcd abcde abcdef abcdefg abcdefgh abc123 abcd1234 iloveyou iloveu ilovemyself loveme love lover
monkey dragon master shadow sunshine princess football baseball soccer hockey basketball batman superman spiderman ironman pokemon naruto
trustno1 changeme change default default1 temp temporary temp1 passme newpass newpassword oldpassword mypassword mypass yourpassword
football1 liverpool chelsea arsenal barcelona realmadrid manutd ferrari porsche mercedes bmw toyota honda
michael jessica jennifer ashley daniel charlie thomas hunter ranger jordan tigger buster soccer harley
hello hello1 helloworld hi hey whatever freedom starwars matrix computer internet network server system
google facebook twitter instagram youtube linkedin microsoft apple windows linux ubuntu debian centos redhat oracle mysql postgres postgresql redis kafka docker
marketsim marketsimulator market simulator trading trader tosee tehran iran persian farsi
january february march april may june july august september october november december
monday tuesday wednesday thursday friday saturday sunday spring summer autumn fall winter
nothing something anything everything nobody everybody anybody
111111 000000 123123 121212 654321 666666 696969 7777777 88888888 112233 123321 123654 987654321 987654 159753 147258369
123456 1234567 12345678 123456789 1234567890 12345 1234 123 0123456789 0987654321 1111111 11111111 00000000 99999999 12341234 1357924680
iloveyou1 superman1 qwerty1 qwerty12 qwerty123 qwerty1234 password1 password12 password123 password1234 admin1 admin12 admin123 admin1234 admin12345
root123 toor123 user123 guest123 test123 test1234 welcome123 welcome1234 letmein123 abc12345 pass123 pass1234 passw0rd1 p@ssw0rd p@ssword
""".split()
COMMON = frozenset(_WORDS)

_SEQ = ("0123456789", "9876543210", "abcdefghijklmnopqrstuvwxyz", "zyxwvutsrqponmlkjihgfedcba",
        "qwertyuiop", "poiuytrewq", "asdfghjkl", "lkjhgfdsa", "zxcvbnm", "mnbvcxz", "1qaz2wsx3edc", "qazwsxedcrfv")
_WEAK_SUBSTR = ("password", "passw0rd", "p4ssword", "pa55word", "qwerty", "asdfgh", "zxcvbn", "letmein", "iloveyou", "welcome",
                "administrator", "admin123", "trustno1", "changeme", "marketsim", "123456", "654321", "abcdef", "qazwsx", "1q2w3e")
_WORD_YEAR = re.compile(r"(spring|summer|autumn|winter|january|february|april|june|july|august|september|october|november|december|tehran|admin|market|trader)(19|20)\d\d")
_LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i", "8": "b", "9": "g"})
_SEASON_YEAR = re.compile(r"^(spring|summer|autumn|fall|winter|january|february|march|april|may|june|july|august|september|october|november|december|"
                          r"jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec|tehran|iran|admin|user|market|trader)(19|20)\d\d$")


def _variants(p: str):
    low = p.lower()
    yield low
    alnum = re.sub(r"[^a-z0-9]", "", low)
    yield alnum
    core = low.strip("0123456789!@#$%^&*()-_=+[]{};:'\",.<>/?\\|`~ ")
    yield core
    yield re.sub(r"[^a-z0-9]", "", core)
    for v in (low, alnum, core):
        yield v.translate(_LEET)
        yield re.sub(r"[^a-z]", "", v.translate(_LEET))


def is_common_password(password: str, username: str | None = None) -> bool:
    low = password.lower()
    if len(set(low)) <= 3:                                              # aaaaaaaa1!A, 1212121212
        return True
    for t in (low, low.strip("0123456789!@#$%^&*()-_=+[]{};:'\",.<>/?\\|`~ ")):
        for n in range(1, 5):                                           # abcabcabc1! , xyzxyz...
            if len(t) >= n * 3 and t == (t[:n] * (len(t) // n + 1))[:len(t)]:
                return True
    for seq in _SEQ:                                                    # 6+ characters of a straight run anywhere
        for i in range(0, len(seq) - 5):
            if seq[i:i + 6] in low:
                return True
    for v in _variants(password):
        if not v:
            continue
        if v in COMMON or _SEASON_YEAR.match(v) or _WORD_YEAR.search(v):
            return True
        if any(w in v for w in _WEAK_SUBSTR):
            return True
    if username and len(username) >= 3:
        u = username.lower()
        if u in low or u[::-1] in low:
            return True
    return False
