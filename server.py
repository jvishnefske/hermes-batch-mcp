"""MCP tool server: Streamable HTTP endpoint for Anthropic's server-side MCP connector.

Exposes tools (shell, file read/write, search) that Claude can call during a
Batch API run.  Runs as a standalone HTTP server; expose it to Anthropic's
infrastructure through a tunnel (cloudflared, ngrok).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)


def _initial_cwd() -> str:
    """The user's home directory ($HOME, else the password database entry).

    Never a shared, world-writable directory such as /tmp: when no home can be
    found, the server's own working directory is used instead.
    """
    try:
        return str(Path.home())
    except RuntimeError:
        return os.getcwd()


class _TerminalSession:
    """The terminal tool's working directory, kept across calls.

    A call that names a ``workdir`` runs there, and once the command has run
    that directory becomes the default for later calls.
    """

    def __init__(self, cwd: str) -> None:
        self.cwd = cwd


_session = _TerminalSession(_initial_cwd())


# ---------------------------------------------------------------------------
# Tool handlers (blocking — run in an executor from the async server)
# ---------------------------------------------------------------------------


def _handle_terminal(
    command: str, timeout: int = 120, workdir: str | None = None
) -> str:
    wd = workdir or _session.cwd
    try:
        r = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=wd,
            check=False,
        )
        _session.cwd = wd
        output = r.stdout
        if r.stderr:
            output += f"\n[stderr]\n{r.stderr}"
        if len(output) > 50_000:
            output = output[:25_000] + "\n...[truncated]...\n" + output[-25_000:]
        return json.dumps({"output": output, "exit_code": r.returncode})
    except subprocess.TimeoutExpired:
        return json.dumps(
            {"output": f"Command timed out after {timeout}s", "exit_code": 124}
        )
    except (OSError, ValueError) as e:
        # OSError: missing/unreadable workdir or no shell; ValueError covers
        # undecodable output (UnicodeDecodeError) and invalid arguments.
        return json.dumps({"output": str(e), "exit_code": 1})


def _handle_read_file(path: str, offset: int = 1, limit: int = 500) -> str:
    path = os.path.expanduser(path)
    offset = max(1, offset)
    try:
        with open(path) as f:
            lines = f.readlines()
        total = len(lines)
        selected = lines[offset - 1 : offset - 1 + limit]
        numbered = "".join(f"{offset + i}|{line}" for i, line in enumerate(selected))
        return json.dumps({"content": numbered, "total_lines": total})
    except (OSError, UnicodeDecodeError) as e:
        return json.dumps({"error": str(e)})


def _handle_write_file(path: str, content: str) -> str:
    path = os.path.expanduser(path)
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            f.write(content)
        return json.dumps({"bytes_written": len(content.encode()), "path": path})
    except OSError as e:
        return json.dumps({"error": str(e)})


def _handle_search_files(
    pattern: str, path: str = ".", file_glob: str | None = None, limit: int = 50
) -> str:
    cmd = ["grep", "-rn", "-m", str(limit)]
    if file_glob:
        cmd += ["--include", file_glob]
    # -e and -- keep a pattern or path that starts with "-" from being read as
    # a grep option.
    cmd += ["-e", pattern, "--", path]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        return json.dumps({"matches": r.stdout[:50_000], "exit_code": r.returncode})
    except subprocess.TimeoutExpired:
        return json.dumps({"error": "search timed out after 30s"})
    except (OSError, ValueError) as e:
        return json.dumps({"error": str(e)})


# ---------------------------------------------------------------------------
# MCP server (mcp v2 — MCPServer + Streamable HTTP)
# ---------------------------------------------------------------------------


def create_mcp_server():
    """Create an MCPServer with the tool surface."""
    from mcp.server.mcpserver import MCPServer

    mcp = MCPServer("hermes-batch-mcp")

    @mcp.tool()
    async def terminal(
        command: str, timeout: int = 120, workdir: str | None = None
    ) -> str:
        """Run a shell command. The working directory persists across calls."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None, _handle_terminal, command, timeout, workdir
        )

    @mcp.tool()
    async def read_file(path: str, offset: int = 1, limit: int = 500) -> str:
        """Read a text file with line numbers."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _handle_read_file, path, offset, limit)

    @mcp.tool()
    async def write_file(path: str, content: str) -> str:
        """Write content to a file, creating parent directories."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _handle_write_file, path, content)

    @mcp.tool()
    async def search_files(
        pattern: str, path: str = ".", file_glob: str | None = None, limit: int = 50
    ) -> str:
        """Search file contents (grep) or find files by name."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None, _handle_search_files, pattern, path, file_glob, limit
        )

    return mcp


def run_server(host: str = "127.0.0.1", port: int = 8417):
    """Start the Streamable HTTP MCP server."""
    mcp = create_mcp_server()

    print(f"MCP tool server listening on http://{host}:{port}/mcp", flush=True)
    print(f"Expose with: cloudflared tunnel --url http://{host}:{port}", flush=True)
    print("Tools: terminal, read_file, write_file, search_files", flush=True)

    asyncio.run(mcp.run_streamable_http_async(host=host, port=port))
