from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .models import Incident


class IncidentStore:
    def __init__(self, path: Path, maximum_in_memory: int = 500):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.maximum_in_memory = maximum_in_memory
        self._lock = threading.RLock()
        self._items: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            with self.path.open("r", encoding="utf-8") as stream:
                for line in stream:
                    try:
                        record = json.loads(line)
                        item = record.get("incident", record)
                        incident_id = item.get("incident_id")
                        if incident_id:
                            if incident_id not in self._items:
                                self._order.append(incident_id)
                            self._items[incident_id] = item
                    except (json.JSONDecodeError, AttributeError):
                        continue
        except OSError:
            return
        self._trim()

    def _trim(self) -> None:
        while len(self._order) > self.maximum_in_memory:
            expired = self._order.pop(0)
            self._items.pop(expired, None)

    def _append(self, operation: str, item: dict[str, Any]) -> None:
        record = {"operation": operation, "incident": item}
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")

    def add(self, incident: Incident) -> dict[str, Any]:
        item = incident.to_dict()
        with self._lock:
            self._items[incident.incident_id] = item
            self._order.append(incident.incident_id)
            self._trim()
            self._append("created", item)
            return dict(item)

    def set_analysis(self, incident_id: str, analysis: dict[str, Any]) -> None:
        with self._lock:
            item = self._items.get(incident_id)
            if item is None:
                return
            item["analysis"] = analysis
            self._append("analysis", item)

    def latest(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            ids = list(reversed(self._order[-limit:]))
            return [dict(self._items[item_id]) for item_id in ids]
