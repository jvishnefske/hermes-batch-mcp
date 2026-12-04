"""CLI: `hermes batch "prompt"` — submit via Anthropic Batch API with MCP callback."""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

API_BASE = "https://api.anthropic.com"
API_VERSION = "2023-06-01"
DEFAULT_MODEL = "claude-sonnet-4-20250514"
DEFAULT_MAX_TOKENS = 16384
DEFAULT_MCP_URL = "http://localhost:8417/mcp"
POLL_INTERVAL = 2.0
POLL_TIMEOUT = 3600


def add_parser(subparsers):
    p = subparsers.add_parser(
        "batch",
        help="Submit a prompt via Anthropic Batch API (50%% off, MCP tools)",
    )
    p.add_argument("prompt", nargs="?", default=None, help="Prompt text (use - for stdin)")
    p.add_argument("--model", "-m", default=DEFAULT_MODEL, help=f"Model (default: {DEFAULT_MODEL})")
    p.add_argument("--system", "-s", default=None, help="System prompt")
    p.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    p.add_argument("--mcp-url", default=DEFAULT_MCP_URL,
                    help=f"MCP server URL (default: {DEFAULT_MCP_URL})")
    p.add_argument("--no-mcp", action="store_true", help="Disable MCP tools (plain batch)")
    p.add_argument("--poll", metavar="BATCH_ID", help="Resume polling an existing batch")
    p.add_argument("--json", action="store_true", help="Print raw JSON result")
    return p


def _load_api_key() -> str:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        return key
    hermes_home = os.environ.get("HERMES_HOME", str(Path.home() / ".hermes"))
    env_path = Path(hermes_home) / ".env"
    if env_path.is_file():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if line.startswith("ANTHROPIC_API_KEY="):
                return line.split("=", 1)[1].strip().strip("'\"")
    print("error: ANTHROPIC_API_KEY not found", file=sys.stderr)
    sys.exit(1)


def _api(method: str, path: str, key: str, body: dict | None = None,
         betas: list[str] | None = None) -> dict:
    url = f"{API_BASE}{path}"
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("x-api-key", key)
    req.add_header("anthropic-version", API_VERSION)
    req.add_header("content-type", "application/json")
    if betas:
        req.add_header("anthropic-beta", ",".join(betas))
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def _create_batch(key: str, model: str, messages: list[dict],
                  system: str | None, max_tokens: int,
                  mcp_url: str | None) -> str:
    params: dict = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": messages,
    }
    if system:
        params["system"] = system

    # Server-side MCP connector — Claude calls our tool server during the batch.
    betas = []
    if mcp_url:
        params["mcp_servers"] = [
            {
                "type": "url",
                "url": mcp_url,
                "name": "hermes-tools",
                "tool_configuration": {"enabled": True},
            }
        ]
        betas.append("mcp-client-2025-04-04")

    body = {
        "requests": [
            {"custom_id": "hermes-0", "params": params}
        ]
    }
    result = _api("POST", "/v1/messages/batches", key, body, betas=betas or None)
    return result["id"]


def _poll(key: str, batch_id: str, timeout: float = POLL_TIMEOUT) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        batch = _api("GET", f"/v1/messages/batches/{batch_id}", key)
        status = batch.get("processing_status")
        counts = batch.get("request_counts", {})
        print(
            f"\r  batch {batch_id}: {status}"
            f" (processing={counts.get('processing', 0)},"
            f" succeeded={counts.get('succeeded', 0)},"
            f" errored={counts.get('errored', 0)})",
            end="", file=sys.stderr, flush=True,
        )
        if status == "ended":
            print(file=sys.stderr)
            return batch
        time.sleep(POLL_INTERVAL)
    print(file=sys.stderr)
    print(f"error: batch {batch_id} did not finish within {timeout}s", file=sys.stderr)
    sys.exit(1)


def _fetch_results(key: str, batch_id: str) -> list[dict]:
    url = f"{API_BASE}/v1/messages/batches/{batch_id}/results"
    req = urllib.request.Request(url)
    req.add_header("x-api-key", key)
    req.add_header("anthropic-version", API_VERSION)
    results = []
    with urllib.request.urlopen(req, timeout=60) as resp:
        for line in resp:
            line = line.decode().strip()
            if line:
                results.append(json.loads(line))
    return results


def _extract_text(result: dict) -> str:
    if result.get("result", {}).get("type") == "succeeded":
        message = result["result"]["message"]
        parts = []
        for block in message.get("content", []):
            if block.get("type") == "text":
                parts.append(block["text"])
        return "\n".join(parts)
    error = result.get("result", {})
    return f"[batch error: {json.dumps(error)}]"


def run(args):
    key = _load_api_key()

    if args.poll:
        _poll(key, args.poll)
        for r in _fetch_results(key, args.poll):
            if args.json:
                print(json.dumps(r, indent=2))
            else:
                print(_extract_text(r))
        return

    prompt = args.prompt
    if prompt is None or prompt == "-":
        if sys.stdin.isatty():
            print("error: provide a prompt or pipe stdin", file=sys.stderr)
            sys.exit(2)
        prompt = sys.stdin.read().strip()
    if not prompt:
        print("error: empty prompt", file=sys.stderr)
        sys.exit(2)

    mcp_url = None if args.no_mcp else args.mcp_url
    mcp_label = f", MCP → {mcp_url}" if mcp_url else ", no MCP"
    print(f"submitting to Anthropic Batch API ({args.model}, 50% off{mcp_label})...",
          file=sys.stderr)

    batch_id = _create_batch(
        key, args.model,
        [{"role": "user", "content": prompt}],
        system=args.system,
        max_tokens=args.max_tokens,
        mcp_url=mcp_url,
    )
    print(f"batch {batch_id}", file=sys.stderr)

    _poll(key, batch_id)
    for r in _fetch_results(key, batch_id):
        if args.json:
            print(json.dumps(r, indent=2))
        else:
            print(_extract_text(r))
