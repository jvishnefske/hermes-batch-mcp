"""Plugin registration and the batch-server command."""

import argparse

import hermes_batch_mcp
from hermes_batch_mcp import cli_batch, cli_server


class RecordingContext:
    def __init__(self):
        self.commands = {}

    def register_cli_command(self, **command):
        self.commands[command["name"]] = command


def test_register_adds_both_commands():
    ctx = RecordingContext()
    hermes_batch_mcp.register(ctx)
    assert set(ctx.commands) == {"batch", "batch-server"}
    batch = ctx.commands["batch"]
    assert batch["setup_fn"] is cli_batch.setup_batch_cli
    assert batch["handler_fn"] is cli_batch.handle_batch_cli
    server = ctx.commands["batch-server"]
    assert server["setup_fn"] is cli_server.setup_server_cli
    assert server["handler_fn"] is cli_server.handle_server_cli
    assert "Message Batches API" in batch["description"]
    assert "MCP server" in server["description"]


def test_server_command_defaults_to_localhost_8417():
    parser = argparse.ArgumentParser()
    cli_server.setup_server_cli(parser)
    args = parser.parse_args([])
    assert (args.host, args.port) == ("127.0.0.1", 8417)
    args = parser.parse_args(["--host", "0.0.0.0", "--port", "9000"])
    assert (args.host, args.port) == ("0.0.0.0", 9000)


def test_server_command_starts_the_server(monkeypatch):
    from hermes_batch_mcp import server

    calls = []
    monkeypatch.setattr(server, "run_server", lambda **kwargs: calls.append(kwargs))
    cli_server.handle_server_cli(argparse.Namespace(host="127.0.0.1", port=9001))
    assert calls == [{"host": "127.0.0.1", "port": 9001}]
