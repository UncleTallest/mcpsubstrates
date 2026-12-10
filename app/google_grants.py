"""Keep Google account scope metadata with the refresh token verified for that account."""

import hashlib
import secrets
import time
from datetime import datetime

from sqlalchemy import delete, func
from sqlalchemy.orm import Session

from .database import GoogleAccountGrant, GoogleFeatureConsent, MCPServer, UserServerToken, decrypt_token, encrypt_token


def find_google_token(db: Session, user_id: int, email: str) -> UserServerToken | None:
    return (
        db.query(UserServerToken)
        .join(MCPServer, UserServerToken.server_id == MCPServer.id)
        .filter(
            MCPServer.name == "iris",
            UserServerToken.user_id == user_id,
            UserServerToken.env_key == "GOOGLE_REFRESH_TOKEN",
            func.lower(UserServerToken.account_label) == email.casefold(),
        )
        .populate_existing()
        .one_or_none()
    )


def _fingerprint(token: UserServerToken) -> str:
    return hashlib.sha256(token.env_value.encode()).hexdigest()


def verified_scopes(db: Session, token: UserServerToken | None) -> frozenset[str]:
    if token is None:
        return frozenset()
    grant = db.get(GoogleAccountGrant, token.id)
    if grant is None or grant.token_fingerprint != _fingerprint(token):
        return frozenset()
    return frozenset(grant.scopes.split())


def refresh_token_value(token: UserServerToken) -> str:
    return decrypt_token(token.env_value)


def save_verified_grant(db: Session, user_id: int, email: str, existing: UserServerToken | None,
                        expected_token: str | None, refresh_token: str | None,
                        scopes: frozenset[str]) -> None:
    if existing is None:
        server = db.query(MCPServer).filter_by(name="iris", token_policy="user_provided").one()
        assert refresh_token
        existing = UserServerToken(
            user_id=user_id, server_id=server.id, env_key="GOOGLE_REFRESH_TOKEN",
            account_label=email, env_value=encrypt_token(refresh_token),
        )
        db.add(existing)
    else:
        # Serialize against any reconnect or disconnect that happened during consent.
        values = {"env_value": encrypt_token(refresh_token)} if refresh_token else {"env_value": UserServerToken.env_value}
        changed = db.query(UserServerToken).filter_by(id=existing.id, env_value=expected_token).update(
            values, synchronize_session=False,
        )
        if changed != 1:
            raise ValueError("Google account changed during consent")
        db.refresh(existing)
    db.flush()
    db.merge(GoogleAccountGrant(
        token_id=existing.id, token_fingerprint=_fingerprint(existing),
        scopes=" ".join(sorted(scopes)), verified_at=datetime.utcnow(),
    ))
    db.commit()


FEATURE_STATE_PREFIX = "iris2-"


def store_feature_state(db: Session, user_id: int, feature: str, account: str) -> str:
    now = int(time.time())
    db.execute(delete(GoogleFeatureConsent).where(GoogleFeatureConsent.expires_at <= now))
    state = FEATURE_STATE_PREFIX + secrets.token_urlsafe(32)
    db.add(GoogleFeatureConsent(
        state_digest=hashlib.sha256(state.encode()).hexdigest(), user_id=user_id,
        feature=feature, account=account, expires_at=now + 600,
    ))
    db.commit()
    return state


def consume_feature_state(db: Session, state: str) -> dict | None:
    row = db.execute(
        delete(GoogleFeatureConsent)
        .where(GoogleFeatureConsent.state_digest == hashlib.sha256(state.encode()).hexdigest())
        .returning(GoogleFeatureConsent.user_id, GoogleFeatureConsent.feature,
                   GoogleFeatureConsent.account, GoogleFeatureConsent.expires_at)
    ).mappings().one_or_none()
    db.commit()
    if row is None or row["expires_at"] <= int(time.time()):
        return None
    return dict(row)
