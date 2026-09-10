"""
OAuth 2.0 Server Implementation
"""

from fastapi import APIRouter, Request, HTTPException, Depends
from fastapi.responses import RedirectResponse, JSONResponse
from sqlalchemy.orm import Session
from datetime import datetime, timedelta
import secrets
import os

from .database import get_db, User, OAuthToken

router = APIRouter(prefix="/oauth", tags=["oauth"])

# OAuth configuration
OAUTH_CLIENT_ID = os.getenv("OAUTH_CLIENT_ID", "mcpsubstrates_client")
OAUTH_CLIENT_SECRET = os.getenv("OAUTH_CLIENT_SECRET", "change_in_production")


@router.get("/authorize")
async def authorize(
    client_id: str,
    response_type: str,
    redirect_uri: str,
    state: str = None,
    db: Session = Depends(get_db)
):
    """
    OAuth authorization endpoint
    
    In production, this would show a consent screen.
    For MVP, auto-approve and redirect.
    """
    
    # Validate client_id
    if client_id != OAUTH_CLIENT_ID:
        raise HTTPException(status_code=400, detail="Invalid client_id")
    
    # Validate response_type
    if response_type != "code":
        raise HTTPException(status_code=400, detail="Unsupported response_type")
    
    # Generate authorization code
    auth_code = secrets.token_urlsafe(32)
    
    # TODO: Store auth_code temporarily with user association
    # For MVP, we'll skip the intermediate code step and go straight to token
    
    # Redirect back to client with code
    redirect_params = f"?code={auth_code}"
    if state:
        redirect_params += f"&state={state}"
    
    return RedirectResponse(url=f"{redirect_uri}{redirect_params}")


@router.post("/token")
async def token(
    request: Request,
    db: Session = Depends(get_db)
):
    """
    OAuth token endpoint
    
    Exchange authorization code for access token
    """
    
    # Parse form data
    form_data = await request.form()
    grant_type = form_data.get("grant_type")
    code = form_data.get("code")
    client_id = form_data.get("client_id")
    client_secret = form_data.get("client_secret")
    
    # Validate grant_type
    if grant_type != "authorization_code":
        raise HTTPException(status_code=400, detail="Unsupported grant_type")
    
    # Validate client credentials
    if client_id != OAUTH_CLIENT_ID or client_secret != OAUTH_CLIENT_SECRET:
        raise HTTPException(status_code=401, detail="Invalid client credentials")
    
    # Legacy endpoint — the primary auth flow now goes through /authorize (root)
    # and the login page. This path should no longer be reached in normal operation.
    # Reject rather than silently create a shared demo account.
    raise HTTPException(
        status_code=400,
        detail="This OAuth endpoint is deprecated. Please reconnect via the main connector flow.",
    )
    
    # Generate access token
    access_token = secrets.token_urlsafe(32)
    expires_at = datetime.utcnow() + timedelta(hours=24)
    
    # Store token
    token_obj = OAuthToken(
        user_id=user.id,
        access_token=access_token,
        expires_at=expires_at
    )
    db.add(token_obj)
    db.commit()
    
    # Return token response
    return JSONResponse({
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": 86400,  # 24 hours in seconds
    })


def validate_token(token: str, db: Session) -> User:
    """
    Validate OAuth token and return associated user
    
    Returns None if token is invalid or expired
    """
    if not token or not token.startswith("Bearer "):
        return None
    
    token_value = token.replace("Bearer ", "")
    
    # Query token
    token_obj = db.query(OAuthToken).filter(
        OAuthToken.access_token == token_value,
        OAuthToken.expires_at > datetime.utcnow()
    ).first()
    
    if not token_obj:
        return None
    
    return token_obj.user
