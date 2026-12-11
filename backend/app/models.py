# backend/models.py
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text, BigInteger
from sqlalchemy.sql import func
from sqlalchemy.orm import declarative_base


Base = declarative_base()

class User(Base):
    __tablename__ = "users"
    
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)  # Bcrypt hash
    role = Column(String(20), default="user")
    # BOUNDS/CLEANUP (2026-09): email removed from the app entirely (per
    # request) -- no longer read, written, or shown anywhere. The column
    # itself is intentionally left OUT of this model (rather than kept
    # and just unused) so SQLAlchemy never references it again. If your
    # database still has the physical `email` column from before this
    # change, that's harmless -- it's simply never touched now. Drop it
    # for real, if you want the column gone from Postgres too, with:
    #   ALTER TABLE users DROP COLUMN email;
    # (not run automatically -- this project has no migration runner, see
    # schema.sql's own header comment, and dropping a live column is a
    # one-way action better left to you to run deliberately.)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    last_login = Column(DateTime(timezone=True))
    # SECURITY: forced password change after admin create/reset -- enforced
    # server-side in auth.get_current_user, not just hidden in the frontend.
    must_change_password = Column(Boolean, default=False, nullable=False)
    # multi-factor sign-in (TOTP): secret encrypted at rest; recovery codes stored as SHA-256 hashes (mfa.py)
    mfa_enabled = Column(Boolean, default=False, nullable=False, server_default="false")
    mfa_secret = Column(Text, nullable=True)
    mfa_recovery = Column(Text, nullable=True)
    mfa_enrolled_at = Column(DateTime(timezone=True), nullable=True)

class HubConfig(Base):
    __tablename__ = "hub_configs"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    hub_name = Column(String(100), nullable=False)
    server_ip = Column(String(45), nullable=False)
    sender_port = Column(Integer, nullable=False)
    receiver_port = Column(Integer, nullable=False)
    sender_username = Column(String(100), nullable=False)
    sender_password_encrypted = Column(Text, nullable=False)  # Fernet encrypted
    receiver_username = Column(String(100), nullable=False)
    receiver_password_encrypted = Column(Text, nullable=False)  # Fernet encrypted
    is_active = Column(Boolean, default=True)
    # Per-hub profile (migrations/0002): window / rate limits / fault-injection opt-in.
    window_size = Column(Integer, nullable=True)                      # None = global MMTP_WINDOW_SIZE
    rate_limit = Column(Integer, nullable=False, default=0, server_default="0")        # orders/s for this user on this hub, 0 = unlimited
    rate_burst = Column(Integer, nullable=False, default=0, server_default="0")        # 0 = one second of rate
    hub_rate_limit = Column(Integer, nullable=False, default=0, server_default="0")    # orders/s shared by everyone on this hub login
    rate_mode = Column(String(10), nullable=False, default="shape", server_default="shape")   # shape | refuse
    profile = Column(String(20), nullable=False, default="custom", server_default="custom")
    allow_fault_injection = Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())

    __table_args__ = (
        {"sqlite_autoincrement": True},
    )

class OrderCounter(Base):
    __tablename__ = "order_counters"
    
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    last_counter = Column(BigInteger, default=0)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

class UserDbConfig(Base):
    """
    Per-user Oracle DB config -- MULTI-SET: a user can save several named
    DB config sets (mirrors hub_configs' shape) and mark exactly one
    ACTIVE at a time. Not a "connection" the way a hub session is: no
    connect/disconnect state, no pool, nothing to kill -- oracle_refdata.py
    opens a fresh connection per query using whichever config is active,
    and closes it immediately after. Activating a different config just
    changes which row _get_user_oracle_creds() reads next time.
    """
    __tablename__ = "user_db_configs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    config_name = Column(String(100), nullable=False)
    db_name = Column(String(100), nullable=False)
    db_server_ip = Column(String(255), nullable=False)       # host name / IP (was 45: too short for FQDNs)
    db_port = Column(Integer, nullable=False, default=1521)
    db_sid = Column(String(100), nullable=True)
    # connection options (migration 0001): how to address the DB and how to log in
    db_connect_type = Column(String(10), nullable=False, default="auto", server_default="auto")   # auto|service|sid|dsn
    db_dsn = Column(String(2000), nullable=True)                                                   # connect string / descriptor / TNS alias
    db_auth_mode = Column(String(10), nullable=False, default="default", server_default="default")  # default|sysdba|sysoper|sysasm
    db_client_mode = Column(String(10), nullable=False, default="auto", server_default="auto")     # auto|thin|thick
    db_protocol = Column(String(5), nullable=False, default="tcp", server_default="tcp")           # tcp|tcps
    db_ssl_dn_match = Column(Boolean, nullable=False, default=True, server_default="true")
    db_wallet_location = Column(String(255), nullable=True)
    db_connect_timeout = Column(Integer, nullable=False, default=10, server_default="10")
    db_username = Column(String(100), nullable=False)
    db_password_encrypted = Column(Text, nullable=False)  # Fernet encrypted
    is_active = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        {"sqlite_autoincrement": True},
    )


class PasswordHistory(Base):
    """Last-N password hashes per user, so a forced password change can't
    just be toggled back and forth between two passwords."""
    __tablename__ = "password_history"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    """Structured, queryable record of security/operational events, backing
    the Logs tab. Non-admins may only ever query their own user_id AND a
    fixed allow-list of event types (enforced server-side in main.py)."""
    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    username = Column(String(50), nullable=True)
    event_type = Column(String(50), nullable=False, index=True)
    severity = Column(String(20), default="info")
    detail = Column(Text, nullable=True)
    ip_address = Column(String(45), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)


class AppConfig(Base):
    """DB-backed runtime config (Redis URL, Kafka bootstrap, captcha keys,
    etc.), editable from Configuration -> System Configuration (admin
    only). NOT used for DATABASE_URL/ENCRYPTION_KEY (true bootstrap
    secrets) or the per-user Oracle DB config (its own table above)."""
    __tablename__ = "app_config"

    key = Column(String(100), primary_key=True)
    value = Column(Text, nullable=True)
    is_secret = Column(Boolean, default=False, nullable=False)
    description = Column(String(255), nullable=True)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now(), server_default=func.now())
    updated_by = Column(String(50), nullable=True)

class SessionMetadata(Base):
    """Active session tracking (lightweight)"""
    __tablename__ = "session_metadata"
    
    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String(100), unique=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    hub_name = Column(String(100), nullable=False)
    status = Column(String(20), default="active")  # connecting, active, ended
    created_at = Column(DateTime(timezone=True), server_default=func.now())

class SessionArchive(Base):
    """Archived session data (full statistics)"""
    __tablename__ = "session_archive"
    
    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(String(100), unique=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    hub_name = Column(String(100), nullable=False)
    start_counter = Column(BigInteger)
    final_counter = Column(BigInteger)
    sent = Column(Integer, default=0)
    accepted = Column(Integer, default=0)
    rejected = Column(Integer, default=0)
    executed = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True))
    ended_at = Column(DateTime(timezone=True))
    end_reason = Column(String(50))  # user_action, hub_down, timeout, error