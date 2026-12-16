"""MCP server exposing Plush to an AI assistant.

Tools:
    list_nodes(category, search, limit)     browse the node catalogue
    run_workflow(workflow, wait, timeout)   execute a graph, return the record
    get_result(prompt_id)                   fetch a run's record by id

Transports: stdio (default), sse, streamable-http.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Union

from mcp.server.mcpserver import MCPServer

from .backends import Backend, build_backend

INSTRUCTIONS = """Plush runs AI workflows as typed graphs.

A workflow is {"nodes": {"<id>": {"class_type": "<NodeClass>", "inputs": {...}}}, "outputs": ["<id>"]}.
An input value is a literal, or a link ["<node_id>", <output_slot>] to another node's output.

Start with list_nodes to learn the available node classes and their input names and types.
Build the graph, then call run_workflow. Every run returns a prompt_id; call get_result with
that id to read the record again (status, per-node outputs, generated files, errors).
"""


def build_server(backend: Backend, name: str = "plush", version: str = "0.1.0") -> MCPServer:
    server = MCPServer(name=name, version=version, instructions=INSTRUCTIONS)

    @server.tool(
        description="List Plush node classes with their typed inputs and outputs. "
                    "Filter by category prefix (e.g. 'plush/image') or a search substring."
    )
    def list_nodes(
        category: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        return backend.list_nodes(category=category, search=search, limit=limit)

    @server.tool(
        description="Execute a Plush workflow graph. Accepts the workflow document (or a bare "
                    "node map). With wait=true it blocks until the run finishes and returns the "
                    "full record; with wait=false it returns a prompt_id immediately."
    )
    def run_workflow(
        workflow: Union[Dict[str, Any], str],
        wait: bool = True,
        timeout_seconds: float = 120.0,
        outputs: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        try:
            return backend.run_workflow(
                workflow, wait=wait, timeout=timeout_seconds, outputs=outputs
            )
        except json.JSONDecodeError as exc:
            return {"status": "invalid_workflow", "completed": False,
                    "errors": [{"message": f"workflow is not valid JSON: {exc}"}]}
        except Exception as exc:
            return {"status": "error", "completed": False,
                    "errors": [{"message": f"{type(exc).__name__}: {exc}"}]}

    @server.tool(
        description="Fetch a run record by prompt_id: status, per-node outputs, generated files "
                    "and errors. Use after run_workflow, or to poll a run started with wait=false."
    )
    def get_result(prompt_id: str) -> Dict[str, Any]:
        return backend.get_result(prompt_id)

    return server


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="plush-mcp", description="MCP server for Plush workflows."
    )
    parser.add_argument(
        "--backend", choices=("auto", "local", "http"),
        default=os.environ.get("PLUSH_MCP_BACKEND", "auto"),
        help="local runs the engine in-process; http talks to plush-server; auto tries the server first.",
    )
    parser.add_argument(
        "--server-url", default=os.environ.get("PLUSH_SERVER_URL", ""),
        help="Base URL of a running plush-server, e.g. http://127.0.0.1:8188",
    )
    parser.add_argument("--output-dir", default=os.environ.get("PLUSH_OUTPUT_DIR", "output"))
    parser.add_argument("--custom-nodes", default=os.environ.get("PLUSH_CUSTOM_NODES", ""))
    parser.add_argument("--transport", choices=("stdio", "sse", "streamable-http"), default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8189)
    args = parser.parse_args(argv)

    try:
        backend = build_backend(
            args.backend,
            server_url=args.server_url or None,
            output_dir=args.output_dir,
            custom_nodes=args.custom_nodes or None,
        )
    except Exception as exc:
        print(f"plush-mcp: cannot start backend: {exc}", file=sys.stderr)
        return 2

    server = build_server(backend)
    print(f"plush-mcp backend={backend.name} transport={args.transport}", file=sys.stderr)

    if args.transport == "stdio":
        server.run("stdio")
    else:
        server.settings.host = args.host
        server.settings.port = args.port
        server.run(args.transport)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
