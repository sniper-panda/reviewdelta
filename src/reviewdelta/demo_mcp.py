"""Local read-only demonstration server. Requires the optional mcp extra."""
from mcp.server.fastmcp import FastMCP

server = FastMCP('ReviewDelta example guidance')


@server.resource('reviewdelta://guidance')
def guidance() -> str:
    return 'Validate inputs. Preserve error handling. Avoid unintended behavior changes.'


if __name__ == '__main__':
    server.run(transport='stdio')
