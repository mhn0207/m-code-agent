import yaml

from ..settings import FEATURES, SETTINGS
from .files import WORKDIR


SKILLS_DIR = WORKDIR / SETTINGS["paths"]["skills"]
SKILL_REGISTRY: dict[str, dict[str, str]] = {}

TOOL = {
    "name": "load_skill",
    "description": "Load the full SKILL.md for a skill listed in the system prompt. Use its registered name.",
    "input_schema": {
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
    },
}


def _parse_frontmatter(raw: str) -> tuple[dict, str]:
    # frontmatter 是文件开头两行 --- 之间的 YAML。只从这里提取目录所需的元数据。
    lines = raw.splitlines()
    if not lines or lines[0].lstrip("\ufeff").rstrip() != "---":
        return {}, raw

    for end, line in enumerate(lines[1:], start=1):
        if line.rstrip() == "---":
            try:
                meta = yaml.safe_load("\n".join(lines[1:end]))
            except yaml.YAMLError:
                meta = None
            return (meta if isinstance(meta, dict) else {}), "\n".join(lines[end + 1:])
    return {}, ""


def _scan_skills() -> None:
    for manifest in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        try:
            # 解析后仍须位于 skills/ 内，避免链接把启动扫描指向其他文件。
            path = manifest.resolve()
            if not path.is_relative_to(SKILLS_DIR) or path.name != "SKILL.md" or not path.is_file():
                continue
            raw = path.read_text(encoding="utf-8")
        except (OSError, RuntimeError, UnicodeError):
            continue

        meta, body = _parse_frontmatter(raw)
        name = meta.get("name")
        if not isinstance(name, str) or not name.strip():
            name = manifest.parent.name
        description = meta.get("description")
        if not isinstance(description, str) or not description.strip():
            description = body.lstrip("\ufeff\n\r \t").partition("\n")[0].lstrip("#").strip()

        # 目录和原文都缓存在内存中。重名时保留按目录名排序后遇到的第一个技能。
        name = name.strip()
        SKILL_REGISTRY.setdefault(name, {
            "name": name, "description": " ".join(description.split()), "content": raw,
        })


def list_skills() -> str:
    # SYSTEM 只需要名称和简介，正文仍留在注册表里。
    return "\n".join(f"- **{skill['name']}**: {skill['description']}" for skill in SKILL_REGISTRY.values())


def load_skill(name: str) -> str:
    # name 只用于字典查找。这个工具不会把模型传来的名字拼成文件路径。
    if not isinstance(name, str):
        return "Error: skill name must be a string"
    skill = SKILL_REGISTRY.get(name)
    return skill["content"] if skill else f"Skill not found: {name}"


if FEATURES["skills"] and "load_skill" not in SETTINGS["tools"]["main_disabled"]:
    _scan_skills()
