"""hermes-batch-mcp: Anthropic Batch API + MCP callback plugin for Hermes."""

from __future__ import annotations

from .cli_batch import setup_batch_cli, handle_batch_cli
from .cli_server import setup_server_cli, handle_server_cli


def register(ctx) -> None:
    """Plugin entry point, called by the Hermes plugin loader."""
    ctx.register_cli_command(
        name="batch",
        help="Submit a prompt via Anthropic Batch API (half price, MCP tools)",
        description="Submit a single prompt through Anthropic's Message Batches API "
                    "at half price, with server-side MCP connector for tool use.",
        setup_fn=setup_batch_cli,
        handler_fn=handle_batch_cli,
    )
    ctx.register_cli_command(
        name="batch-server",
        help="Start the MCP tool server for batch callbacks",
        description="Start a Streamable HTTP MCP server exposing terminal, file, and "
                    "search tools. Anthropic's Batch API calls back to this server.",
        setup_fn=setup_server_cli,
        handler_fn=handle_server_cli,
    )


__all__ = ["register"]
