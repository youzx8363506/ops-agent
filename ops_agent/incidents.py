from __future__ import annotations

import itertools
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .llm import LlmAnalyzer
from .models import CheckResult, Incident, SEVERITY_ORDER
from .notifiers import DingTalkNotifier, WeComNotifier
from .security import redact
from .store import IncidentStore


class IncidentManager:
    def __init__(
        self,
        store: IncidentStore,
        config_getter: Callable[[], dict[str, Any]],
        logger: logging.Logger,
    ):
        self.store = store
        self.config_getter = config_getter
        self.logger = logger
        self.analyzer = LlmAnalyzer()
        self.dingtalk = DingTalkNotifier()
        self.wecom = WeComNotifier()
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="llm-analysis")
        self._lock = threading.RLock()
        self._last_status: dict[str, str] = {}
        self._last_emitted: dict[str, float] = {}
        self._counter = itertools.count(1)

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def handle(self, result: CheckResult) -> None:
        with self._lock:
            previous = self._last_status.get(result.check_id)
            now = time.monotonic()
            config = self.config_getter()
            incident_config = config.get("incidents", {})
            repeat_after = float(incident_config.get("repeat_after_seconds", 300))

            if result.transient:
                if result.healthy:
                    return
                last = self._last_emitted.get(result.check_id, 0)
                if now - last < repeat_after:
                    return
                self._last_emitted[result.check_id] = now
                self._emit(result, "firing", config)
                return

            self._last_status[result.check_id] = result.status
            if result.healthy:
                if previous and previous != "healthy" and incident_config.get("notify_recovery", True):
                    self._emit(result, "recovered", config)
                return

            last = self._last_emitted.get(result.check_id, 0)
            if previous in (None, "healthy") or now - last >= repeat_after:
                self._last_emitted[result.check_id] = now
                self._emit(result, "firing", config)

    def _emit(self, result: CheckResult, state: str, config: dict[str, Any]) -> None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        incident_id = f"INC-{stamp}-{next(self._counter):04d}"
        maximum = int(config.get("incidents", {}).get("max_detail_characters", 12000))
        details = redact(result.details)
        rendered = str(details)
        if len(rendered) > maximum:
            details = {"truncated": True, "content": rendered[:maximum]}
        incident = Incident(
            incident_id=incident_id,
            check_id=result.check_id,
            check_name=result.name,
            check_type=result.check_type,
            state=state,
            severity="info" if state == "recovered" else result.severity,
            summary=result.summary,
            details=details,
        )
        item = self.store.add(incident)
        level = logging.INFO if state == "recovered" else logging.ERROR
        self.logger.log(level, "%s %s %s", incident_id, state, result.summary)

        notifications = config.get("notifications", {})
        for notifier, notify_config in (
            (self.dingtalk, notifications.get("dingtalk", {})),
            (self.wecom, notifications.get("wecom", {})),
        ):
            if state != "recovered" or notify_config.get("send_recovery", True):
                self._executor.submit(self._notify, notifier, item, notify_config, None)

        if state != "firing":
            return
        llm_config = config.get("llm", {})
        minimum = str(llm_config.get("minimum_severity", "warning"))
        if SEVERITY_ORDER.get(result.severity, 1) < SEVERITY_ORDER.get(minimum, 1):
            return
        self.store.set_analysis(incident_id, {"status": "pending"})
        self._executor.submit(self._analyze, incident_id, item, llm_config)

    def _analyze(self, incident_id: str, item: dict[str, Any], llm_config: dict[str, Any]) -> None:
        analysis = self.analyzer.analyze(item, llm_config)
        self.store.set_analysis(incident_id, analysis)
        config = self.config_getter()
        notifications = config.get("notifications", {})
        for notifier, notify_config in (
            (self.dingtalk, notifications.get("dingtalk", {})),
            (self.wecom, notifications.get("wecom", {})),
        ):
            if notify_config.get("send_analysis_followup", True):
                self._notify(notifier, item, notify_config, analysis)

    def _notify(
        self,
        notifier: Any,
        item: dict[str, Any],
        config: dict[str, Any],
        analysis: dict[str, Any] | None,
    ) -> None:
        outcome = notifier.send(item, config, analysis=analysis)
        if outcome.get("status") == "failed":
            self.logger.error("%s", outcome.get("error"))
