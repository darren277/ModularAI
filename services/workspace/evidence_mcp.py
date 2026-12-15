"""Read-only MCP server, scoped by its parent process to one workspace."""
import os
from uuid import UUID

import psycopg
from mcp.server.fastmcp import FastMCP

server = FastMCP("Workspace evidence")
workspace = os.environ["EVIDENCE_WORKSPACE"]


def query(sql, key):
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        db.read_only = True
        return [r[0] for r in db.execute(sql, (workspace, key))]


@server.tool()
def discover_sources(effect: str) -> dict:
    """List lookup metadata without disclosing the answer."""
    return {"offers": query("""SELECT offer-'calibration' FROM evidence_sources
                              WHERE workspace_id=%s AND offer->>'effect'=%s ORDER BY id""", effect)}


@server.tool()
def lookup_calibration(source_id: UUID) -> dict:
    """Return one registered calibration or an explicit miss."""
    rows = query("SELECT offer->'calibration' FROM evidence_sources WHERE workspace_id=%s AND id=%s",
                 source_id)
    if not rows:
        raise ValueError("Unknown offer")
    return {"calibration": rows[0]}


if __name__ == "__main__":
    server.run(transport="stdio")
