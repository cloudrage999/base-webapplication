# backend/config.py
import os
from dotenv import load_dotenv
from cryptography.fernet import Fernet

load_dotenv()

# ── SECURITY/CONFIG (2026-07): this class is now BOOTSTRAP SECRETS ONLY ────
# DATABASE_URL and ENCRYPTION_KEY genuinely cannot live anywhere except the
# environment: the app needs both before it can reach the app_config table
# in Postgres (DATABASE_URL to connect at all, ENCRYPTION_KEY to decrypt
# anything once it's there). JWT_SECRET stays here too since it protects
# the encryption key's own access path in spirit (kept simple, one class).
#
# REDIS_URL used to live here as well, but it
# don't need to -- by the time anything asks for them, Postgres is already
# reachable. They are now resolved at runtime via app_config.get_config(),
# which checks the database first (editable from Configuration tab ->
# System Configuration), then these environment variables as a fallback,
# then a hardcoded default. The env vars below are kept ONLY as that
# fallback layer, e.g. for a fresh install before anyone has touched the
# Configuration tab, or for ops to override in an emergency.
def read_secret(name: str, default: str = "") -> str:
    """Secret from env NAME, else from the file named by NAME_FILE (Docker secrets
    mount them under /run/secrets). The file wins so a rotated secret file takes effect
    on restart even if a stale env value is still around. Trailing newline stripped."""
    path = os.getenv(f"{name}_FILE")
    if path:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError as e:
            raise RuntimeError(f"{name}_FILE={path} is unreadable: {e}") from e
    return os.getenv(name, default)


def inject_password(url: str, password: str) -> str:
    """Put `password` into a URL that has none (user@host -> user:pw@host). A URL that
    already carries a password is left alone, so explicit overrides keep working."""
    if not password or "://" not in url:
        return url
    from urllib.parse import quote
    scheme, rest = url.split("://", 1)
    authority, sep, tail = rest.partition("/")
    if "@" in authority:
        userinfo, host = authority.rsplit("@", 1)
        if ":" in userinfo:
            return url                       # already has a password
        return f"{scheme}://{userinfo}:{quote(password, safe='')}@{host}{sep}{tail}"
    # redis://host:6379/0 -> redis://:pw@host:6379/0
    return f"{scheme}://:{quote(password, safe='')}@{authority}{sep}{tail}"


class Settings:
    # Database (bootstrap secret -- cannot move to the DB it connects to).
    # Password may come from POSTGRES_PASSWORD(_FILE) so it never sits in the URL / `docker inspect`.
    DATABASE_URL: str = inject_password(
        os.getenv("DATABASE_URL", "postgresql+asyncpg://postgres@postgres:5432/app_db"
                  if read_secret("POSTGRES_PASSWORD") else
                  "postgresql+asyncpg://postgres:change-me@postgres:5432/app_db"),   # development only: refused outside it
        read_secret("POSTGRES_PASSWORD"))

    # Fallback only -- see app_config.get_config("REDIS_URL")
    REDIS_PASSWORD: str = read_secret("REDIS_PASSWORD")
    REDIS_URL: str = inject_password(os.getenv("REDIS_URL", "redis://redis:6379/0"), read_secret("REDIS_PASSWORD"))

    # Security - Encryption key for credentials stored in the database (bootstrap secret)
    ENCRYPTION_KEY: str = read_secret("ENCRYPTION_KEY")

    # DEPRECATED / UNUSED (2026-10 audit): session tokens are opaque random strings
    # looked up in Redis (auth.create_token); no JWT is signed or verified anywhere.
    # Kept only so old .env files that still define it keep loading. Safe to delete.
    JWT_SECRET: str = read_secret("JWT_SECRET")

    # Environment
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development")
    
    def __init__(self):
        # HARDENING (2026-10): outside development a missing/weak secret is a
        # startup ERROR, not a silent fallback. Previously a missing
        # ENCRYPTION_KEY made every process generate its OWN random key, so with
        # 4 backends (or after any restart) credentials stored by one process
        # could not be decrypted by another.
        problems = []
        if self.is_production or os.getenv("REQUIRE_SECRETS", "0") == "1":
            if not self.ENCRYPTION_KEY:
                problems.append("ENCRYPTION_KEY is not set (generate one: python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\")")
            if ":change-me@" in self.DATABASE_URL:
                problems.append("DATABASE_URL has no real password: set POSTGRES_PASSWORD (docker/bootstrap-secrets.sh does it)")
        if problems:
            raise RuntimeError("Refusing to start with an insecure configuration:\n  - " + "\n  - ".join(problems))

        # Development convenience only: generate an ephemeral key.
        if not self.ENCRYPTION_KEY:
            self.ENCRYPTION_KEY = Fernet.generate_key().decode()
            print("WARNING: ENCRYPTION_KEY not set -- generated an EPHEMERAL key for this process (development only). "
                  "Stored credentials will not survive a restart.")

        self.fernet = Fernet(self.ENCRYPTION_KEY.encode())
    
    def encrypt_password(self, password: str) -> str:
        """Encrypt a password for storage (server credentials)"""
        return self.fernet.encrypt(password.encode()).decode()
    
    def decrypt_password(self, encrypted_password: str) -> str:
        """Decrypt a stored password for use (server connections)"""
        return self.fernet.decrypt(encrypted_password.encode()).decode()
    
    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"

settings = Settings()
