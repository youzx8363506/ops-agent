from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .checks import CheckRunner
from .config import ConfigError, ConfigManager
from .engine import MonitorEngine
from .incidents import IncidentManager
from .store import IncidentStore
from .web import DashboardServer


def configure_logging(config: ConfigManager) -> logging.Logger:
    snapshot = config.snapshot()
    agent = snapshot.get("agent", {})
    logger = logging.getLogger("ops_agent")
    logger.setLevel(getattr(logging, str(agent.get("log_level", "INFO")).upper(), logging.INFO))
    logger.handlers.clear()
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(threadName)s %(message)s")
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    logger.addHandler(console)
    log_path = config.resolve_path(str(agent.get("log_file", "./logs/agent.log")))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    return logger


class OpsAgent:
    def __init__(self, config_path: str | Path):
        self.config = ConfigManager(config_path)
        self.logger = configure_logging(self.config)
        snapshot = self.config.snapshot()
        data_dir = self.config.resolve_path(str(snapshot["agent"].get("data_dir", "./data")))
        self.store = IncidentStore(data_dir / "incidents.jsonl")
        self.incidents = IncidentManager(self.store, self.config.snapshot, self.logger)
        self.engine = MonitorEngine(
            CheckRunner(self.config.base_dir),
            self.incidents,
            self.config.snapshot,
            self.logger,
        )
        self.dashboard = DashboardServer(self.config, self.engine, self.status, self.logger)
        self._stop = threading.Event()
        self._closed = False
        self._watcher: threading.Thread | None = None

    def status(self) -> dict[str, Any]:
        snapshot = self.config.snapshot()
        llm = snapshot.get("llm", {})
        return {
            "agent_name": snapshot.get("agent", {}).get("name", "ops-agent"),
            "config": self.config.metadata(),
            "checks": self.engine.results(),
            "incidents": self.store.latest(50),
            "llm_enabled": bool(llm.get("enabled", False)),
        }

    def start(self) -> None:
        self.engine.start()
        self.dashboard.start()
        self._watcher = threading.Thread(target=self._watch_config, name="config-watcher", daemon=True)
        self._watcher.start()
        host, port = self.dashboard.address
        self.logger.info("运维监控 Agent 已启动：http://%s:%s", host, port)

    def _watch_config(self) -> None:
        while not self._stop.is_set():
            interval = float(self.config.snapshot().get("agent", {}).get("config_reload_seconds", 2))
            if self._stop.wait(max(0.5, interval)):
                return
            try:
                if self.config.reload_if_changed():
                    self.logger.info("检测到配置文件变化，已热加载")
                    self.engine.force_run()
            except ConfigError as exc:
                self.logger.error("配置热加载失败，继续使用上一份有效配置：%s", exc)

    def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        self.dashboard.stop()
        self.engine.stop()
        if self._watcher:
            self._watcher.join(timeout=3)
        self.logger.info("运维监控 Agent 已停止")


def main() -> None:
    parser = argparse.ArgumentParser(description="轻量级运维监控 Agent")
    parser.add_argument("--config", default="config.json", help="JSON 配置文件路径")
    args = parser.parse_args()
    try:
        agent = OpsAgent(args.config)
    except ConfigError as exc:
        print(f"配置加载失败：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    def request_stop(*_: Any) -> None:
        agent._stop.set()

    signal.signal(signal.SIGINT, request_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, request_stop)
    agent.start()
    try:
        while not agent._stop.wait(0.5):
            pass
    finally:
        agent.stop()
