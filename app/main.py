"""
MCPSubstrates Main Application

FastAPI app with SSE endpoint for MCP proxy
"""

from fastapi import FastAPI, Request, HTTPException, Depends, Header
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
import os
import logging
import httpx

from .database import get_db, init_db
from .oauth import router as oauth_router, validate_token
from .registry import get_server_by_tool, init_default_servers

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Create FastAPI app
app = FastAPI(
    title="MCPSubstrates",
    description="MCP servers across substrates",
    version="0.1.0",
)

# Include OAuth router
app.include_router(oauth_router)

# CORS middleware
ALLOWED_ORIGINS = os.getenv("ALLOWED_ORIGINS", "https://claude.ai").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def startup_event():
    """Initialize database and default servers on startup"""
    logger.info("Initializing database...")
    init_db()
    
    # Initialize default servers
    db = next(get_db())
    init_default_servers(db)
    db.close()
    logger.info("Database initialized")


@app.get("/")
async def root():
    """Root endpoint - platform info"""
    return {
        "platform": "MCPSubstrates",
        "version": "0.1.0",
        "tagline": "MCP servers across substrates",
        "status": "operational",
        "oauth": {
            "authorize": "/oauth/authorize",
            "token": "/oauth/token"
        },
        "mcp": {
            "endpoint": "/sse"
        }
    }


@app.get("/health")
async def health_check():
    """Health check endpoint for monitoring"""
    return {"status": "healthy"}


@app.post("/sse")
async def mcp_sse_endpoint(
    request: Request,
    authorization: str = Header(None),
    db: Session = Depends(get_db)
):
    """
    SSE endpoint for MCP protocol
    
    This is where Claude (and other MCP clients) connect
    Routes tool calls to appropriate MCP servers
    """
    
    # Validate OAuth token
    user = validate_token(authorization, db)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    
    logger.info(f"SSE request from user: {user.email}")
    
    # Parse incoming MCP request (JSON-RPC)
    try:
        body = await request.json()
    except Exception as e:
        logger.error(f"Failed to parse request body: {e}")
        raise HTTPException(status_code=400, detail="Invalid JSON")
    
    method = body.get("method")
    params = body.get("params", {})
    
    logger.info(f"MCP method: {method}, params: {params}")
    
    # Handle tools/list request (returns available tools)
    if method == "tools/list":
        # TODO: Aggregate tools from all enabled servers
        return JSONResponse({
            "jsonrpc": "2.0",
            "id": body.get("id"),
            "result": {
                "tools": []  # Will be populated from registered servers
            }
        })
    
    # Handle tools/call request (execute a tool)
    if method == "tools/call":
        tool_name = params.get("name")
        tool_arguments = params.get("arguments", {})
        
        # Find which server handles this tool
        server = get_server_by_tool(db, tool_name)
        
        if not server:
            logger.warning(f"No server found for tool: {tool_name}")
            raise HTTPException(status_code=404, detail=f"Unknown tool: {tool_name}")
        
        logger.info(f"Routing {tool_name} to server: {server.display_name} at {server.endpoint}")
        
        # Forward request to appropriate MCP server
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    server.endpoint,
                    json=body,
                    headers={"Authorization": authorization},
                    timeout=30.0
                )
                return JSONResponse(response.json())
        except Exception as e:
            logger.error(f"Failed to forward request to {server.name}: {e}")
            raise HTTPException(status_code=502, detail=f"Server {server.name} unavailable")
    
    # Unknown method
    return JSONResponse({
        "jsonrpc": "2.0",
        "id": body.get("id"),
        "error": {
            "code": -32601,
            "message": f"Method not found: {method}"
        }
    })


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
