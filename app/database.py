"""
Database models and connection management

Models:
  User            — authenticated user
  MCPServer       — registered backend server (synced from servers.json)
  UserServer      — per-user server enablement (many-to-many)
  UserServerToken — per-user API tokens for user_provided servers
  OAuthToken      — OAuth access tokens
"""

from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, ForeignKey, Text, UniqueConstraint
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship
from datetime import datetime
import base64
import hashlib
import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///mcpsubstrates.db")


# ---------------------------------------------------------------------------
# Token encryption helpers (Fernet symmetric encryption)
# ---------------------------------------------------------------------------
# Key derivation: PBKDF2-HMAC-SHA256 over SECRET_KEY with a fixed
# application-domain salt. The salt is NOT secret — it just ensures the
# derived key is domain-separated from any other use of SECRET_KEY.
# Using PBKDF2 (even at low iterations) is better practice than raw SHA-256
# for key derivation; the iteration count can be raised without changing
# existing encrypted values because the key is re-derived fresh on each call.
#
# Alternatively, set TOKEN_ENCRYPTION_KEY in .env to a separate 32-byte
# hex secret (openssl rand -hex 32) for stronger key separation.
# If TOKEN_ENCRYPTION_KEY is set it takes priority over SECRET_KEY derivation.
_FERNET_SALT = b"mcpsubstrates-token-encryption-v1"
_FERNET_ITERATIONS = 100_000


def _get_fernet():
    """Return a Fernet instance keyed off TOKEN_ENCRYPTION_KEY or SECRET_KEY."""
    from cryptography.fernet import Fernet

    raw = os.getenv("TOKEN_ENCRYPTION_KEY") or os.getenv("SECRET_KEY", "")
    if not raw:
        raise RuntimeError(
            "Neither TOKEN_ENCRYPTION_KEY nor SECRET_KEY is set. "
            "Cannot encrypt/decrypt server tokens."
        )
    # Derive a 32-byte key via PBKDF2-HMAC-SHA256
    key_bytes = hashlib.pbkdf2_hmac(
        "sha256",
        raw.encode(),
        _FERNET_SALT,
        _FERNET_ITERATIONS,
        dklen=32,
    )
    fernet_key = base64.urlsafe_b64encode(key_bytes)
    return Fernet(fernet_key)


def encrypt_token(value: str) -> str:
    """Encrypt a plaintext token value. Returns Fernet ciphertext string."""
    return _get_fernet().encrypt(value.encode()).decode()


def decrypt_token(value: str) -> str:
    """Decrypt a Fernet ciphertext token value. Returns plaintext string.

    Raises cryptography.fernet.InvalidToken if the value is not valid
    Fernet ciphertext (e.g. a legacy plaintext row before migration).
    """
    return _get_fernet().decrypt(value.encode()).decode()

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class User(Base):
    """User model"""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    # bcrypt hash via passlib. Nullable so the migration is non-destructive.
    password_hash = Column(String, nullable=True)
    # First registered user becomes admin (no separate config needed).
    is_admin = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    tokens = relationship("OAuthToken", back_populates="user")
    enabled_servers = relationship("UserServer", back_populates="user")
    server_tokens = relationship("UserServerToken", back_populates="user")


class MCPServer(Base):
    """MCP Server registry"""
    __tablename__ = "mcp_servers"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False)  # e.g. "forgejo"
    display_name = Column(String, nullable=False)  # e.g. "Forgejo"
    description = Column(String)
    endpoint = Column(String, nullable=False)  # script path or URL
    tools_prefix = Column(String, nullable=False)  # e.g. "forgejo_"
    enabled = Column(Boolean, default=True)
    # "shared" = operator's .env token, "user_provided" = each user supplies their own
    token_policy = Column(String, default="shared")
    # Comma-separated list of env var names this server needs (e.g. "GITHUB_TOKEN")
    token_env_keys = Column(String, default="")
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    user_servers = relationship("UserServer", back_populates="server")
    user_tokens = relationship("UserServerToken", back_populates="server")


class UserServer(Base):
    """User-Server enablement (many-to-many)"""
    __tablename__ = "user_servers"

    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    server_id = Column(Integer, ForeignKey("mcp_servers.id"), primary_key=True)
    enabled = Column(Boolean, default=True)

    # Relationships
    user = relationship("User", back_populates="enabled_servers")
    server = relationship("MCPServer", back_populates="user_servers")


class UserServerToken(Base):
    """Per-user API tokens for user_provided servers.

    For multi-account servers (e.g. iris with multiple Google accounts),
    account_label distinguishes tokens: one row per (user, server, env_key, account).
    account_label is the Google email for iris, None for single-account servers.
    """
    __tablename__ = "user_server_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    server_id = Column(Integer, ForeignKey("mcp_servers.id"), nullable=False)
    # env var name (e.g. "GITHUB_TOKEN")
    env_key = Column(String, nullable=False)
    # encrypted or plain token value (encrypt in a future pass)
    env_value = Column(Text, nullable=False)
    # For multi-account: identifies which external account this token belongs to
    # e.g. "jerry@gmail.com" for iris Google Drive. None for single-account servers.
    account_label = Column(String, nullable=True, default=None)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "server_id", "env_key", "account_label",
                         name="uq_user_server_env_account"),
    )

    # Relationships
    user = relationship("User", back_populates="server_tokens")
    server = relationship("MCPServer", back_populates="user_tokens")



class GoogleFeatureConsent(Base):
    """Short-lived one-use OAuth state for account-specific feature consent."""
    __tablename__ = "google_feature_consents"

    state_digest = Column(String(64), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    feature = Column(String, nullable=False)
    account = Column(String, nullable=False)
    expires_at = Column(Integer, nullable=False, index=True)


class GoogleAccountGrant(Base):
    """Verified offline scopes for the exact encrypted version of an Iris token."""
    __tablename__ = "google_account_grants"

    token_id = Column(Integer, ForeignKey("user_server_tokens.id", ondelete="CASCADE"), primary_key=True)
    token_fingerprint = Column(String(64), nullable=False)
    scopes = Column(Text, nullable=False)
    verified_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class PreparedDriveSet(Base):
    """Drive items one Iris account should grant through the Picker after moving to limited Drive access.

    Built by walking chosen folders with a full-access account of the same hub user. `pending_ids` is what the
    limited account still cannot open (None until checked). Lists are JSON arrays of Drive IDs.
    """
    __tablename__ = "prepared_drive_sets"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    account = Column(String, nullable=False)          # casefolded Google account email
    source_account = Column(String, nullable=False)   # account whose full access walked the folders
    roots = Column(Text, nullable=False)              # JSON: folder IDs as chosen
    item_ids = Column(Text, nullable=False)           # JSON: every ID found (roots included)
    pending_ids = Column(Text, nullable=True)         # JSON: IDs the limited account cannot open yet
    built_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    checked_at = Column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("user_id", "account", name="uq_prepared_set_user_account"),)


class OAuthToken(Base):
    """OAuth access/refresh tokens (legacy — kept for dashboard compat)"""
    __tablename__ = "oauth_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    access_token = Column(String, unique=True, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    user = relationship("User", back_populates="tokens")


class AccessRequest(Base):
    """User access requests — submitted from the register form when email is not on the allowlist.

    Approved rows are treated as equivalent to ALLOWED_EMAILS, so adding a new user
    is just an admin approve click with no env var editing.
    """
    __tablename__ = "access_requests"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    message = Column(Text, nullable=True)
    # pending | approved | rejected
    status = Column(String, default="pending", nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    reviewed_at = Column(DateTime, nullable=True)
    reviewed_by = Column(String, nullable=True)  # admin email


class OAuthClient(Base):
    """Dynamically registered OAuth clients (RFC 7591)"""
    __tablename__ = "oauth_clients"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(String, unique=True, nullable=False, index=True)
    client_secret = Column(String, nullable=True)
    client_id_issued_at = Column(Integer, nullable=True)
    client_secret_expires_at = Column(Integer, nullable=True)
    # Store full client metadata as JSON
    metadata_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=datetime.utcnow)


class OAuthAuthCode(Base):
    """OAuth authorization codes (short-lived, exchanged for tokens)"""
    __tablename__ = "oauth_auth_codes"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String, unique=True, nullable=False, index=True)
    client_id = Column(String, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    redirect_uri = Column(String, nullable=False)
    redirect_uri_provided_explicitly = Column(Boolean, default=True)
    code_challenge = Column(String, nullable=False)
    scopes = Column(String, default="")  # space-separated
    resource = Column(String, nullable=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class OAuthAccessToken(Base):
    """MCP-spec OAuth access tokens"""
    __tablename__ = "oauth_access_tokens"

    id = Column(Integer, primary_key=True, index=True)
    token = Column(String, unique=True, nullable=False, index=True)
    client_id = Column(String, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    scopes = Column(String, default="")  # space-separated
    resource = Column(String, nullable=True)
    expires_at = Column(Integer, nullable=True)  # unix timestamp
    created_at = Column(DateTime, default=datetime.utcnow)


class OAuthRefreshToken(Base):
    """MCP-spec OAuth refresh tokens"""
    __tablename__ = "oauth_refresh_tokens"

    id = Column(Integer, primary_key=True, index=True)
    token = Column(String, unique=True, nullable=False, index=True)
    client_id = Column(String, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    scopes = Column(String, default="")  # space-separated
    expires_at = Column(Integer, nullable=True)  # unix timestamp
    created_at = Column(DateTime, default=datetime.utcnow)


def _migrate_db():
    """Run lightweight schema migrations for existing tables.

    create_all() only creates new tables — it won't ALTER existing ones.
    This handles column additions for deployed databases.
    """
    import sqlite3
    if "sqlite" not in DATABASE_URL:
        return  # Only needed for SQLite; Postgres would use Alembic

    db_path = DATABASE_URL.replace("sqlite:///", "")
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Check if account_label column exists on user_server_tokens
        cursor.execute("PRAGMA table_info(user_server_tokens)")
        columns = [row[1] for row in cursor.fetchall()]
        if "account_label" not in columns:
            cursor.execute("ALTER TABLE user_server_tokens ADD COLUMN account_label TEXT DEFAULT NULL")
            conn.commit()
            import logging
            logging.getLogger(__name__).info("Migration: added account_label column to user_server_tokens")

        # Add password_hash + is_admin to users (real user auth)
        cursor.execute("PRAGMA table_info(users)")
        user_cols = [row[1] for row in cursor.fetchall()]
        if "password_hash" not in user_cols:
            cursor.execute("ALTER TABLE users ADD COLUMN password_hash TEXT DEFAULT NULL")
            conn.commit()
            import logging
            logging.getLogger(__name__).info("Migration: added password_hash column to users")
        if "is_admin" not in user_cols:
            cursor.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
            conn.commit()
            import logging
            logging.getLogger(__name__).info("Migration: added is_admin column to users")

        # Encrypt any existing plaintext rows in user_server_tokens.
        # Detection: try to Fernet-decrypt each env_value; if InvalidToken,
        # it's plaintext and needs encrypting. This is idempotent.
        try:
            from cryptography.fernet import InvalidToken as _InvalidToken
            fernet = _get_fernet()
            cursor.execute("SELECT id, env_value FROM user_server_tokens")
            rows = cursor.fetchall()
            encrypted_count = 0
            for row_id, env_value in rows:
                if not env_value:
                    continue
                try:
                    fernet.decrypt(env_value.encode())
                    # Already encrypted — skip
                except (_InvalidToken, Exception):
                    # Plaintext — encrypt it
                    new_val = fernet.encrypt(env_value.encode()).decode()
                    cursor.execute(
                        "UPDATE user_server_tokens SET env_value = ? WHERE id = ?",
                        (new_val, row_id),
                    )
                    encrypted_count += 1
            if encrypted_count:
                conn.commit()
                import logging
                logging.getLogger(__name__).info(
                    f"Migration: encrypted {encrypted_count} plaintext token row(s)"
                )
        except Exception as enc_err:
            import logging
            logging.getLogger(__name__).warning(
                f"Token encryption migration failed (non-fatal): {enc_err}"
            )

        conn.close()
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"Migration check failed (non-fatal): {e}")


def init_db():
    """Initialize database - create all tables"""
    Base.metadata.create_all(bind=engine)
    _migrate_db()


def get_db():
    """Get database session"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
