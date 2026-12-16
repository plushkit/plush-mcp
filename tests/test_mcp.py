import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

from plush_mcp.backends import LocalBackend, build_backend
from plush_mcp.server import build_server

DEMO = {
    "nodes": {
        "1": {"class_type": "PlushString", "inputs": {"value": "mcp test"}},
        "2": {"class_type": "PlushTextHash", "inputs": {"text": ["1", 0]}},
        "3": {"class_type": "PlushGradient", "inputs": {"width": 32, "height": 32, "seed": ["2", 0]}},
        "4": {"class_type": "PlushSaveImage", "inputs": {"image": ["3", 0], "filename_prefix": "mcp_test"}},
    },
    "outputs": ["4"],
}


@pytest.fixture()
def backend(tmp_path):
    return LocalBackend(output_dir=str(tmp_path))


def test_list_nodes_filters(backend):
    everything = backend.list_nodes()
    assert everything["total"] >= 20
    images = backend.list_nodes(category="plush/image")
    assert images["count"] == len(images["nodes"]) == 6
    assert all(node["category"] == "plush/image" for node in images["nodes"])
    searched = backend.list_nodes(search="gradient")
    assert [n["name"] for n in searched["nodes"]] == ["PlushGradient"]
    limited = backend.list_nodes(limit=2)
    assert len(limited["nodes"]) == 2


def test_run_workflow_writes_files(backend):
    record = backend.run_workflow(DEMO)
    assert record["status"] == "success" and record["completed"] is True
    assert record["executed"] == 4
    assert [f["filename"] for f in record["files"]] == ["mcp_test_32x32.png"]
    path = Path(record["files"][0]["path"])
    assert path.is_file() and path.read_bytes().startswith(b"\x89PNG")
    assert record["prompt_id"]


def test_get_result_round_trip(backend):
    record = backend.run_workflow(DEMO)
    again = backend.get_result(record["prompt_id"])
    assert again["found"] is True
    assert again["status"] == "success"
    assert set(again["outputs"]) == {"1", "2", "3", "4"}


def test_get_result_unknown(backend):
    missing = backend.get_result("does-not-exist")
    assert missing["found"] is False
    assert missing["status"] == "unknown"


def test_invalid_workflow_reports_errors(backend):
    record = backend.run_workflow({"1": {"class_type": "Ghost", "inputs": {}}})
    assert record["status"] == "validation_error"
    assert record["errors"][0]["node_id"] == "1"


def test_async_run_then_poll(backend):
    record = backend.run_workflow(DEMO, wait=False)
    assert record["status"] == "running"
    prompt_id = record["prompt_id"]
    deadline = time.time() + 20
    current = record
    while time.time() < deadline:
        current = backend.get_result(prompt_id)
        if current["status"] != "running":
            break
        time.sleep(0.05)
    assert current["status"] == "success"


def test_build_backend_falls_back_to_local(tmp_path):
    backend = build_backend("auto", server_url="http://127.0.0.1:9", output_dir=str(tmp_path))
    assert backend.name == "local"


def test_stdio_transport_exposes_three_tools(tmp_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "plush_mcp", "--backend", "local", "--output-dir", str(tmp_path)],
        env=None,
    )

    def payload(result):
        structured = getattr(result, "structured_content", None)
        if structured:
            return structured.get("result", structured)
        return json.loads(result.content[0].text)

    async def run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert sorted(t.name for t in tools.tools) == ["get_result", "list_nodes", "run_workflow"]
                nodes = payload(await session.call_tool("list_nodes", {"search": "gradient"}))
                assert nodes["nodes"][0]["name"] == "PlushGradient"
                record = payload(await session.call_tool("run_workflow", {"workflow": DEMO}))
                assert record["status"] == "success"
                again = payload(await session.call_tool("get_result", {"prompt_id": record["prompt_id"]}))
                assert again["found"] is True

    asyncio.run(run())


def test_server_builds(tmp_path):
    server = build_server(LocalBackend(output_dir=str(tmp_path)))
    assert server.name == "plush"
