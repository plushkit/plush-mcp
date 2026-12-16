"""Two ways to run Plush from an MCP client.

``local``  - execute workflows in this process with plush-core.
``http``   - talk to a running plush-server through the Python SDK.

Both expose the same three operations, returning the same record shape, so an
assistant never needs to know which one is behind it.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from plush_core import (
    Executor,
    ExecutionResult,
    Workflow,
    default_registry,
    load_custom_nodes,
)

Document = Union[dict, str]


def _document(workflow: Document) -> dict:
    import json

    if isinstance(workflow, str):
        workflow = json.loads(workflow)
    if not isinstance(workflow, dict):
        raise ValueError("workflow must be a JSON object or a JSON string")
    if "nodes" in workflow or "prompt" in workflow:
        return workflow
    return {"nodes": workflow}


def _local_record(prompt_id: str, result: ExecutionResult, output_dir: str) -> dict:
    outputs: Dict[str, Any] = {}
    for node_id, values in result.outputs_by_node.items():
        files = [f for f in result.files if f.get("node_id") == node_id]
        outputs[node_id] = {
            "values": [describe_value(v) for v in values],
            "files": [{**f, "path": str(Path(output_dir) / f.get("subfolder", "") / f["filename"])} for f in files],
        }
    return {
        "prompt_id": prompt_id,
        "backend": "local",
        "status": result.status,
        "completed": result.ok,
        "elapsed": round(result.elapsed, 4),
        "executed": result.executed,
        "cached": result.cached,
        "order": list(result.order),
        "outputs": outputs,
        "files": [{**f, "path": str(Path(output_dir) / f.get("subfolder", "") / f["filename"])} for f in result.files],
        "errors": list(result.errors),
    }


def describe_value(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    shape = getattr(value, "shape", None)
    if shape is not None:
        return {"kind": type(value).__name__, "shape": list(shape)}
    return {"kind": type(value).__name__, "repr": repr(value)[:160]}


class Backend:
    name = "backend"

    def list_nodes(self, category: Optional[str] = None, search: Optional[str] = None, limit: int = 100) -> dict:
        raise NotImplementedError

    def run_workflow(
        self,
        workflow: Document,
        *,
        wait: bool = True,
        timeout: float = 120.0,
        outputs: Optional[List[str]] = None,
    ) -> dict:
        raise NotImplementedError

    def get_result(self, prompt_id: str) -> dict:
        raise NotImplementedError


class LocalBackend(Backend):
    """Runs the engine in-process; keeps the last N run records in memory."""

    name = "local"

    def __init__(self, output_dir: str = "output", custom_nodes: Optional[str] = None,
                 registry=None, history_limit: int = 100) -> None:
        self.output_dir = str(Path(output_dir).expanduser())
        Path(self.output_dir).mkdir(parents=True, exist_ok=True)
        self.registry = registry or default_registry()
        self.custom_nodes = custom_nodes
        if custom_nodes:
            load_custom_nodes(custom_nodes, self.registry)
        self.executor = Executor(self.registry, output_dir=self.output_dir)
        self.records: "OrderedDict[str, dict]" = OrderedDict()
        self.history_limit = history_limit
        self._lock = threading.Lock()

    def _store(self, record: dict) -> None:
        with self._lock:
            self.records[record["prompt_id"]] = record
            while len(self.records) > self.history_limit:
                self.records.popitem(last=False)

    def list_nodes(self, category=None, search=None, limit=100) -> dict:
        names = self.registry.names()
        if category:
            names = [n for n in names if self.registry.get(n).CATEGORY.startswith(category)]
        if search:
            needle = search.lower()
            names = [
                n for n in names
                if needle in n.lower() or needle in (self.registry.get(n).DESCRIPTION or "").lower()
            ]
        nodes = []
        for name in names[: max(1, limit)]:
            cls = self.registry.get(name)
            nodes.append(
                {
                    "name": name,
                    "display_name": cls.DISPLAY_NAME or name,
                    "category": cls.CATEGORY,
                    "description": cls.DESCRIPTION,
                    "output_node": cls.OUTPUT_NODE,
                    "inputs": [spec.to_dict() for spec in cls.INPUTS],
                    "outputs": [spec.to_dict() for spec in cls.OUTPUTS],
                }
            )
        return {
            "backend": self.name,
            "count": len(nodes),
            "total": len(names),
            "categories": self.registry.categories(),
            "nodes": nodes,
        }

    def run_workflow(self, workflow, *, wait=True, timeout=120.0, outputs=None) -> dict:
        document = _document(workflow)
        if outputs:
            document = {**document, "outputs": list(outputs)}
        wf = Workflow.from_dict(document)
        errors = [e.to_dict() for e in wf.validate(self.registry)]
        prompt_id = str(uuid.uuid4())
        if errors:
            record = {
                "prompt_id": prompt_id, "backend": self.name, "status": "validation_error",
                "completed": False, "elapsed": 0.0, "executed": 0, "cached": 0,
                "order": [], "outputs": {}, "files": [], "errors": errors,
            }
            self._store(record)
            return record

        def execute() -> None:
            result = self.executor.run(wf, client_id="mcp")
            self._store(_local_record(prompt_id, result, self.output_dir))

        if not wait:
            self._store(
                {"prompt_id": prompt_id, "backend": self.name, "status": "running",
                 "completed": False, "elapsed": 0.0, "executed": 0, "cached": 0,
                 "order": [], "outputs": {}, "files": [], "errors": []}
            )
            threading.Thread(target=execute, name=f"plush-mcp-{prompt_id[:8]}", daemon=True).start()
            return self.records[prompt_id]

        started = time.time()
        execute()
        record = self.records[prompt_id]
        record["waited"] = round(time.time() - started, 4)
        if record["elapsed"] > timeout:
            record["warning"] = f"run took longer than the {timeout}s timeout"
        return record

    def get_result(self, prompt_id: str) -> dict:
        with self._lock:
            record = self.records.get(prompt_id)
        if record is None:
            return {"prompt_id": prompt_id, "backend": self.name, "status": "unknown",
                    "found": False, "message": "no run with that id in this server's history"}
        return {**record, "found": True}


class HttpBackend(Backend):
    """Talks to a running plush-server."""

    name = "http"

    def __init__(self, server_url: str, client_id: str = "plush-mcp", timeout: float = 60.0) -> None:
        import logging

        from plush_sdk import PlushClient

        # a stdio server must keep stdout clean for the protocol; httpx is chatty at INFO
        logging.getLogger("httpx").setLevel(logging.WARNING)

        self.server_url = server_url.rstrip("/")
        self.client = PlushClient(self.server_url, client_id=client_id, timeout=timeout)

    def list_nodes(self, category=None, search=None, limit=100) -> dict:
        info = self.client.object_info()
        names = sorted(info)
        if category:
            names = [n for n in names if info[n].get("category", "").startswith(category)]
        if search:
            needle = search.lower()
            names = [
                n for n in names
                if needle in n.lower() or needle in (info[n].get("description") or "").lower()
            ]
        nodes = [
            {
                "name": name,
                "display_name": info[name].get("display_name", name),
                "category": info[name].get("category", ""),
                "description": info[name].get("description", ""),
                "output_node": info[name].get("output_node", False),
                "inputs": list((info[name].get("input") or {}).values()),
                "outputs": info[name].get("output_types", []),
            }
            for name in names[: max(1, limit)]
        ]
        return {
            "backend": self.name,
            "server": self.server_url,
            "count": len(nodes),
            "total": len(names),
            "nodes": nodes,
        }

    def run_workflow(self, workflow, *, wait=True, timeout=120.0, outputs=None) -> dict:
        from plush_sdk import WorkflowRejected

        document = _document(workflow)
        try:
            submission = self.client.submit(document, outputs=outputs)
        except WorkflowRejected as exc:
            return {
                "prompt_id": None, "backend": self.name, "status": "validation_error",
                "completed": False, "elapsed": 0.0, "executed": 0, "cached": 0,
                "order": [], "outputs": {}, "files": [], "errors": exc.details or [
                    {"node_errors": exc.node_errors}
                ],
            }
        if not wait:
            return {
                "prompt_id": submission.prompt_id, "backend": self.name, "status": "queued",
                "completed": False, "number": submission.number,
            }
        entry = self.client.poll(submission.prompt_id, timeout=timeout)
        return self._record(entry)

    def _record(self, entry) -> dict:
        files = [
            {
                "filename": f.filename, "subfolder": f.subfolder, "type": f.type,
                "bytes": f.bytes, "node_id": f.node_id,
                "url": f"{self.server_url}/api/view?filename={f.filename}"
                       f"&subfolder={f.subfolder}&type={f.type}",
            }
            for f in entry.files
        ]
        return {
            "prompt_id": entry.prompt_id,
            "backend": self.name,
            "server": self.server_url,
            "status": entry.status,
            "completed": entry.completed,
            "elapsed": entry.elapsed,
            "executed": entry.executed,
            "cached": entry.cached,
            "order": entry.order,
            "outputs": {
                node_id: {"values": body.get("values"), "files": [
                    {"filename": f.filename, "subfolder": f.subfolder, "type": f.type,
                     "bytes": f.bytes, "node_id": f.node_id}
                    for f in body.get("files") or []
                ]}
                for node_id, body in entry.outputs.items()
            },
            "files": files,
            "errors": entry.errors,
        }

    def get_result(self, prompt_id: str) -> dict:
        entry = self.client.get(prompt_id)
        if entry is None:
            return {"prompt_id": prompt_id, "backend": self.name, "status": "unknown",
                    "found": False, "message": "no such prompt in the server's history"}
        return {**self._record(entry), "found": True}


def build_backend(
    mode: str = "auto",
    server_url: Optional[str] = None,
    output_dir: str = "output",
    custom_nodes: Optional[str] = None,
) -> Backend:
    """Pick a backend. ``auto`` uses the server when it answers, else local."""
    if mode == "local":
        return LocalBackend(output_dir=output_dir, custom_nodes=custom_nodes)
    if mode == "http":
        if not server_url:
            raise ValueError("--backend http needs --server-url or PLUSH_SERVER_URL")
        return HttpBackend(server_url)
    if server_url:
        try:
            backend = HttpBackend(server_url)
            backend.client.health()
            return backend
        except Exception:
            pass
    return LocalBackend(output_dir=output_dir, custom_nodes=custom_nodes)
