"""Builds the MCP server with its tool groups, instructions and prompts."""
from mcp.server.mcpserver import MCPServer

from .. import __version__
from .control import Control
from .instructions import register_prompts, server_instructions
from .policy import PolicyStore
from .runtime import ToolKit
from .tools import register_all


def build_server(policy: PolicyStore, control: Control) -> tuple[MCPServer, ToolKit]:
    server = MCPServer(
        name="proxima-agent",
        title="Proxima Agent",
        description="Lets an AI app work on this computer: files, code, terminal, browser, desktop apps and more.",
        instructions=server_instructions(),
        website_url="https://www.proximamcp.in",
        version=__version__,
        log_level="WARNING",
    )
    kit = ToolKit(server, policy, control)
    register_all(kit)
    register_prompts(server)
    return server, kit
