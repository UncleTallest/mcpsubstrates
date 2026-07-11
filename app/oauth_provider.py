"""
MCP-spec OAuth 2.1 Authorization Server Provider

Implements OAuthAuthorizationServerProvider from the mcp SDK, backed by SQLite.
Supports:
  - Dynamic client registration (RFC 7591)
  - Authorization code grant with PKCE (RFC 7636)
  - Token refresh
  - Token revocation

For MVP: auto-approves all authorization requests (no consent screen).
Users are created on first auth if they don't exist.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from datetime import datetime, timedelta

from pydantic import AnyUrl
from sqlalchemy.orm import Session

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    OAuthAuthorizationServerProvider,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from .database import (
    SessionLocal,
    User,
    OAuthClient,
    OAuthAuthCode,
    OAuthAccessToken,
    OAuthRefreshToken,
)

logger = logging.getLogger(__name__)

# Token lifetimes
ACCESS_TOKEN_TTL = 86400  # 24 hours
REFRESH_TOKEN_TTL = 86400 * 30  # 30 days
AUTH_CODE_TTL = 300  # 5 minutes


class MCPSubstratesOAuthProvider:
    """
    OAuth provider for MCPSubstrates.

    Implements the OAuthAuthorizationServerProvider protocol.
    Auto-approves authorization (no consent screen for MVP).
    """

    def _db(self) -> Session:
        return SessionLocal()

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        db = self._db()
        try:
            row = db.query(OAuthClient).filter(OAuthClient.client_id == client_id).first()
            if not row:
                return None
            metadata = json.loads(row.metadata_json)
            return OAuthClientInformationFull(
                client_id=row.client_id,
                client_secret=row.client_secret,
                client_id_issued_at=row.client_id_issued_at,
                client_secret_expires_at=row.client_secret_expires_at,
                **metadata,
            )
        finally:
            db.close()

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        db = self._db()
        try:
            # Check for existing
            existing = db.query(OAuthClient).filter(
                OAuthClient.client_id == client_info.client_id
            ).first()
            if existing:
                raise RegistrationError(
                    error="invalid_client_metadata",
                    error_description="Client already registered",
                )

            # Extract metadata (everything except the top-level client fields)
            metadata = client_info.model_dump(
                exclude={"client_id", "client_secret", "client_id_issued_at", "client_secret_expires_at"},
                exclude_none=True,
                mode="json",
            )

            row = OAuthClient(
                client_id=client_info.client_id,
                client_secret=client_info.client_secret,
                client_id_issued_at=client_info.client_id_issued_at,
                client_secret_expires_at=client_info.client_secret_expires_at,
                metadata_json=json.dumps(metadata, default=str),
            )
            db.add(row)
            db.commit()
            logger.info(f"Registered OAuth client: {client_info.client_id}")
        finally:
            db.close()

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        """
        Auto-approve and redirect back with an auth code.

        MVP: no consent screen. Creates a demo user if needed.
        """
        db = self._db()
        try:
            # Get or create user (MVP: single auto-approved user)
            user = db.query(User).filter(User.email == "demo@mcpsubstrates.com").first()
            if not user:
                user = User(email="demo@mcpsubstrates.com")
                db.add(user)
                db.commit()
                db.refresh(user)

            # Generate auth code
            code = secrets.token_urlsafe(32)
            expires = datetime.utcnow() + timedelta(seconds=AUTH_CODE_TTL)

            auth_code = OAuthAuthCode(
                code=code,
                client_id=client.client_id,
                user_id=user.id,
                redirect_uri=str(params.redirect_uri),
                redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
                code_challenge=params.code_challenge,
                scopes=" ".join(params.scopes) if params.scopes else "",
                resource=params.resource,
                expires_at=expires,
            )
            db.add(auth_code)
            db.commit()

            logger.info(f"Auth code issued for client {client.client_id}")

            # Build redirect URL with code
            redirect_url = construct_redirect_uri(
                str(params.redirect_uri),
                code=code,
                state=params.state,
            )
            return redirect_url
        finally:
            db.close()

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        db = self._db()
        try:
            row = db.query(OAuthAuthCode).filter(
                OAuthAuthCode.code == authorization_code,
                OAuthAuthCode.client_id == client.client_id,
            ).first()
            if not row:
                return None
            if row.expires_at < datetime.utcnow():
                # Expired — clean up
                db.delete(row)
                db.commit()
                return None

            return AuthorizationCode(
                code=row.code,
                scopes=row.scopes.split() if row.scopes else [],
                expires_at=row.expires_at.timestamp(),
                client_id=row.client_id,
                code_challenge=row.code_challenge,
                redirect_uri=AnyUrl(row.redirect_uri),
                redirect_uri_provided_explicitly=row.redirect_uri_provided_explicitly,
                resource=row.resource,
                subject=str(row.user_id) if row.user_id else None,
            )
        finally:
            db.close()

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        db = self._db()
        try:
            # Delete the used auth code
            db.query(OAuthAuthCode).filter(
                OAuthAuthCode.code == authorization_code.code
            ).delete()

            now = int(time.time())

            # Create access token
            access_token_str = secrets.token_urlsafe(32)
            access_row = OAuthAccessToken(
                token=access_token_str,
                client_id=client.client_id,
                user_id=int(authorization_code.subject) if authorization_code.subject else None,
                scopes=" ".join(authorization_code.scopes),
                resource=authorization_code.resource,
                expires_at=now + ACCESS_TOKEN_TTL,
            )
            db.add(access_row)

            # Create refresh token
            refresh_token_str = secrets.token_urlsafe(32)
            refresh_row = OAuthRefreshToken(
                token=refresh_token_str,
                client_id=client.client_id,
                user_id=int(authorization_code.subject) if authorization_code.subject else None,
                scopes=" ".join(authorization_code.scopes),
                expires_at=now + REFRESH_TOKEN_TTL,
            )
            db.add(refresh_row)
            db.commit()

            logger.info(f"Tokens issued for client {client.client_id}")

            return OAuthToken(
                access_token=access_token_str,
                token_type="Bearer",
                expires_in=ACCESS_TOKEN_TTL,
                refresh_token=refresh_token_str,
                scope=" ".join(authorization_code.scopes) if authorization_code.scopes else None,
            )
        finally:
            db.close()

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        db = self._db()
        try:
            row = db.query(OAuthRefreshToken).filter(
                OAuthRefreshToken.token == refresh_token,
                OAuthRefreshToken.client_id == client.client_id,
            ).first()
            if not row:
                return None
            if row.expires_at and row.expires_at < int(time.time()):
                db.delete(row)
                db.commit()
                return None

            return RefreshToken(
                token=row.token,
                client_id=row.client_id,
                scopes=row.scopes.split() if row.scopes else [],
                expires_at=row.expires_at,
                subject=str(row.user_id) if row.user_id else None,
            )
        finally:
            db.close()

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        db = self._db()
        try:
            # Rotate: delete old refresh token
            db.query(OAuthRefreshToken).filter(
                OAuthRefreshToken.token == refresh_token.token
            ).delete()

            # Also delete old access tokens for this client+user
            if refresh_token.subject:
                db.query(OAuthAccessToken).filter(
                    OAuthAccessToken.client_id == client.client_id,
                    OAuthAccessToken.user_id == int(refresh_token.subject),
                ).delete()

            now = int(time.time())
            use_scopes = scopes if scopes else refresh_token.scopes

            # New access token
            access_token_str = secrets.token_urlsafe(32)
            access_row = OAuthAccessToken(
                token=access_token_str,
                client_id=client.client_id,
                user_id=int(refresh_token.subject) if refresh_token.subject else None,
                scopes=" ".join(use_scopes),
                expires_at=now + ACCESS_TOKEN_TTL,
            )
            db.add(access_row)

            # New refresh token
            new_refresh_str = secrets.token_urlsafe(32)
            refresh_row = OAuthRefreshToken(
                token=new_refresh_str,
                client_id=client.client_id,
                user_id=int(refresh_token.subject) if refresh_token.subject else None,
                scopes=" ".join(use_scopes),
                expires_at=now + REFRESH_TOKEN_TTL,
            )
            db.add(refresh_row)
            db.commit()

            return OAuthToken(
                access_token=access_token_str,
                token_type="Bearer",
                expires_in=ACCESS_TOKEN_TTL,
                refresh_token=new_refresh_str,
                scope=" ".join(use_scopes) if use_scopes else None,
            )
        finally:
            db.close()

    async def load_access_token(self, token: str) -> AccessToken | None:
        db = self._db()
        try:
            row = db.query(OAuthAccessToken).filter(
                OAuthAccessToken.token == token
            ).first()
            if not row:
                return None
            if row.expires_at and row.expires_at < int(time.time()):
                db.delete(row)
                db.commit()
                return None

            return AccessToken(
                token=row.token,
                client_id=row.client_id,
                scopes=row.scopes.split() if row.scopes else [],
                expires_at=row.expires_at,
                resource=row.resource,
                subject=str(row.user_id) if row.user_id else None,
            )
        finally:
            db.close()

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        db = self._db()
        try:
            if isinstance(token, AccessToken):
                db.query(OAuthAccessToken).filter(
                    OAuthAccessToken.token == token.token
                ).delete()
                # Also revoke refresh tokens for same client+user
                if token.subject:
                    db.query(OAuthRefreshToken).filter(
                        OAuthRefreshToken.client_id == token.client_id,
                        OAuthRefreshToken.user_id == int(token.subject),
                    ).delete()
            else:
                db.query(OAuthRefreshToken).filter(
                    OAuthRefreshToken.token == token.token
                ).delete()
                # Also revoke access tokens
                if token.subject:
                    db.query(OAuthAccessToken).filter(
                        OAuthAccessToken.client_id == token.client_id,
                        OAuthAccessToken.user_id == int(token.subject),
                    ).delete()
            db.commit()
            logger.info(f"Revoked token for client {token.client_id}")
        finally:
            db.close()
