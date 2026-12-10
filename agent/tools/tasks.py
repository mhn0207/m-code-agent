# s12 持久任务。每个任务单独保存为 JSON，重启后仍可按 ID 查询和继续。
import json
import re
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from functools import wraps
from pathlib import Path
from time import time
from uuid import uuid4

from ..settings import SETTINGS
from ..storage import atomic_write, file_lock
from .files import WORKDIR


TASK_DIR = WORKDIR / SETTINGS["paths"]["tasks"]
TASK_ID_PATTERN = r"^task_[a-z0-9_]{1,64}$"
TASK_ID_SCHEMA = {"type": "string", "pattern": TASK_ID_PATTERN, "description": "ID returned by a task tool."}


@dataclass
class Task:
    id: str
    subject: str
    description: str
    status: str
    owner: str | None
    blockedBy: list[str]
    worktree: str | None = None


def _local_path(path: Path) -> Path:
    # 目录或文件若被符号链接指向别处，拒绝沿着链接读写，任务文件应当留在 .tasks 里。
    if path.resolve() != path:
        raise ValueError(f"Unexpected task path: {path.name}")
    return path


def _task_path(task_id: str) -> Path:
    # ID 会成为文件名，只接受约定格式，避免路径分隔符和 Windows 特殊文件名。
    if not re.fullmatch(TASK_ID_PATTERN, task_id):
        raise ValueError(f"Invalid task ID: {task_id}")
    return _local_path(TASK_DIR / f"{task_id}.json")


@contextmanager
def _task_lock():
    directory = _local_path(TASK_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    # 同一个项目的 CLI 共用这把锁。检查状态和保存必须连在一起，否则两个终端可能同时认领。
    # 用操作系统的文件锁。进程关闭文件或退出时锁会释放，空的 .lock 文件可以继续复用。
    with file_lock(_local_path(directory / ".lock")):
        yield


def _task_json(task: Task) -> str:
    return json.dumps(asdict(task), ensure_ascii=False, indent=2)


def _load_task(task_id: str) -> Task:
    try:
        return Task(**json.loads(_task_path(task_id).read_text(encoding="utf-8")))
    except FileNotFoundError:
        raise FileNotFoundError(f"Task not found: {task_id}") from None


def _all_tasks():
    for path in sorted(_local_path(TASK_DIR).glob("task_*.json")):
        yield _load_task(path.stem)


def _unfinished_dependencies(task: Task, finishing_id: str | None = None) -> list[str]:
    blockers = []
    for dep_id in task.blockedBy:
        if dep_id == finishing_id:
            continue
        try:
            if _load_task(dep_id).status == "completed":
                continue
        except FileNotFoundError:
            # 依赖写错或对应文件丢失，都当作未完成。
            pass
        blockers.append(dep_id)
    return blockers


def _task_tool(handler):
    # 与文件工具一样，把输入或存储错误作为工具结果回传，主循环还能继续。
    @wraps(handler)
    def run(*args, **kwargs):
        try:
            return handler(*args, **kwargs)
        except (OSError, TypeError, ValueError) as exc:
            return f"Error: {exc}"

    return run


@_task_tool
def create_task(subject: str, description: str = "", blockedBy: list[str] | None = None) -> str:
    if not isinstance(subject, str) or not subject.strip():
        return "Error: subject must be a non-empty string"
    if not isinstance(description, str):
        return "Error: description must be a string"
    dependencies = [] if blockedBy is None else blockedBy
    if not isinstance(dependencies, list) or any(
        not isinstance(dep_id, str) or not re.fullmatch(TASK_ID_PATTERN, dep_id) for dep_id in dependencies
    ):
        return "Error: blockedBy must be a list of task IDs"

    with _task_lock():
        task_id = f"task_{int(time())}_{uuid4().hex[:8]}"
        path = _task_path(task_id)
        if path.exists():
            return "Error: task ID already exists, retry creation"
        task = Task(task_id, subject.strip(), description, "pending", None, dependencies)
        result = _task_json(task)
        atomic_write(path, result + "\n")
    return result


@_task_tool
def list_tasks() -> str:
    with _task_lock():
        lines = [
            f"{task.id} [{task.status}] {task.subject}" + (f" (worktree: {task.worktree})" if task.worktree else "")
            for task in _all_tasks()
        ]
    return "\n".join(lines) or "(no tasks)"


@_task_tool
def get_task(task_id: str) -> str:
    with _task_lock():
        return _task_json(_load_task(task_id))


@_task_tool
def claim_task(task_id: str, owner: str = "agent") -> str:
    return claim_task_for_owner(task_id, owner)[0]


def claim_task_for_owner(
    task_id: str, owner: str, check_workspace: Callable[[Task], str | None] | None = None,
) -> tuple[str, Task | None]:
    if not isinstance(owner, str) or not owner.strip():
        return "Error: owner must be a non-empty string", None
    with _task_lock():
        task = _load_task(task_id)
        reason = _claim_blocker(task)
        if reason:
            return reason, None
        if check_workspace is not None:
            reason = check_workspace(task)
            if reason:
                return reason, None
        return _save_claim(task, owner.strip()), task


def _claim_blocker(task: Task) -> str | None:
    if task.status != "pending":
        return f"Error: Task {task.id} is {task.status}, cannot claim"
    if task.owner:
        return f"Error: Task {task.id} already owned by {task.owner}"
    blockers = _unfinished_dependencies(task)
    if blockers:
        return f"Blocked by: {', '.join(blockers)}"
    return None


def _save_claim(task: Task, owner: str) -> str:
    task.owner = owner
    task.status = "in_progress"
    atomic_write(_task_path(task.id), _task_json(task) + "\n")
    return f"Claimed {task.id} ({task.subject})"


def claim_next_task(owner: str, check_workspace: Callable[[Task], str | None] | None = None) -> Task | None:
    # 自动认领与手动认领共用文件锁。扫描到可做的任务后，在放锁前就写好负责人。
    with _task_lock():
        for task in _all_tasks():
            if _claim_blocker(task) is None and (check_workspace is None or check_workspace(task) is None):
                _save_claim(task, owner)
                return task
    return None


@_task_tool
def complete_task(task_id: str, *, owner: str | None = None) -> str:
    with _task_lock():
        task = _load_task(task_id)
        if task.status != "in_progress":
            return f"Error: Task {task_id} is {task.status}, cannot complete"
        if owner is not None and task.owner != owner:
            return f"Error: Task {task_id} is not owned by {owner}"
        # 只计算依赖本任务的下游。暂时把本任务视为已完成，确认其他依赖也都满足后再保存。
        unblocked = [
            f"{other.subject} ({other.id})"
            for other in _all_tasks()
            if other.status == "pending" and task_id in other.blockedBy
            and not _unfinished_dependencies(other, finishing_id=task_id)
        ]
        task.status = "completed"
        atomic_write(_task_path(task_id), _task_json(task) + "\n")
    lines = [f"Completed {task_id} ({task.subject})"]
    if unblocked:
        lines.append(f"Unblocked: {', '.join(unblocked)}")
    return "\n".join(lines)


TASK_TOOLS = [
    {
        "name": "create_task",
        "description": "Create a persistent task. Create prerequisites first and pass their IDs in blockedBy.",
        "input_schema": {
            "type": "object",
            "properties": {
                "subject": {"type": "string", "minLength": 1},
                "description": {"type": "string"},
                "blockedBy": {"type": "array", "items": TASK_ID_SCHEMA},
            },
            "required": ["subject"],
        },
    },
    {
        "name": "list_tasks",
        "description": "List persistent tasks by ID, status, and subject. Use this to resume after restarting.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_task",
        "description": "Read a persistent task's full description, owner, status, and prerequisite IDs.",
        "input_schema": {"type": "object", "properties": {"task_id": TASK_ID_SCHEMA}, "required": ["task_id"]},
    },
    {
        "name": "claim_task",
        "description": "Claim a pending task once all prerequisites have completed.",
        "input_schema": {
            "type": "object",
            "properties": {"task_id": TASK_ID_SCHEMA, "owner": {"type": "string", "minLength": 1}},
            "required": ["task_id"],
        },
    },
    {
        "name": "complete_task",
        "description": "Complete an in-progress task and report its newly unblocked downstream tasks.",
        "input_schema": {"type": "object", "properties": {"task_id": TASK_ID_SCHEMA}, "required": ["task_id"]},
    },
]

TASK_HANDLERS = {
    "create_task": create_task,
    "list_tasks": list_tasks,
    "get_task": get_task,
    "claim_task": claim_task,
    "complete_task": complete_task,
}
