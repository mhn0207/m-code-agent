# 两种协议都用 request_id 把回复对回原请求。状态只在本次团队会话内保留。
from dataclasses import dataclass
from time import time
from uuid import uuid4


REQUEST_TYPES = {"shutdown_request", "plan_approval_request"}
RESPONSE_TYPES = {"shutdown_response", "plan_approval_response"}


@dataclass
class ProtocolState:
    request_id: str
    type: str
    sender: str
    target: str
    status: str
    payload: str
    created_at: float
    response: bool | None = None  # 已寄出但对方还没消费的决定


class TeamProtocols:
    # 调用方持有 AgentTeam 的锁，让发信、匹配回复与队友状态变更保持顺序。
    def __init__(self, send):
        self._send = send
        self.requests: dict[str, ProtocolState] = {}

    def request(self, kind: str, sender: str, target: str, payload: str) -> ProtocolState:
        request_id = f"req_{uuid4().hex}"
        state = ProtocolState(request_id, kind, sender, target, "pending", payload, time())
        self._send(sender, target, payload, f"{kind}_request", metadata={"request_id": request_id})
        self.requests[request_id] = state
        return state

    def reply(self, state: ProtocolState, approve: bool, content: str) -> None:
        if state.status != "pending" or state.response is not None:
            raise ValueError(f"Request {state.request_id} has already been answered")
        self._send(
            state.target, state.sender, content, f"{state.type}_response",
            metadata={"request_id": state.request_id, "approve": approve},
        )
        state.response = approve

    def _state_for(self, message: dict) -> ProtocolState | None:
        metadata = message.get("metadata")
        request_id = metadata.get("request_id") if isinstance(metadata, dict) else None
        return self.requests.get(request_id) if isinstance(request_id, str) else None

    def match_request(self, message: dict) -> ProtocolState | None:
        state = self._state_for(message)
        if (
            state is not None and state.status == "pending" and state.response is None
            and message.get("type") == f"{state.type}_request"
            and message.get("from") == state.sender and message.get("to") == state.target
            and message.get("content") == state.payload
        ):
            return state
        return None

    def match_response(self, message: dict) -> ProtocolState | None:
        state = self._state_for(message)
        if state is None or state.status != "pending" or message.get("type") != f"{state.type}_response":
            return None
        approve = message["metadata"].get("approve")
        # 回复必须来自原收件人，并写给原发件人。只认框架确实发出过的决定，重复回复不覆盖状态。
        if message.get("from") != state.target or message.get("to") != state.sender or type(approve) is not bool:
            return None
        if state.response is not approve:
            return None
        state.status = "approved" if approve else "rejected"
        return state


REQUEST_SHUTDOWN_TOOL = {
    "name": "request_shutdown",
    "description": "Ask a teammate to stop after its current tool finishes. Check the inbox for the correlated response.",
    "input_schema": {
        "type": "object",
        "properties": {"name": {"type": "string"}, "reason": {"type": "string"}},
        "required": ["name"],
    },
}
REQUEST_PLAN_TOOL = {
    "name": "request_plan",
    "description": "Ask a teammate to prepare a plan and call submit_plan for review.",
    "input_schema": {
        "type": "object",
        "properties": {"name": {"type": "string"}, "prompt": {"type": "string"}},
        "required": ["name"],
    },
}
REVIEW_PLAN_TOOL = {
    "name": "review_plan",
    "description": "Approve or reject a teammate's submitted plan by request_id and send optional feedback.",
    "input_schema": {
        "type": "object",
        "properties": {"request_id": {"type": "string"}, "approve": {"type": "boolean"}, "feedback": {"type": "string"}},
        "required": ["request_id", "approve"],
    },
}
SUBMIT_PLAN_TOOL = {
    "name": "submit_plan",
    "description": "Send a proposed plan to Lead for review. It will reply with a decision tied to the request ID.",
    "input_schema": {
        "type": "object",
        "properties": {"plan": {"type": "string", "minLength": 1}},
        "required": ["plan"],
    },
}
