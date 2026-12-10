# 本模块的四个工具分别负责读取文件、整份写入、局部替换和按路径通配符列出文件。
from contextlib import contextmanager
from contextvars import ContextVar
from glob import iglob
from pathlib import Path

from ..settings import WORKSPACE


# cwd 是运行命令时所在的目录。从项目根目录运行 main.py 时，这里就是项目目录。
WORKDIR = WORKSPACE
_tool_workspace: ContextVar[Path | None] = ContextVar("tool_workspace", default=None)


@contextmanager
def use_tool_workspace(workspace: Path | None):
    # 让当前工具和权限检查用同一个目录。退出后恢复原值，其他线程的目录不受影响。
    token = _tool_workspace.set(workspace)
    try:
        yield
    finally:
        _tool_workspace.reset(token)

# 这几份字典会通过 TOOLS 发给模型。properties 列出可传参数，required 指出必须传哪些。
# 例如 read_file 必须有 path，limit 可省略，省略时 run_read 使用默认值 None。
READ_TOOL = {
    "name": "read_file",
    "description": "Read a text file in the workspace.",
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1},
        },
        "required": ["path"],
    },
}

# write_file 需要整份文件内容，适用于新建文件或用一段文字覆盖原文件。
WRITE_TOOL = {
    "name": "write_file",
    "description": "Create or overwrite a UTF-8 text file in the workspace.",
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
        },
        "required": ["path", "content"],
    },
}

# edit_file 需要原文和替换文本。原文必须非空，替换文本可以为空串来删除匹配内容。
EDIT_TOOL = {
    "name": "edit_file",
    "description": "Replace the first exact text match in a UTF-8 file.",
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "old_text": {"type": "string", "minLength": 1},
            "new_text": {"type": "string"},
        },
        "required": ["path", "old_text", "new_text"],
    },
}

# glob 用通配符匹配路径，例如 **/*.py 会搜索各级目录下的 Python 文件。
GLOB_TOOL = {
    "name": "glob",
    "description": "Find files by workspace-relative pattern. Use **/*.py to search recursively for Python files.",
    "input_schema": {
        "type": "object",
        "properties": {"pattern": {"type": "string"}},
        "required": ["pattern"],
    },
}


def safe_path(path: str) -> Path:
    # Path 对象用 / 拼接路径，例如 WORKDIR / "notes.txt"。
    # resolve() 得到解析后的绝对路径，随后用 is_relative_to() 判断它是否位于工作目录内。
    workspace = _tool_workspace.get()
    if workspace is None:
        workspace = WORKDIR
    elif not workspace.is_dir() or workspace.resolve() != workspace:
        raise ValueError(f"Worktree directory is missing or has moved: {workspace}")
    file_path = (workspace / path).resolve()
    if not file_path.is_relative_to(workspace):
        raise ValueError(f"Path escapes workspace: {path}")
    return file_path


def run_read(path: str, limit: int | None = None) -> str:
    try:
        file_path = safe_path(path)
        # 同时检查传入和解析后的文件名，在读取内容前阻止访问 .env。
        names = (Path(path).name, file_path.name)
        # 比较文件名时统一大小写，并去掉 Windows 路径可能带的冒号后缀、结尾空格和句点。
        if any(name.split(":", 1)[0].rstrip(" .").casefold() == ".env" for name in names):
            return "Error: Reading .env files is blocked"
        # read_text 先读完整文件，splitlines 再把文本拆成不带换行符的行列表。
        lines = file_path.read_text(encoding="utf-8").splitlines()
        # limit=3 时，[:3] 取前 3 行。最后用统一的换行符 \n 把各行接回一个字符串。
        if limit is not None:
            lines = lines[:limit]
        return "\n".join(lines)
    except (OSError, ValueError) as exc:
        # 文件不存在、路径不合法或解码失败等情况，让模型收到错误文字作为工具结果。
        return f"Error: {exc}"


def run_write(path: str, content: str) -> str:
    try:
        file_path = safe_path(path)
        # UTF-8 下一个汉字可能占多个字节，先编码再用实际写入的字节数报告结果。
        data = content.encode("utf-8")
        # parents=True 会补建缺失的父目录。write_bytes 会新建文件或写入完整内容覆盖它。
        file_path.parent.mkdir(parents=True, exist_ok=True)
        written = file_path.write_bytes(data)
        return f"Wrote {written} bytes to {path}"
    except (OSError, ValueError) as exc:
        return f"Error: {exc}"


def run_edit(path: str, old_text: str, new_text: str) -> str:
    # 空字符串没有可定位的原文，提前返回错误。
    if not old_text:
        return "Error: old_text must not be empty"
    try:
        file_path = safe_path(path)
        # 按字节读取后自行用 UTF-8 解码，这样能看到文件原本的换行形式。
        text = file_path.read_bytes().decode("utf-8")
        if "\r\n" in text and text.count("\r\n") == text.count("\n"):
            # LF 是 \n，CRLF 是 \r\n。两类计数相等说明文件中的每个 \n 前面都有 \r。
            # read_file 返回 LF，因此这里先统一成 LF，再把原文和替换文本都转成 CRLF 后匹配。
            old_text = old_text.replace("\r\n", "\n").replace("\n", "\r\n")
            new_text = new_text.replace("\r\n", "\n").replace("\n", "\r\n")
        if old_text not in text:
            return f"Error: text not found in {path}"
        # replace 的第三个参数 1 表示只替换第一次匹配。
        updated = text.replace(old_text, new_text, 1)
        file_path.write_bytes(updated.encode("utf-8"))
        return f"Edited {path}"
    except (OSError, ValueError) as exc:
        return f"Error: {exc}"


def run_glob(pattern: str) -> str:
    try:
        pattern_path = Path(pattern)
        # anchor 表示路径开头的根或盘符，parts 是按目录拆开的片段。
        # 只接受相对工作目录的模式，遇到盘符、根目录或上一级目录 .. 都会返回错误。
        if pattern_path.anchor or ".." in pattern_path.parts:
            return "Error: glob requires a workspace-relative pattern without '..'"

        matches = set()  # 集合用来去重，最后再排序。
        # recursive=True 让 ** 匹配任意深度的目录。普通通配符会跳过 .venv 这类点目录。
        for match in iglob(pattern, root_dir=WORKDIR, recursive=True):
            candidate = WORKDIR / match
            # 只收集解析后还在工作目录里的文件。as_posix() 让 Windows 下也用 / 显示路径。
            if candidate.resolve().is_relative_to(WORKDIR) and candidate.is_file():
                matches.add(Path(match).as_posix())
        return "\n".join(sorted(matches)) if matches else "(no matches)"
    except (OSError, ValueError) as exc:
        return f"Error: {exc}"
