from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


SEVERITY_ORDER = {"info": 0, "warning": 1, "critical": 2}


def utc_now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


@dataclass(slots=True)
class CheckResult:
    check_id: str
    name: str
    check_type: str
    status: str
    summary: str
    details: dict[str, Any] = field(default_factory=dict)
    severity: str = "warning"
    observed_at: str = field(default_factory=utc_now)
    transient: bool = False

    @property
    def healthy(self) -> bool:
        return self.status == "healthy"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class Incident:
    incident_id: str
    check_id: str
    check_name: str
    check_type: str
    state: str
    severity: str
    summary: str
    details: dict[str, Any]
    created_at: str = field(default_factory=utc_now)
    analysis: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
