"""hermes-batch-mcp: Anthropic Batch API + MCP callback plugin for Hermes."""

import logging

logger = logging.getLogger(__name__)


def register(ctx):
    """Register the batch and batch-server CLI commands."""
    from . import cli_batch, cli_server

    ctx.register_cli_command(
        "batch",
        cli_batch.add_parser,
        cli_batch.run,
        help="Submit a prompt via Anthropic Batch API (50%% off, MCP tools)",
    )
    ctx.register_cli_command(
        "batch-server",
        cli_server.add_parser,
        cli_server.run,
        help="Start the MCP tool server for batch callbacks",
    )
