"""Plush MCP server: list_nodes, run_workflow, get_result."""

from .backends import Backend, HttpBackend, LocalBackend, build_backend
from .server import build_server, main

__version__ = "0.1.0"

__all__ = ["Backend", "LocalBackend", "HttpBackend", "build_backend", "build_server", "main", "__version__"]
