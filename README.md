# hermes-batch-mcp

A Hermes plugin that runs prompts through **Anthropic's Message Batches API** at
**50 % off** all tokens, with **server-side MCP callback** so Claude can call
Hermes tools (terminal, files, search, …) during the batch run.

```
                 submit batch              MCP tool calls
  You ──────► Anthropic Batch API ──────────────► hermes-batch-mcp server (local)
                   │                                     │
                   │  Claude runs the full agentic loop   │  terminal, files,
                   │  server-side — 50 % off all tokens   │  browser, search …
                   │                                     │
                   ◄──────────── poll results ────────────┘
```

## Install

```bash
hermes plugins install /path/to/hermes-batch-mcp
hermes plugins enable hermes-batch-mcp
```

Or for development:

```bash
cd ~/src/hermes-batch-mcp
hermes plugins install .
hermes plugins enable hermes-batch-mcp
```

## Usage

```bash
# Start the MCP tool server (keep running in another terminal)
hermes batch-server
# → Listening on http://localhost:8417

# In a separate terminal, expose it with a tunnel
cloudflared tunnel --url http://localhost:8417

# Submit a prompt at 50% off
hermes batch "Scan this repo for security issues and write a report to /tmp/report.md" \
  --mcp-url https://<tunnel>.trycloudflare.com

# Resume polling a previous batch
hermes batch --poll msgbatch_01ABC...
```

### Without a tunnel (local network)

If Anthropic's servers can reach your machine (e.g. a cloud VM with a public IP):

```bash
hermes batch-server --host 0.0.0.0 --port 8417
hermes batch "your prompt" --mcp-url http://your-ip:8417
```

## How it works

1. `hermes batch-server` starts a [Streamable HTTP](https://modelcontextprotocol.io/specification/2025-03-26/basic/transports#streamable-http)
   MCP server exposing Hermes's tool surface (terminal, files, search, web).
2. `hermes batch` submits a single-request batch to the Anthropic Message Batches
   API with the MCP server URL as a server-side `mcp` connector.
3. Claude runs the agentic loop server-side — tool calls flow back to your MCP
   server over HTTP.  Zero client-side orchestration.
4. The script polls until the batch finishes and prints the result.

All tokens — input, output, tool use — are billed at **50 % of standard rates**.

## Configuration

The plugin reads `ANTHROPIC_API_KEY` from `~/.hermes/.env` or the environment.

| Flag | Default | Description |
|------|---------|-------------|
| `--model` | `claude-sonnet-4-20250514` | Model for the batch |
| `--max-tokens` | `16384` | Max output tokens |
| `--mcp-url` | `http://localhost:8417` | URL of the MCP tool server |
| `--system` | (none) | System prompt |
| `--host` | `127.0.0.1` | Bind address for batch-server |
| `--port` | `8417` | Port for batch-server |

## Requirements

- `ANTHROPIC_API_KEY` in your Hermes `.env`
- Python 3.11+
- `mcp[server]` (installed automatically)
- A tunnel (cloudflared, ngrok) for the MCP callback unless on a public IP

## License

MIT
