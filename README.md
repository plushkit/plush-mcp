# plush-mcp

An MCP server that lets an AI assistant browse the Plush node catalogue, run a
workflow and read the result back. Three tools, two backends, one protocol.

```
$ python examples/client_demo.py local
server: plush 0.1.0
tools: ['list_nodes', 'run_workflow', 'get_result']
list_nodes -> count=3 total=6 backend=local
run_workflow -> status=success completed=True executed=4 elapsed=0.017
  files: ['mcp_demo_96x96.png']
get_result -> found=True status=success outputs=['1', '2', '3', '4']
```

## Why it exists

A graph engine is a good tool for a model to drive: the catalogue is typed, a
workflow is JSON, and a run returns a record. What was missing was a way to say
that over MCP. This wraps the same engine the server uses, so an assistant builds
a real graph from real node specs instead of guessing at an API.

## Install

```bash
pip install ./plush-core ./plush-mcp
pip install ./plush-sdk-python     # only for the http backend
```

Requires Python 3.10+ and `mcp>=2.0` (installed for you).

## Run

```bash
plush-mcp                                                   # stdio, backend auto
plush-mcp --backend local --output-dir ./out
plush-mcp --backend http --server-url http://127.0.0.1:8188
plush-mcp --transport sse --port 8189
plush-mcp --transport streamable-http --port 8189
```

| flag | default | meaning |
| --- | --- | --- |
| `--backend` | `auto` | `local` runs the engine in-process, `http` talks to a server, `auto` uses the server when `--server-url` answers and falls back to local |
| `--server-url` | `$PLUSH_SERVER_URL` | base URL of a running `plush-server` |
| `--output-dir` | `./output` | where a local run writes its files |
| `--custom-nodes` | `$PLUSH_CUSTOM_NODES` | node packs to load (local backend) |
| `--transport` | `stdio` | `stdio`, `sse` or `streamable-http` |
| `--host` / `--port` | `127.0.0.1:8189` | bind address for the HTTP transports |

The chosen backend and transport are printed on stderr at startup, which keeps
stdout clean for the protocol.

Client config:

```json
{
  "mcpServers": {
    "plush": {
      "command": "plush-mcp",
      "args": ["--backend", "local", "--output-dir", "/home/you/plush-out"]
    }
  }
}
```

Point it at a server instead with
`["--backend", "http", "--server-url", "http://127.0.0.1:8188"]`.

## Tools

### `list_nodes`

```python
list_nodes(category: str | None = None, search: str | None = None, limit: int = 50)
```

Returns `{backend, count, total, categories, nodes[]}` where each node is
`{name, display_name, category, description, output_node, inputs[], outputs[]}`.
Each input carries `name`, `type`, `required`, `widget`, and `default`, `min`,
`max`, `step`, `choices`, `multiline` or `tooltip` when they apply. `category` is
a prefix match, so `plush/image` works; `search` matches the node id or its
description.

### `run_workflow`

```python
run_workflow(workflow: dict | str, wait: bool = True, timeout_seconds: float = 120.0,
             outputs: list[str] | None = None)
```

`workflow` is a Plush document (`{"nodes": {...}, "outputs": [...]}`), a bare node
map, or either as a JSON string. With `wait=True` it blocks and returns the full
record; with `wait=False` it returns `{prompt_id, status: "queued"|"running",
completed: false}` and you poll `get_result`.

The record:

```json
{
  "prompt_id": "457623f0-...", "backend": "local", "status": "success", "completed": true,
  "elapsed": 0.0168, "executed": 4, "cached": 0, "order": ["1", "2", "3", "4"],
  "outputs": {"4": {"values": [{"kind": "ImageBuffer", "shape": [96, 96, 3]}],
                    "files": [{"filename": "mcp_demo_96x96.png", "subfolder": "", "type": "output",
                               "bytes": 24329, "node_id": "4", "path": "/tmp/mcp-out/mcp_demo_96x96.png"}]}},
  "files": [{"filename": "mcp_demo_96x96.png", "path": "/tmp/mcp-out/mcp_demo_96x96.png"}],
  "errors": []
}
```

The http backend adds a `url` (`http://host:8188/api/view?filename=...`) to each
file descriptor. An invalid graph comes back as
`{status: "validation_error", errors: [{message, node_id, field}]}` instead of a
protocol error, so the assistant can fix the graph and try again.

### `get_result`

```python
get_result(prompt_id: str)
```

The same record plus `found: true`. An unknown id returns
`{found: false, status: "unknown", message: "..."}`. The local backend keeps the
last 100 runs in memory; the http backend reads the server's history.

## Backends

| | `local` | `http` |
| --- | --- | --- |
| engine | in-process `plush-core` | `plush-server` over HTTP |
| output files | a `path` on this machine | a `path` on the server, plus a `url` |
| history | the last 100 runs, in memory | the server's history buffer |
| needs | `plush-core` | `plush-sdk` and a running server |
| async runs | a background thread; poll with `get_result` | the server queue; poll with `get_result` |

Both return the same record shape, so a client never has to know which one is
behind it.

## Try it

`examples/client_demo.py` drives the server over stdio with the official MCP
client, and exercises all three tools plus the two failure paths:

```bash
python examples/client_demo.py local
python examples/client_demo.py http http://127.0.0.1:8188
```

Tests: `python -m pytest tests -q` (9 tests, no server needed).

## The rest of the suite

| repo | what it is |
| --- | --- |
| [plush-core](https://github.com/plushkit/plush-core) | the engine the local backend runs |
| [plush-server](https://github.com/plushkit/plush-server) | what the http backend talks to |
| [plush-cli](https://github.com/plushkit/plush-cli) | `plush run`, `plush nodes`, `plush serve` |
| [plush-sdk-python](https://github.com/plushkit/plush-sdk-python) | the client the http backend uses |
| [plush-studio](https://github.com/plushkit/plush-studio) | canvas editor |
| [plush-sdk-ts](https://github.com/plushkit/plush-sdk-ts) | TypeScript client |
| [plush-desktop](https://github.com/plushkit/plush-desktop) | Electron shell around engine + studio |
| [plush-manager](https://github.com/plushkit/plush-manager) | node pack manager |
| [plush-templates](https://github.com/plushkit/plush-templates) | ten ready-made graphs to run through these tools |
| [plush-docs](https://github.com/plushkit/plush-docs) | documentation site |

## License

Apache-2.0. See [LICENSE](LICENSE).
