"""
Database models and connection management
"""

from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, ForeignKey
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


class MCPServer(Base):
    """MCP Server registry"""
    __tablename__ = "mcp_servers"
    
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False)  # "aperture"
    display_name = Column(String, nullable=False)  # "Aperture"
    description = Column(String)
    endpoint = Column(String, nullable=False)  # "http://localhost:8765"
    tools_prefix = Column(String, nullable=False)  # "aperture_"
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    user_servers = relationship("UserServer", back_populates="server")


class UserServer(Base):
    """User-Server enablement (many-to-many)"""
    __tablename__ = "user_servers"
    
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    server_id = Column(Integer, ForeignKey("mcp_servers.id"), primary_key=True)
    enabled = Column(Boolean, default=True)
    
    # Relationships
    user = relationship("User", back_populates="enabled_servers")
    server = relationship("MCPServer", back_populates="user_servers")


class OAuthToken(Base):
    """OAuth tokens"""
    __tablename__ = "oauth_tokens"
    
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    access_token = Column(String, unique=True, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    user = relationship("User", back_populates="tokens")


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
