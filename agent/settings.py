"""Load project settings without initializing the model client."""

import os
from pathlib import Path, PureWindowsPath

import yaml


PROJECT_DIR = Path(__file__).resolve().parent.parent
WORKSPACE = Path.cwd().resolve()
DEFAULT_CONFIG = PROJECT_DIR / "config.yaml"

# 默认值由 YAML 提供，字段和类型独立校验。直接编辑默认文件时也能报告拼写和类型错误。
_FIELD_GROUPS = {
    str: {
        "model": "id fallback_id base_url",
        "logging": "level",
        "paths": "logs memory tasks worktrees mailboxes scheduled_tasks skills transcripts tool_results",
        "prompts": "main subagent",
    },
    int: {
        "model": "main_max_tokens escalated_max_tokens subagent_max_tokens teammate_max_tokens summary_max_tokens",
        "recovery": "max_retries base_delay_ms max_delay_ms max_continuations overloads_before_fallback",
        "compaction": "token_threshold tool_result_budget_bytes tool_result_preview_chars max_messages "
                      "keep_recent_tool_results old_tool_result_max_chars max_summary_failures "
                      "reactive_keep_tail_messages reactive_source_max_chars",
        "memory": "max_relevant_entries max_extracted_entries consolidate_threshold max_body_chars "
                  "recent_dialogue_messages recent_dialogue_max_chars latest_user_max_chars "
                  "selection_max_tokens extraction_max_tokens consolidation_max_tokens",
        "shell": "output_max_chars background_preview_chars",
        "subagent": "max_rounds",
        "team": "max_rounds",
        "cli": "todo_reminder_rounds",
        "logging": "tool_preview_chars large_output_warning_chars",
    },
    float: {
        "shell": "foreground_timeout_seconds background_timeout_seconds git_timeout_seconds",
        "team": "idle_poll_seconds idle_timeout_seconds",
        "scheduler": "poll_seconds",
        "cli": "poll_seconds",
    },
    bool: {"features": "background compaction memory scheduler team skills todos tasks worktrees mcp"},
    list: {
        "shell": "background_keywords",
        "tools": "main_disabled subagent_disabled teammate_disabled",
        "hooks": "enabled",
        "mcp": "enabled_servers",
    },
}
_SCHEMA: dict[str, dict[str, type]] = {}
for field_type, sections in _FIELD_GROUPS.items():
    for section, fields in sections.items():
        _SCHEMA.setdefault(section, {}).update(dict.fromkeys(fields.split(), field_type))


class _SettingsLoader(yaml.SafeLoader):
    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        seen = set()
        for key, _ in node.value:
            if isinstance(key, yaml.ScalarNode):
                if key.value in seen:
                    raise yaml.constructor.ConstructorError(
                        "while loading settings", node.start_mark, f"duplicate key: {key.value}", key.start_mark,
                    )
                seen.add(key.value)
        return super().construct_mapping(node, deep=deep)


def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=_SettingsLoader)
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"Invalid configuration file {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a YAML mapping")
    return data


def _merge(defaults: dict, overrides: dict, schema: dict, prefix: str = "") -> dict:
    merged = defaults.copy()
    for name, value in overrides.items():
        key = f"{prefix}{name}"
        if name not in schema:
            raise ValueError(f"Unknown configuration field: {key}")
        if isinstance(schema[name], dict):
            if not isinstance(value, dict):
                raise ValueError(f"{key}: expected a mapping")
            value = _merge(defaults.get(name, {}), value, schema[name], f"{key}.")
        merged[name] = value
    return merged


def _validate_values(settings: dict, schema: dict, prefix: str = "") -> None:
    for name, expected in schema.items():
        key = f"{prefix}{name}"
        if name not in settings:
            raise ValueError(f"Missing configuration field: {key}")
        value = settings[name]
        if isinstance(expected, dict):
            _validate_values(value, expected, f"{key}.")
        elif expected in (int, float):
            if expected is float:
                valid = type(value) in (int, float) and 0 < value < float("inf")
            else:
                minimum = 0 if key in {"recovery.max_retries", "recovery.max_continuations"} else 1
                valid = type(value) is int and value >= minimum
            if not valid:
                raise ValueError(f"{key}: invalid numeric value {value!r}")
        elif expected is list:
            if not isinstance(value, list) or any(
                not isinstance(item, str) or not item or item.strip() != item for item in value
            ) or len(set(value)) != len(value):
                raise ValueError(f"{key}: expected a list of distinct non-empty names")
        elif type(value) is not expected:
            raise ValueError(f"{key}: expected {expected.__name__}")


def _validate_relative_path(value: str, key: str) -> None:
    path = Path(value)
    windows = PureWindowsPath(value)
    if not path.parts or path.anchor or windows.anchor or ".." in windows.parts or ":" in value or "\x00" in value:
        raise ValueError(f"{key}: expected a relative path inside its base directory")


def load_settings(override_path: Path | None = None) -> dict:
    settings = _merge({}, _read_yaml(DEFAULT_CONFIG), _SCHEMA)
    if override_path is not None:
        settings = _merge(settings, _read_yaml(override_path), _SCHEMA)
    _validate_values(settings, _SCHEMA)
    for section in ("paths", "prompts"):
        for name, value in settings[section].items():
            _validate_relative_path(value, f"{section}.{name}")
    scheduled_tasks = Path(settings["paths"]["scheduled_tasks"])
    if scheduled_tasks == scheduled_tasks.with_suffix(".lock"):
        raise ValueError("paths.scheduled_tasks: data file must differ from its .lock file")
    if settings["logging"]["level"] not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
        raise ValueError("logging.level: expected DEBUG, INFO, WARNING, ERROR or CRITICAL")
    if settings["model"]["escalated_max_tokens"] < settings["model"]["main_max_tokens"]:
        raise ValueError("model.escalated_max_tokens: must be at least model.main_max_tokens")
    if settings["recovery"]["max_delay_ms"] < settings["recovery"]["base_delay_ms"]:
        raise ValueError("recovery.max_delay_ms: must be at least recovery.base_delay_ms")
    if settings["compaction"]["max_messages"] < 4:
        raise ValueError("compaction.max_messages: must be at least 4")
    if settings["scheduler"]["poll_seconds"] >= 60:
        raise ValueError("scheduler.poll_seconds: must be below the one-minute cron resolution")
    return settings


def validate_names(key: str, names, available) -> None:
    unknown = sorted(set(names).difference(available))
    if unknown:
        raise ValueError(f"{key}: unknown name(s): {', '.join(unknown)}")


def select_tools(tools: list[dict], role: str) -> list[dict]:
    key = f"{role}_disabled"
    disabled = set(SETTINGS["tools"][key])
    validate_names(f"tools.{key}", disabled, (tool["name"] for tool in tools))
    return [tool for tool in tools if tool["name"] not in disabled]


def read_prompt(name: str, **fields: str) -> str:
    path = PROJECT_DIR / SETTINGS["prompts"][name]
    try:
        text = path.read_text(encoding="utf-8-sig").strip()
        if not text:
            raise ValueError("empty template")
        return text.format(**fields) if fields else text
    except (OSError, UnicodeError, KeyError, IndexError, ValueError) as exc:
        raise ValueError(f"prompts.{name}: {path}: {exc}") from exc


override = os.getenv("M_AGENT_CONFIG")
SETTINGS = load_settings(Path(override) if override else None)
FEATURES = SETTINGS["features"]
