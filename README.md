# MCP Tool Server

AI-assisted PSStack portfolio prototype demonstrating the Model Context Protocol using the official Python MCP SDK and native stdio transport. It exposes three read-only support tools, an article catalog resource and a reusable prompt. No real client data.

```mermaid
flowchart LR
  C[MCP client] <-->|stdio JSON-RPC| S[FastMCP server]
  S --> A[Search knowledge]
  S --> B[Get article]
  S --> T[Assess ticket]
  S --> R[Catalog resource and prompt]
```

## Start and test

Python 3.12 recommended. Create a virtual environment, then:

```bash
pip install -r requirements.txt
python -m unittest -v
python server.py
```

The server communicates through stdio; it waits for MCP protocol messages rather than starting an HTTP site. Configure a compatible MCP client to launch the server with the absolute path to your virtual-environment Python executable and server.py.

Example stdio client configuration (adjust paths for the selected client):

```json
{"mcpServers":{"psstack-support":{"command":"/absolute/path/.venv/bin/python","args":["/absolute/path/server.py"]}}}
```

On Windows, use the virtual environment's Scripts/python.exe path.

| Tool | Purpose |
|---|---|
| search_knowledge | Search synthetic knowledge articles |
| get_article | Retrieve a source by identifier |
| assess_ticket | Suggest category and priority for human review |

Resource: knowledge://catalog. Prompt: support_review.

Tests exercise actual MCP client/server communication using the SDK's in-memory transport, including discovery, invoking tools, validation, prompt and resource enumeration. No LLM is needed to run them. Docker can be used with stdin kept open. No authentication or network-exposed MCP transport; no arbitrary filesystem reads, command execution, external actions or credential storage. Tool content is data and a client should not treat it as trusted instructions.

## PSStack API Connect (developer preview)

[API Connect](api_connect/README.md) exposes explicitly selected read-only operations from a local OpenAPI JSON specification as native MCP tools. It includes a separate sample inventory API, validation, a fixed upstream URL, and client/server integration tests.
