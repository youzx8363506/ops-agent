from __future__ import annotations

import copy
import json
import os
import threading
import time
from pathlib import Path
from typing import Any


SUPPORTED_CHECKS = {"http", "tcp", "process", "log", "system"}
SUPPORTED_SEVERITIES = {"info", "warning", "critical"}


class ConfigError(ValueError):
    pass


def validate_config(config: dict[str, Any]) -> None:
    if not isinstance(config, dict):
        raise ConfigError("配置根节点必须是 JSON 对象")

    agent = config.get("agent")
    dashboard = config.get("dashboard")
    checks = config.get("checks")
    if not isinstance(agent, dict):
        raise ConfigError("缺少 agent 配置")
    if not isinstance(dashboard, dict):
        raise ConfigError("缺少 dashboard 配置")
    if not isinstance(checks, list):
        raise ConfigError("checks 必须是数组")

    port = dashboard.get("port")
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ConfigError("dashboard.port 必须是 1-65535 的整数")

    ids: set[str] = set()
    for index, check in enumerate(checks):
        label = f"checks[{index}]"
        if not isinstance(check, dict):
            raise ConfigError(f"{label} 必须是对象")
        check_id = check.get("id")
        if not isinstance(check_id, str) or not check_id.strip():
            raise ConfigError(f"{label}.id 不能为空")
        if check_id in ids:
            raise ConfigError(f"检查项 id 重复：{check_id}")
        ids.add(check_id)

        check_type = check.get("type")
        if check_type not in SUPPORTED_CHECKS:
            raise ConfigError(f"{check_id} 使用了不支持的类型：{check_type}")
        interval = check.get("interval_seconds", 10)
        if not isinstance(interval, (int, float)) or interval <= 0:
            raise ConfigError(f"{check_id}.interval_seconds 必须大于 0")
        severity = check.get("severity", "warning")
        if severity not in SUPPORTED_SEVERITIES:
            raise ConfigError(f"{check_id}.severity 无效：{severity}")

        required = {
            "http": ("url",),
            "tcp": ("host", "port"),
            "process": (),
            "log": ("path", "patterns"),
            "system": (),
        }[check_type]
        for key in required:
            if key not in check:
                raise ConfigError(f"{check_id} 缺少字段：{key}")
        if check_type == "process" and not (
            check.get("name_contains") or check.get("cmdline_contains")
        ):
            raise ConfigError(f"{check_id} 至少需要 name_contains 或 cmdline_contains")


class ConfigManager:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self.base_dir = self.path.parent
        self._lock = threading.RLock()
        self._config: dict[str, Any] = {}
        self._mtime_ns = 0
        self._loaded_at = ""
        self._last_error: str | None = None
        self.load()

    def load(self) -> dict[str, Any]:
        try:
            raw = self.path.read_text(encoding="utf-8")
            config = json.loads(raw)
            validate_config(config)
            mtime_ns = self.path.stat().st_mtime_ns
        except (OSError, json.JSONDecodeError, ConfigError) as exc:
            with self._lock:
                self._last_error = str(exc)
            raise ConfigError(str(exc)) from exc

        with self._lock:
            self._config = config
            self._mtime_ns = mtime_ns
            self._loaded_at = time.strftime("%Y-%m-%d %H:%M:%S")
            self._last_error = None
            return copy.deepcopy(self._config)

    def reload_if_changed(self) -> bool:
        try:
            mtime_ns = self.path.stat().st_mtime_ns
        except OSError as exc:
            with self._lock:
                self._last_error = str(exc)
            return False
        with self._lock:
            unchanged = mtime_ns == self._mtime_ns
        if unchanged:
            return False
        self.load()
        return True

    def save_and_reload(self, config: dict[str, Any]) -> dict[str, Any]:
        validate_config(config)
        rendered = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(rendered, encoding="utf-8")
        os.replace(temporary, self.path)
        return self.load()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._config)

    def metadata(self) -> dict[str, Any]:
        with self._lock:
            return {
                "path": str(self.path),
                "loaded_at": self._loaded_at,
                "last_error": self._last_error,
            }

    def resolve_path(self, value: str) -> Path:
        path = Path(value).expanduser()
        return path.resolve() if path.is_absolute() else (self.base_dir / path).resolve()
