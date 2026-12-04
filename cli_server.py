"""CLI: `hermes batch-server` — start the MCP tool server."""

from __future__ import annotations


def add_parser(subparsers):
    p = subparsers.add_parser(
        "batch-server",
        help="Start the MCP tool server for Anthropic Batch API callbacks",
    )
    p.add_argument("--host", default="127.0.0.1", help="Bind address (default 127.0.0.1)")
    p.add_argument("--port", type=int, default=8417, help="Port (default 8417)")
    return p


def run(args):
    from .server import run_server
    run_server(host=args.host, port=args.port)
