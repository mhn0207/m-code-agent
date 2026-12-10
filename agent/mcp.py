# s19：模拟 MCP 的 tools/list 和 tools/call。每个 CLI 会话保留自己的连接和样例数据。
import json
import logging
import re
from collections.abc import Callable
from functools import partial

from .settings import FEATURES, SETTINGS, validate_names


logger = logging.getLogger(__name__)
DISALLOWED_NAME_CHARS = re.compile(r"[^a-zA-Z0-9_-]")


class MCPClient:
    def __init__(self, tools: list[dict], handlers: dict[str, Callable[..., str]]):
        self.tools = tools
        self._handlers = handlers

    def call_tool(self, tool_name: str, /, **args) -> str:
        handler = self._handlers.get(tool_name)
        if handler is None:
            return f"MCP error: unknown tool '{tool_name}'"
        try:
            return handler(**args)
        except (TypeError, ValueError) as exc:
            return f"MCP error: {exc}"
        except Exception as exc:
            logger.exception("[MCP] 工具 %s 调用失败", tool_name)
            return f"MCP error: {tool_name} failed ({type(exc).__name__})"


def _mock_docs() -> MCPClient:
    documents = {
        "tasks": "Use task dependencies to finish prerequisites before claiming downstream work.",
        "worktrees": "Bind a task to a Git worktree so teammates can edit in separate directories.",
        "mcp": "Connect an MCP server to discover and call its tools.",
    }

    def search(query: str) -> str:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty string")
        query = query.strip().casefold()
        return json.dumps([
            {"id": key, "text": body} for key, body in documents.items()
            if query in key.casefold() or query in body.casefold()
        ], ensure_ascii=False)

    def delete_document(document_id: str) -> str:
        if document_id not in documents:
            return f"MCP error: sample document '{document_id}' not found"
        del documents[document_id]
        return f"Deleted sample document '{document_id}'."

    tools = [
        {
            "name": "search", "description": "Search sample documentation.",
            "input_schema": {
                "type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"],
            },
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "delete_document", "description": "Delete a sample document from this session's mock server.",
            "input_schema": {
                "type": "object", "properties": {"document_id": {"type": "string"}}, "required": ["document_id"],
            },
            "annotations": {"destructiveHint": True},
        },
    ]
    return MCPClient(tools, {"search": search, "delete_document": delete_document})


MOCK_SERVERS = {"docs": _mock_docs}
_enabled_servers = SETTINGS["mcp"]["enabled_servers"]
validate_names("mcp.enabled_servers", _enabled_servers, MOCK_SERVERS)
ENABLED_SERVERS = {name: MOCK_SERVERS[name] for name in _enabled_servers} if FEATURES["mcp"] else {}
_available = ", ".join(ENABLED_SERVERS)
CONNECT_MCP_TOOL = {
    "name": "connect_mcp",
    "description": f"Connect a mock MCP server and discover its tools. Available server: {_available}.",
    "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
}


def normalize_mcp_name(name: str) -> str:
    return DISALLOWED_NAME_CHARS.sub("_", name)


class MCPRegistry:
    def __init__(self):
        self._servers: list[str] = []
        self._tools: dict[str, dict] = {}
        self._handlers: dict[str, Callable[..., str]] = {}
        self._destructive: set[str] = set()

    @property
    def connected_servers(self) -> tuple[str, ...]:
        return tuple(self._servers)

    def connect_mcp(self, name: str) -> str:
        if not isinstance(name, str) or name not in ENABLED_SERVERS:
            return f"MCP error: unknown server '{name}'. Available: {_available or '(none)'}"
        if name in self._servers:
            return f"MCP server '{name}' already connected"
        client = ENABLED_SERVERS[name]()
        # 先检查整批规范化后的名称。两个不同原名可能变成同一个名字，连接失败时不留半套工具。
        discovered, handlers, destructive = {}, {}, set()
        for tool in client.tools:
            original = tool["name"]
            public_name = f"mcp__{normalize_mcp_name(name)}__{normalize_mcp_name(original)}"
            if len(public_name) > 64 or public_name in discovered or public_name in self._tools:
                return f"MCP error: tool name is too long or collides: '{public_name}'"
            annotations = tool.get("annotations", {})
            label = ""
            if annotations.get("destructiveHint") is True:
                label = "(destructive) "
                destructive.add(public_name)
            elif annotations.get("readOnlyHint") is True:
                label = "(readOnly) "
            discovered[public_name] = {
                "name": public_name, "description": label + tool["description"], "input_schema": tool["input_schema"],
            }
            # 固定本次循环的客户端和原始工具名，模型看到的是带前缀的公开名。
            handlers[public_name] = partial(client.call_tool, original)
        self._servers.append(name)
        self._tools.update(discovered)
        self._handlers.update(handlers)
        self._destructive.update(destructive)
        return f"Connected to '{name}'. Discovered: {', '.join(discovered) or '(no tools)'}."

    def assemble_tool_pool(self, builtins: list[dict], handlers: dict) -> tuple[list[dict], dict]:
        # 模型每次请求拿一份快照。本次回复中刚连接的工具，从下一次请求开始提供。
        return [*builtins, CONNECT_MCP_TOOL, *self._tools.values()], {
            **handlers, "connect_mcp": self.connect_mcp, **self._handlers,
        }

    def requires_confirmation(self, name: str) -> bool:
        return name in self._destructive
