"""Drive the Plush MCP server over stdio with the official MCP client.

    python examples/client_demo.py local
    python examples/client_demo.py http http://127.0.0.1:8188
"""

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

DEMO = {
    "nodes": {
        "1": {"class_type": "PlushString", "inputs": {"value": "mcp demo prompt"}},
        "2": {"class_type": "PlushTextHash", "inputs": {"text": ["1", 0]}},
        "3": {"class_type": "PlushGradient",
              "inputs": {"width": 96, "height": 96, "hue": 0.33, "seed": ["2", 0]}},
        "4": {"class_type": "PlushSaveImage",
              "inputs": {"image": ["3", 0], "filename_prefix": "mcp_demo"}},
    },
    "outputs": ["4"],
}


def payload(result):
    """Unwrap a CallToolResult into plain JSON."""
    structured = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    if structured:
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        return structured
    for block in result.content:
        if getattr(block, "type", "") == "text":
            return json.loads(block.text)
    return {}


async def main(mode: str, server_url: str) -> int:
    args = [sys.executable, "-m", "plush_mcp", "--backend", mode, "--output-dir", "/tmp/mcp-out"]
    if mode == "http":
        args += ["--server-url", server_url]
    params = StdioServerParameters(command=args[0], args=args[1:], env=None)

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            info = getattr(init, "server_info", None) or init.serverInfo
            print(f"server: {info.name} {info.version}")

            tools = await session.list_tools()
            print(f"tools: {[tool.name for tool in tools.tools]}")
            for tool in tools.tools:
                schema = getattr(tool, "input_schema", None) or tool.inputSchema
                props = list((schema or {}).get("properties", {}))
                print(f"  {tool.name}{tuple(props)}")

            nodes = payload(await session.call_tool("list_nodes", {"category": "plush/image", "limit": 3}))
            print(f"list_nodes -> count={nodes['count']} total={nodes['total']} backend={nodes['backend']}")
            for node in nodes["nodes"]:
                print(f"  {node['name']:<16} {node['category']:<12} in={[i['name'] for i in node['inputs']]}")

            run = payload(await session.call_tool("run_workflow", {"workflow": DEMO, "wait": True}))
            print(f"run_workflow -> status={run['status']} completed={run['completed']} "
                  f"executed={run['executed']} elapsed={run['elapsed']}")
            print(f"  files: {[f['filename'] for f in run['files']]}")
            prompt_id = run["prompt_id"]

            again = payload(await session.call_tool("get_result", {"prompt_id": prompt_id}))
            print(f"get_result -> found={again['found']} status={again['status']} "
                  f"outputs={list(again['outputs'])}")

            missing = payload(await session.call_tool("get_result", {"prompt_id": "nope"}))
            print(f"get_result(unknown) -> found={missing['found']} status={missing['status']}")

            bad = payload(await session.call_tool("run_workflow", {"workflow": {"1": {"class_type": "Ghost", "inputs": {}}}}))
            print(f"run_workflow(invalid) -> status={bad['status']} errors={bad['errors'][:1]}")
    return 0


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "local"
    url = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8188"
    raise SystemExit(asyncio.run(main(mode, url)))
