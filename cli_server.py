"""CLI: `hermes batch-server` — start the MCP tool server."""

from __future__ import annotations


def setup_server_cli(parser) -> None:
    parser.add_argument(
        "--host", default="127.0.0.1", help="Bind address (default 127.0.0.1)"
    )
    parser.add_argument("--port", type=int, default=8417, help="Port (default 8417)")


def handle_server_cli(args) -> None:
    from .server import run_server

    run_server(host=args.host, port=args.port)
