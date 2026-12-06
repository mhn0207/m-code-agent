from glob import iglob
from pathlib import Path

# 从项目根目录运行 main.py 时，这里就是项目目录。
WORKDIR = Path.cwd().resolve()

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
    # 算出真实路径，检查它是否还在项目目录里。
    file_path = (WORKDIR / path).resolve()
    if not file_path.is_relative_to(WORKDIR):
        raise ValueError(f"Path escapes workspace: {path}")
    return file_path


def run_read(path: str, limit: int | None = None) -> str:
    try:
        file_path = safe_path(path)
        # 同时检查传入和解析后的文件名，在读取内容前阻止访问 .env。
        names = (Path(path).name, file_path.name)
        if any(name.split(":", 1)[0].rstrip(" .").casefold() == ".env" for name in names):
            return "Error: Reading .env files is blocked"
        lines = file_path.read_text(encoding="utf-8").splitlines()
        # 模型传了 limit，就只返回前几行。
        if limit is not None:
            lines = lines[:limit]
        return "\n".join(lines)
    except (OSError, ValueError) as exc:
        return f"Error: {exc}"


def run_write(path: str, content: str) -> str:
    try:
        file_path = safe_path(path)
        # UTF-8 下一个汉字可能占多个字节，先编码再用实际写入的字节数报告结果。
        data = content.encode("utf-8")
        file_path.parent.mkdir(parents=True, exist_ok=True)
        written = file_path.write_bytes(data)
        return f"Wrote {written} bytes to {path}"
    except (OSError, ValueError) as exc:
        return f"Error: {exc}"


def run_edit(path: str, old_text: str, new_text: str) -> str:
    if not old_text:
        return "Error: old_text must not be empty"
    try:
        file_path = safe_path(path)
        text = file_path.read_bytes().decode("utf-8")
        if "\r\n" in text and text.count("\r\n") == text.count("\n"):
            # read_file 返回 LF。对于统一使用 CRLF 的文件，匹配词和替换内容都转成 CRLF。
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
        if pattern_path.anchor or ".." in pattern_path.parts:
            return "Error: glob requires a workspace-relative pattern without '..'"

        matches = set()
        # recursive=True 让 ** 匹配任意深度的目录。普通通配符会跳过 .venv 这类点目录。
        for match in iglob(pattern, root_dir=WORKDIR, recursive=True):
            candidate = WORKDIR / match
            if candidate.resolve().is_relative_to(WORKDIR) and candidate.is_file():
                matches.add(Path(match).as_posix())
        return "\n".join(sorted(matches)) if matches else "(no matches)"
    except (OSError, ValueError) as exc:
        return f"Error: {exc}"
