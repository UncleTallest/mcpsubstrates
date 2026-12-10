"""Serve the existing Iris Google OAuth router without starting MCP tool discovery."""
from fastapi import FastAPI

from app.google_oauth import router

app = FastAPI()
app.include_router(router)
