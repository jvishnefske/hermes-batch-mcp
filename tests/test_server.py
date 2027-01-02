"""The MCP tool server: tool handlers, the MCPServer surface, and run_server."""

import asyncio
import json
import subprocess
import sys

import pytest
from hermes_batch_mcp import server


@pytest.fixture(autouse=True)
def fresh_cwd(monkeypatch, tmp_path):
    monkeypatch.setattr(server._session, "cwd", str(tmp_path))
    return tmp_path


def run(result):
    return json.loads(result)


def test_initial_cwd_is_home(monkeypatch, tmp_path):
    monkeypatch.setattr(server.Path, "home", classmethod(lambda cls: tmp_path))
    assert server._initial_cwd() == str(tmp_path)


def test_initial_cwd_without_home_is_the_working_directory(monkeypatch):
    def no_home(cls):
        raise RuntimeError("no home")

    monkeypatch.setattr(server.Path, "home", classmethod(no_home))
    assert server._initial_cwd() == server.os.getcwd()


def test_terminal_runs_in_the_session_directory(fresh_cwd):
    (fresh_cwd / "marker.txt").write_text("x")
    result = run(server._handle_terminal("ls"))
    assert result == {"output": "marker.txt\n", "exit_code": 0}


def test_terminal_reports_stderr_and_exit_code():
    result = run(server._handle_terminal("echo out; echo err >&2; exit 3"))
    assert result["exit_code"] == 3
    assert result["output"] == "out\n\n[stderr]\nerr\n"


def test_terminal_workdir_persists(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    run(server._handle_terminal("true", workdir=str(other)))
    assert run(server._handle_terminal("pwd"))["output"].strip() == str(other)


def test_terminal_truncates_long_output():
    command = f"{sys.executable} -c \"print('a' * 30000 + 'b' * 30000)\""
    output = run(server._handle_terminal(command))["output"]
    assert output.startswith("a" * 25_000 + "\n...[truncated]...\n")
    assert output.endswith("b" * 24_999 + "\n")
    assert len(output) == 50_000 + len("\n...[truncated]...\n")


def test_terminal_timeout():
    result = run(server._handle_terminal("sleep 5", timeout=0.2))
    assert result == {"output": "Command timed out after 0.2s", "exit_code": 124}


def test_terminal_missing_workdir(tmp_path):
    result = run(server._handle_terminal("true", workdir=str(tmp_path / "missing")))
    assert result["exit_code"] == 1
    assert "missing" in result["output"]


def test_read_file_numbers_the_selected_lines(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("one\ntwo\nthree\nfour\n")
    assert run(server._handle_read_file(str(path), offset=2, limit=2)) == {
        "content": "2|two\n3|three\n",
        "total_lines": 4,
    }
    assert run(server._handle_read_file(str(path), offset=0, limit=1)) == {
        "content": "1|one\n",
        "total_lines": 4,
    }


def test_read_file_expands_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "f.txt").write_text("hi\n")
    assert run(server._handle_read_file("~/f.txt"))["content"] == "1|hi\n"


def test_read_file_errors(tmp_path):
    assert "error" in run(server._handle_read_file(str(tmp_path / "missing")))
    binary = tmp_path / "blob"
    binary.write_bytes(b"\xff\xfe\x00")
    assert "error" in run(server._handle_read_file(str(binary)))


def test_write_file_creates_parent_directories(tmp_path):
    path = tmp_path / "a" / "b" / "out.txt"
    result = run(server._handle_write_file(str(path), "héllo"))
    assert result == {"bytes_written": 6, "path": str(path)}
    assert path.read_text() == "héllo"


def test_write_file_error(tmp_path):
    assert "error" in run(server._handle_write_file(str(tmp_path), "x"))


def test_search_files(tmp_path):
    (tmp_path / "a.py").write_text("needle = 1\n")
    (tmp_path / "b.txt").write_text("needle in text\n-dash line\n")
    everything = run(server._handle_search_files("needle", str(tmp_path)))
    assert everything["exit_code"] == 0
    assert "a.py:1:needle = 1" in everything["matches"]
    assert "b.txt:1:needle in text" in everything["matches"]
    python_only = run(server._handle_search_files("needle", str(tmp_path), "*.py"))
    assert "b.txt" not in python_only["matches"]
    dash = run(server._handle_search_files("-dash", str(tmp_path)))
    assert "b.txt:2:-dash line" in dash["matches"]
    none = run(server._handle_search_files("absent", str(tmp_path)))
    assert none == {"matches": "", "exit_code": 1}


def test_search_files_failures(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("grep", 30)

    monkeypatch.setattr(server.subprocess, "run", timeout)
    assert run(server._handle_search_files("x")) == {
        "error": "search timed out after 30s"
    }

    def missing(*args, **kwargs):
        raise FileNotFoundError("grep")

    monkeypatch.setattr(server.subprocess, "run", missing)
    assert run(server._handle_search_files("x")) == {"error": "grep"}


def test_mcp_server_exposes_the_four_tools():
    mcp = server.create_mcp_server()
    tools = asyncio.run(mcp.list_tools())
    assert {tool.name for tool in tools} == {
        "terminal",
        "read_file",
        "write_file",
        "search_files",
    }
    terminal = next(tool for tool in tools if tool.name == "terminal")
    assert terminal.input_schema["required"] == ["command"]


def test_mcp_tools_run_the_handlers(tmp_path):
    mcp = server.create_mcp_server()
    path = tmp_path / "f.txt"

    async def scenario():
        calls = [
            ("write_file", {"path": str(path), "content": "found it\n"}),
            ("read_file", {"path": str(path)}),
            ("search_files", {"pattern": "found", "path": str(tmp_path)}),
            ("terminal", {"command": "cat f.txt"}),
        ]
        return [
            json.loads((await mcp.call_tool(name, arguments)).content[0].text)
            for name, arguments in calls
        ]

    written, read, found, shell = asyncio.run(scenario())
    assert written["bytes_written"] == 9
    assert read == {"content": "1|found it\n", "total_lines": 1}
    assert "f.txt:1:found it" in found["matches"]
    assert shell == {"output": "found it\n", "exit_code": 0}


def test_run_server_serves_streamable_http(monkeypatch, capsys):
    from mcp.server.mcpserver import MCPServer

    calls = []

    async def fake_run(self, **kwargs):
        calls.append((self.name, kwargs))

    monkeypatch.setattr(MCPServer, "run_streamable_http_async", fake_run)
    server.run_server(host="127.0.0.1", port=9100)
    assert calls == [("hermes-batch-mcp", {"host": "127.0.0.1", "port": 9100})]
    out = capsys.readouterr().out
    assert "listening on http://127.0.0.1:9100/mcp" in out
    assert "Tools: terminal, read_file, write_file, search_files" in out
