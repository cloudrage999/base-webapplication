# backend/models.py
from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey, Text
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
    correlation_id = Column(String(64), nullable=True)   # the request that caused it (request_context)
    category = Column(String(30), nullable=True)         # e.g. auth, admin, access, session, file
    target = Column(String(200), nullable=True)          # what it was about (a server, a user, a file)
    outcome = Column(String(20), nullable=True)          # success, denied, failed ...
    session_id = Column(String(64), nullable=True)       # a remote session or similar long-lived activity
    prev_hash = Column(String(64), nullable=True)        # hash chain (audit_log.row_hash): tamper evidence
    row_hash = Column(String(64), nullable=True)


class AppConfig(Base):
    """DB-backed runtime config (Redis URL, captcha keys, retention, backups ...), editable from Configuration -> System
    Configuration (admin only). NOT used for DATABASE_URL / ENCRYPTION_KEY (true bootstrap secrets)."""
    __tablename__ = "app_config"

    key = Column(String(100), primary_key=True)
    value = Column(Text, nullable=True)
    is_secret = Column(Boolean, default=False, nullable=False)
    description = Column(String(255), nullable=True)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now(), server_default=func.now())
    updated_by = Column(String(50), nullable=True)
