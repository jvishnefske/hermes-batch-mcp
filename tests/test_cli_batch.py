"""`hermes batch`: talking to a local stand-in for the Message Batches API."""

import argparse
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from hermes_batch_mcp import cli_batch

SUCCEEDED = {
    "custom_id": "hermes-0",
    "result": {
        "type": "succeeded",
        "message": {
            "content": [
                {"type": "text", "text": "first"},
                {"type": "mcp_tool_use", "name": "terminal"},
                {"type": "text", "text": "second"},
            ]
        },
    },
}
ERRORED = {
    "custom_id": "hermes-0",
    "result": {"type": "errored", "error": {"type": "overloaded"}},
}


class BatchApi:
    """Records requests and answers like the Batches endpoints."""

    def __init__(self):
        self.requests = []
        self.statuses = ["in_progress", "ended"]
        self.results = [SUCCEEDED]


@pytest.fixture
def api(monkeypatch):
    state = BatchApi()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _record(self):
            length = int(self.headers.get("content-length") or 0)
            body = self.rfile.read(length) if length else b""
            state.requests.append(
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": json.loads(body) if body else None,
                }
            )

        def _send(self, payload, content_type="application/json"):
            self.send_response(200)
            self.send_header("content-type", content_type)
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self):
            self._record()
            self._send(json.dumps({"id": "msgbatch_1"}).encode())

        def do_GET(self):
            self._record()
            if self.path.endswith("/results"):
                lines = [json.dumps(r) for r in state.results]
                self._send(("\n".join(lines) + "\n\n").encode(), "application/x-jsonl")
            else:
                status = state.statuses.pop(0) if state.statuses else "ended"
                counts = {
                    "processing": int(status != "ended"),
                    "succeeded": 0,
                    "errored": 0,
                }
                self._send(
                    json.dumps(
                        {"processing_status": status, "request_counts": counts}
                    ).encode()
                )

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(
        cli_batch, "API_BASE", f"http://127.0.0.1:{server.server_address[1]}"
    )
    monkeypatch.setattr(cli_batch, "POLL_INTERVAL", 0)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    yield state
    server.shutdown()
    server.server_close()


def parse(*argv):
    parser = argparse.ArgumentParser()
    cli_batch.setup_batch_cli(parser)
    return parser.parse_args(argv)


def test_argument_defaults():
    args = parse("hello")
    assert args.prompt == "hello"
    assert args.model == cli_batch.DEFAULT_MODEL
    assert args.max_tokens == cli_batch.DEFAULT_MAX_TOKENS
    assert args.mcp_url == cli_batch.DEFAULT_MCP_URL
    assert args.system is None
    assert not args.no_mcp
    assert args.poll is None
    assert not args.json


def test_api_key_from_the_environment(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert cli_batch._load_api_key() == "from-env"


def test_api_key_from_hermes_env_file(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / ".env").write_text("OTHER=1\n  ANTHROPIC_API_KEY='from-file'  \n")
    assert cli_batch._load_api_key() == "from-file"


def test_missing_api_key_exits(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / ".env").write_text("OTHER=1\n")
    with pytest.raises(SystemExit) as exc:
        cli_batch._load_api_key()
    assert exc.value.code == 1
    assert "ANTHROPIC_API_KEY not found" in capsys.readouterr().err


def test_batch_with_mcp_tools(api, capsys):
    cli_batch.handle_batch_cli(parse("list files", "--system", "be brief"))
    create, first_poll, second_poll, results = api.requests
    assert create["method"] == "POST"
    assert create["path"] == "/v1/messages/batches"
    assert create["headers"]["x-api-key"] == "test-key"
    assert create["headers"]["anthropic-version"] == cli_batch.API_VERSION
    assert create["headers"]["content-type"] == "application/json"
    assert create["headers"]["anthropic-beta"] == "mcp-client-2025-04-04"
    params = create["body"]["requests"][0]["params"]
    assert create["body"]["requests"][0]["custom_id"] == "hermes-0"
    assert params["messages"] == [{"role": "user", "content": "list files"}]
    assert params["system"] == "be brief"
    assert params["max_tokens"] == cli_batch.DEFAULT_MAX_TOKENS
    assert params["mcp_servers"] == [
        {
            "type": "url",
            "url": cli_batch.DEFAULT_MCP_URL,
            "name": "hermes-tools",
            "tool_configuration": {"enabled": True},
        }
    ]
    assert (
        first_poll["path"] == second_poll["path"] == "/v1/messages/batches/msgbatch_1"
    )
    assert results["path"] == "/v1/messages/batches/msgbatch_1/results"
    out, err = capsys.readouterr()
    assert out == "first\nsecond\n"
    assert "MCP → http://localhost:8417/mcp" in err
    assert "batch msgbatch_1: ended" in err


def test_plain_batch_without_mcp_prints_json(api, capsys):
    api.results = [ERRORED]
    cli_batch.handle_batch_cli(parse("hi", "--no-mcp", "--json", "-m", "m-1"))
    create = api.requests[0]
    assert "anthropic-beta" not in create["headers"]
    params = create["body"]["requests"][0]["params"]
    assert "mcp_servers" not in params
    assert "system" not in params
    assert params["model"] == "m-1"
    out, err = capsys.readouterr()
    assert json.loads(out) == ERRORED
    assert ", no MCP" in err


def test_prompt_from_stdin(api, monkeypatch, capsys):
    monkeypatch.setattr(cli_batch.sys, "stdin", io.StringIO("  from a pipe \n"))
    cli_batch.handle_batch_cli(parse("-"))
    params = api.requests[0]["body"]["requests"][0]["params"]
    assert params["messages"][0]["content"] == "from a pipe"
    assert capsys.readouterr().out == "first\nsecond\n"


class Tty(io.StringIO):
    def isatty(self):
        return True


@pytest.mark.parametrize(
    ("stdin", "argv", "message"),
    [
        (Tty(""), (), "provide a prompt or pipe stdin"),
        (io.StringIO("   "), ("-",), "empty prompt"),
        (io.StringIO(""), ("",), "empty prompt"),
    ],
)
def test_missing_prompt_exits_with_usage_error(
    api, monkeypatch, capsys, stdin, argv, message
):
    monkeypatch.setattr(cli_batch.sys, "stdin", stdin)
    args = parse(*argv)
    with pytest.raises(SystemExit) as exc:
        cli_batch.handle_batch_cli(args)
    assert exc.value.code == 2
    assert message in capsys.readouterr().err
    assert api.requests == []


@pytest.mark.parametrize("as_json", [False, True])
def test_resume_polling_an_existing_batch(api, capsys, as_json):
    argv = ["--poll", "msgbatch_7"] + (["--json"] if as_json else [])
    cli_batch.handle_batch_cli(parse(*argv))
    assert [r["method"] for r in api.requests] == ["GET", "GET", "GET"]
    assert api.requests[-1]["path"] == "/v1/messages/batches/msgbatch_7/results"
    out = capsys.readouterr().out
    if as_json:
        assert json.loads(out) == SUCCEEDED
    else:
        assert out == "first\nsecond\n"


def test_poll_gives_up_after_the_timeout(api, capsys):
    api.statuses = ["in_progress"] * 10
    with pytest.raises(SystemExit) as exc:
        cli_batch._poll("test-key", "msgbatch_1", timeout=0)
    assert exc.value.code == 1
    assert "did not finish within 0s" in capsys.readouterr().err


def test_extract_text_reports_errors():
    assert cli_batch._extract_text(SUCCEEDED) == "first\nsecond"
    assert cli_batch._extract_text(ERRORED) == (
        '[batch error: {"type": "errored", "error": {"type": "overloaded"}}]'
    )
    assert cli_batch._extract_text({}) == "[batch error: {}]"
