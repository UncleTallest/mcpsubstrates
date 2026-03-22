"""
MCP Server Registry Management
"""

from sqlalchemy.orm import Session
from .database import MCPServer, UserServer, User


def register_server(
    db: Session,
    name: str,
    display_name: str,
    description: str,
    endpoint: str,
    tools_prefix: str
) -> MCPServer:
    """Register a new MCP server"""
    
    server = MCPServer(
        name=name,
        display_name=display_name,
        description=description,
        endpoint=endpoint,
        tools_prefix=tools_prefix,
        enabled=True
    )
    db.add(server)
    db.commit()
    db.refresh(server)
    return server


def get_server_by_tool(db: Session, tool_name: str) -> MCPServer:
    """
    Find MCP server by tool name
    
    Extracts prefix from tool name (e.g., "aperture_" from "aperture_list_files")
    and looks up the corresponding server
    """
    # Extract prefix (everything before first underscore + underscore)
    if "_" not in tool_name:
        return None
    
    prefix = tool_name.split("_")[0] + "_"
    
    # Query server by prefix
    server = db.query(MCPServer).filter(
        MCPServer.tools_prefix == prefix,
        MCPServer.enabled == True
    ).first()
    
    return server


def get_enabled_servers(db: Session, user: User) -> list[MCPServer]:
    """Get all enabled servers for a user"""
    
    # Query user-server relationships
    user_servers = db.query(UserServer).filter(
        UserServer.user_id == user.id,
        UserServer.enabled == True
    ).all()
    
    # Get server objects
    servers = [us.server for us in user_servers if us.server.enabled]
    
    return servers


def enable_server_for_user(db: Session, user: User, server: MCPServer):
    """Enable a server for a user"""
    
    # Check if relationship exists
    user_server = db.query(UserServer).filter(
        UserServer.user_id == user.id,
        UserServer.server_id == server.id
    ).first()
    
    if user_server:
        user_server.enabled = True
    else:
        user_server = UserServer(
            user_id=user.id,
            server_id=server.id,
            enabled=True
        )
        db.add(user_server)
    
    db.commit()


def init_default_servers(db: Session):
    """Initialize default MCP servers (Aperture, etc.)"""
    
    # Check if Aperture already exists
    aperture = db.query(MCPServer).filter(MCPServer.name == "aperture").first()
    
    if not aperture:
        aperture = register_server(
            db=db,
            name="aperture",
            display_name="Aperture",
            description="Secure filesystem access for Claude",
            endpoint="http://localhost:8765",  # Will be updated for production
            tools_prefix="aperture_"
        )
        print(f"Registered default server: {aperture.display_name}")
