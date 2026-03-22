"""
MCPSubstrates Main Application

FastAPI app with SSE endpoint for MCP proxy
"""

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import os
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Create FastAPI app
app = FastAPI(
    title="MCPSubstrates",
    description="MCP servers across substrates",
    version="0.1.0",
)

# CORS middleware
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "https://claude.ai").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
async def root():
    """Root endpoint - platform info"""
    return {
        "platform": "MCPSubstrates",
        "version": "0.1.0",
        "tagline": "MCP servers across substrates",
        "status": "operational",
    }


@app.get("/health")
async def health_check():
    """Health check endpoint for monitoring"""
    return {"status": "healthy"}


@app.post("/sse")
async def mcp_sse_endpoint(request: Request):
    """
    SSE endpoint for MCP protocol
    
    This is where Claude (and other MCP clients) connect
    """
    # TODO: Implement OAuth token validation
    # TODO: Implement MCP JSON-RPC handling
    # TODO: Implement server routing based on tool names
    
    logger.info("SSE endpoint called")
    
    # For now, return a basic JSON response
    # Will be replaced with actual SSE streaming
    return JSONResponse({
        "status": "mcp_endpoint",
        "message": "MCP SSE endpoint - implementation in progress"
    })


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
