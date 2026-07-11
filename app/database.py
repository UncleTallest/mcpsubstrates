"""
Database models and connection management

Models:
  User            — authenticated user
  MCPServer       — registered backend server (synced from servers.json)
  UserServer      — per-user server enablement (many-to-many)
  UserServerToken — per-user API tokens for user_provided servers
  OAuthToken      — OAuth access tokens
"""

from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, ForeignKey, Text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship
from datetime import datetime
import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///mcpsubstrates.db")

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


class User(Base):
    """User model"""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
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
    """Per-user API tokens for user_provided servers"""
    __tablename__ = "user_server_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    server_id = Column(Integer, ForeignKey("mcp_servers.id"), nullable=False)
    # env var name (e.g. "GITHUB_TOKEN")
    env_key = Column(String, nullable=False)
    # encrypted or plain token value (encrypt in a future pass)
    env_value = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    user = relationship("User", back_populates="server_tokens")
    server = relationship("MCPServer", back_populates="user_tokens")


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


def init_db():
    """Initialize database - create all tables"""
    Base.metadata.create_all(bind=engine)


def get_db():
    """Get database session"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
