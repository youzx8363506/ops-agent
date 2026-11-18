from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from .checks import CheckRunner
from .incidents import IncidentManager


class MonitorEngine:
    def __init__(
        self,
        runner: CheckRunner,
        incidents: IncidentManager,
        config_getter: Callable[[], dict[str, Any]],
        logger: logging.Logger,
    ):
        self.runner = runner
        self.incidents = incidents
        self.config_getter = config_getter
        self.logger = logger
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._force_all = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._results: dict[str, dict[str, Any]] = {}
        self._next_run: dict[str, float] = {}

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="monitor-engine", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)
        self.incidents.close()

    def force_run(self) -> None:
        self._force_all.set()
        self._wake.set()

    def results(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted((dict(value) for value in self._results.values()), key=lambda item: item["name"])

    def _loop(self) -> None:
        while not self._stop.is_set():
            config = self.config_getter()
            force = self._force_all.is_set()
            self._force_all.clear()
            now = time.monotonic()
            enabled_ids: set[str] = set()

            for check in config.get("checks", []):
                check_id = check["id"]
                if not check.get("enabled", True):
                    continue
                enabled_ids.add(check_id)
                due = self._next_run.get(check_id, 0)
                if not force and now < due:
                    continue
                result = self.runner.run(check)
                with self._lock:
                    self._results[check_id] = result.to_dict()
                self.incidents.handle(result)
                interval = float(check.get("interval_seconds", 10))
                self._next_run[check_id] = time.monotonic() + interval

            for removed in set(self._next_run) - enabled_ids:
                self._next_run.pop(removed, None)
                with self._lock:
                    self._results.pop(removed, None)

            poll = float(config.get("agent", {}).get("poll_interval_seconds", 1))
            self._wake.wait(max(0.1, poll))
            self._wake.clear()
