# s18：用 Git 管理独立目录和分支，用任务文件记录哪张卡片在哪个目录做。
import json
import re
import subprocess
from pathlib import Path
from time import time

from .settings import FEATURES, SETTINGS
from .tools import tasks
from .tools.files import WORKDIR


def worktree_path(name: str) -> Path:
    if (
        not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}", name)
        or name.endswith(".") or ".." in name or name.endswith(".lock") or name.casefold() == "events.jsonl"
        or re.fullmatch(r"(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])", name.split(".")[0])
    ):
        raise ValueError(f"Invalid worktree name: {name}")
    path = WORKDIR / SETTINGS["paths"]["worktrees"] / name
    # 拒绝目录链接和路径别名，Git 的创建和删除目标都必须留在项目的 .worktrees 下。
    if path.resolve() != path:
        raise ValueError(f"Unexpected worktree path: {path}")
    return path


def _git(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(
        ["git", *args], cwd=cwd if cwd is not None else WORKDIR, stdin=subprocess.DEVNULL,
        capture_output=True, encoding="utf-8", errors="replace", timeout=SETTINGS["shell"]["git_timeout_seconds"],
    )
    if result.returncode:
        raise ValueError(f"Git: {result.stderr.strip() or result.stdout.strip() or result.returncode}")
    return result.stdout


def _registered_path(name: str) -> Path:
    path = worktree_path(name)
    # Git 自己的清单也是重启后的索引。空字符 分隔格式能处理包含空格的仓库路径。
    for entry in _git("worktree", "list", "--porcelain", "-z").split("\0\0"):
        fields = entry.split("\0")
        if (
            fields[0].startswith("worktree ") and Path(fields[0].removeprefix("worktree ")) == path
            and f"branch refs/heads/wt/{name}" in fields and path.is_dir()
        ):
            return path
    raise ValueError(f"Worktree is missing or no longer on branch wt/{name}")


def check_task_workspace(task: tasks.Task) -> str | None:
    if task.worktree:
        if not FEATURES["worktrees"]:
            return f"Error: Task {task.id} requires its worktree, but worktrees are disabled"
        try:
            _registered_path(task.worktree)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            return f"Error: Task {task.id}: {exc}"
    return None


def _bound_tasks(name: str) -> list[tasks.Task]:
    return [task for task in tasks._all_tasks() if task.worktree and task.worktree.casefold() == name.casefold()]


def _save_binding(task: tasks.Task, name: str | None) -> None:
    # 绑定只改 worktree 字段。负责人、依赖和任务状态继续由任务工具维护。
    task.worktree = name
    tasks.atomic_write(tasks._task_path(task.id), tasks._task_json(task) + "\n")


def _log_event(event_type: str, path: Path, task_id: str = "") -> str:
    event = {"type": event_type, "worktree": path.name, "task_id": task_id, "ts": time()}
    log = path.parent / "events.jsonl"
    try:
        if log.resolve() != log:
            raise ValueError(f"Unexpected worktree log path: {log}")
        with log.open("a", encoding="utf-8", newline="\n") as output:
            output.write(json.dumps(event, ensure_ascii=False) + "\n")
    except (OSError, ValueError) as exc:
        return f"\nWarning: Could not record worktree event: {exc}"
    return ""


def create_worktree(name: str, task_id: str = "") -> str:
    try:
        path = worktree_path(name)
        # 与任务认领共用锁，避免队友在 Git 目录建好、任务绑定还没保存时插进来。
        with tasks._task_lock():
            if path.exists() or _bound_tasks(name):
                return f"Error: Worktree name is already in use: {name}"
            task = tasks._load_task(task_id) if task_id else None
            if task is not None and (task.status != "pending" or task.owner or task.worktree):
                return f"Error: Task {task_id} must be pending, unowned and unbound"
            path.parent.mkdir(parents=True, exist_ok=True)
            _git("worktree", "add", "-b", f"wt/{name}", "--", str(path), "HEAD")
            if task is not None:
                try:
                    _save_binding(task, name)
                except (OSError, ValueError) as exc:
                    # 绑定失败时尝试撤销刚创建的空 worktree，保留任何 Git 清理错误便于恢复。
                    try:
                        _git("worktree", "remove", "--", str(path))
                        _git("branch", "-d", "--", f"wt/{name}")
                    except (OSError, ValueError, subprocess.TimeoutExpired) as rollback:
                        return f"Error: Could not bind task: {exc}. Rollback failed: {rollback}"
                    return f"Error: Could not bind task: {exc}"
            return f"Worktree '{name}' created at {path}" + _log_event("create", path, task_id)
    except (OSError, TypeError, ValueError, subprocess.TimeoutExpired) as exc:
        return f"Error: {exc}"


def keep_worktree(name: str) -> str:
    try:
        with tasks._task_lock():
            path = _registered_path(name)
            bound = _bound_tasks(name)
            return f"Worktree '{name}' kept for review (branch: wt/{name})" + _log_event(
                "keep", path, bound[0].id if bound else "",
            )
    except (OSError, TypeError, ValueError, subprocess.TimeoutExpired) as exc:
        return f"Error: {exc}"


def remove_worktree(name: str, discard_changes: bool = False) -> str:
    if type(discard_changes) is not bool:
        return "Error: discard_changes must be a boolean"
    try:
        with tasks._task_lock():
            path = _registered_path(name)
            bound = _bound_tasks(name)
            if any(task.status == "in_progress" for task in bound):
                return f"Error: Worktree '{name}' is bound to an in-progress task"
            if not discard_changes:
                dirty = _git("status", "--porcelain", "--untracked-files=all", "--ignored=matching", cwd=path)
                commits = _git("rev-list", "--count", f"HEAD..refs/heads/wt/{name}").strip()
                if dirty or commits != "0":
                    return "Error: Worktree has local changes or commits outside HEAD. Keep it or explicitly discard them."
            flags = ["--force"] if discard_changes else []
            _git("worktree", "remove", *flags, "--", str(path))
            note = _log_event("remove", path, bound[0].id if bound else "")
            try:
                for task in bound:
                    _save_binding(task, None)
                # 默认路径已确认没有 HEAD 不包含的提交，因此也可删除未配置上游的分支。
                _git("branch", "-D", "--", f"wt/{name}")
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                return f"Worktree '{name}' removed. Cleanup incomplete: {exc}{note}"
            return f"Worktree '{name}' removed.{note}"
    except (OSError, TypeError, ValueError, subprocess.TimeoutExpired) as exc:
        return f"Error: {exc}"


WORKTREE_TOOLS = [
    {
        "name": "create_worktree",
        "description": "Create an isolated Git worktree at HEAD and optionally bind it to a ready-to-assign task.",
        "input_schema": {
            "type": "object", "properties": {"name": {"type": "string"}, "task_id": tasks.TASK_ID_SCHEMA},
            "required": ["name"],
        },
    },
    {
        "name": "remove_worktree",
        "description": "Remove a worktree and its branch. Refuses changes or unmerged commits unless explicitly discarded.",
        "input_schema": {
            "type": "object", "properties": {"name": {"type": "string"}, "discard_changes": {"type": "boolean"}},
            "required": ["name"],
        },
    },
    {
        "name": "keep_worktree",
        "description": "Keep the worktree and branch for review and record that decision.",
        "input_schema": {
            "type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"],
        },
    },
]
WORKTREE_HANDLERS = {
    "create_worktree": create_worktree,
    "remove_worktree": remove_worktree,
    "keep_worktree": keep_worktree,
}
