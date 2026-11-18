from __future__ import annotations

import re
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import psutil

from .models import CheckResult


class CheckRunner:
    """Runs small, dependency-light checks suitable for a Windows service."""

    def __init__(self, base_dir: Path):
        self.base_dir = base_dir
        self._log_offsets: dict[str, int] = {}
        self._log_initialized: set[str] = set()

    def run(self, check: dict[str, Any]) -> CheckResult:
        handlers = {
            "http": self._http,
            "tcp": self._tcp,
            "process": self._process,
            "log": self._log,
            "system": self._system,
        }
        try:
            return handlers[check["type"]](check)
        except Exception as exc:  # A broken check must never stop the agent.
            return self._result(
                check,
                "critical",
                f"检查执行失败：{type(exc).__name__}: {exc}",
                {"exception_type": type(exc).__name__},
            )

    def _result(
        self,
        check: dict[str, Any],
        status: str,
        summary: str,
        details: dict[str, Any] | None = None,
        *,
        transient: bool = False,
    ) -> CheckResult:
        return CheckResult(
            check_id=check["id"],
            name=check.get("name", check["id"]),
            check_type=check["type"],
            status=status,
            summary=summary,
            details=details or {},
            severity=check.get("severity", "warning"),
            transient=transient,
        )

    def _http(self, check: dict[str, Any]) -> CheckResult:
        url = str(check["url"])
        method = str(check.get("method", "GET")).upper()
        timeout = float(check.get("timeout_seconds", 5))
        request = urllib.request.Request(
            url,
            method=method,
            headers={"User-Agent": "ops-monitor-agent/0.1"},
        )
        started = time.monotonic()
        status_code = 0
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status_code = response.status
        except urllib.error.HTTPError as exc:
            status_code = exc.code
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            elapsed = round((time.monotonic() - started) * 1000, 1)
            return self._result(
                check,
                check.get("severity", "critical"),
                f"HTTP 请求失败：{exc}",
                {"url": url, "elapsed_ms": elapsed},
            )

        elapsed = round((time.monotonic() - started) * 1000, 1)
        expected = check.get("expected_status", [200, 399])
        minimum, maximum = int(expected[0]), int(expected[-1])
        details = {"url": url, "status_code": status_code, "elapsed_ms": elapsed}
        if minimum <= status_code <= maximum:
            return self._result(check, "healthy", f"HTTP {status_code}，耗时 {elapsed} ms", details)
        return self._result(
            check,
            check.get("severity", "critical"),
            f"HTTP 状态码异常：{status_code}",
            details,
        )

    def _tcp(self, check: dict[str, Any]) -> CheckResult:
        host = str(check["host"])
        port = int(check["port"])
        timeout = float(check.get("timeout_seconds", 3))
        started = time.monotonic()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                pass
        except OSError as exc:
            return self._result(
                check,
                check.get("severity", "critical"),
                f"TCP 连接失败：{host}:{port}，{exc}",
                {"host": host, "port": port},
            )
        elapsed = round((time.monotonic() - started) * 1000, 1)
        return self._result(
            check,
            "healthy",
            f"TCP 端口可连接，耗时 {elapsed} ms",
            {"host": host, "port": port, "elapsed_ms": elapsed},
        )

    def _process(self, check: dict[str, Any]) -> CheckResult:
        name_filter = str(check.get("name_contains", "")).lower()
        cmd_filter = str(check.get("cmdline_contains", "")).lower()
        matches: list[dict[str, Any]] = []
        for process in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                name = process.info.get("name") or ""
                cmdline = " ".join(process.info.get("cmdline") or [])
                if name_filter and name_filter not in name.lower():
                    continue
                if cmd_filter and cmd_filter not in cmdline.lower():
                    continue
                matches.append({"pid": process.info["pid"], "name": name, "cmdline": cmdline[:500]})
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        minimum = int(check.get("minimum_count", 1))
        details = {"count": len(matches), "processes": matches[:10]}
        if len(matches) >= minimum:
            return self._result(check, "healthy", f"找到 {len(matches)} 个匹配进程", details)
        return self._result(
            check,
            check.get("severity", "critical"),
            f"匹配进程数量不足：{len(matches)}/{minimum}",
            details,
        )

    def _resolve(self, value: str) -> Path:
        path = Path(value).expanduser()
        return path.resolve() if path.is_absolute() else (self.base_dir / path).resolve()

    def _log(self, check: dict[str, Any]) -> CheckResult:
        check_id = check["id"]
        path = self._resolve(str(check["path"]))
        if not path.exists():
            return self._result(
                check,
                check.get("severity", "warning"),
                f"日志文件不存在：{path}",
                {"path": str(path)},
            )

        size = path.stat().st_size
        if check_id not in self._log_initialized:
            self._log_initialized.add(check_id)
            self._log_offsets[check_id] = size if check.get("start_at_end", True) else 0
        offset = self._log_offsets.get(check_id, 0)
        if size < offset:  # Rotation or truncation.
            offset = 0

        max_bytes = int(check.get("maximum_read_bytes", 1024 * 1024))
        with path.open("rb") as stream:
            stream.seek(offset)
            payload = stream.read(max_bytes)
            self._log_offsets[check_id] = stream.tell()
        if not payload:
            return self._result(
                check,
                "healthy",
                "没有新的错误日志",
                {"path": str(path)},
                transient=True,
            )

        text = payload.decode(str(check.get("encoding", "utf-8")), errors="replace")
        include = [re.compile(item) for item in check.get("patterns", [])]
        exclude = [re.compile(item) for item in check.get("exclude_patterns", [])]
        maximum = int(check.get("maximum_matches", 20))
        matches = [
            line[:2000]
            for line in text.splitlines()
            if any(pattern.search(line) for pattern in include)
            and not any(pattern.search(line) for pattern in exclude)
        ][:maximum]
        if not matches:
            return self._result(
                check,
                "healthy",
                "新日志中没有匹配错误",
                {"path": str(path)},
                transient=True,
            )
        return self._result(
            check,
            check.get("severity", "warning"),
            f"发现 {len(matches)} 条匹配日志",
            {"path": str(path), "matches": matches},
            transient=True,
        )

    def _system(self, check: dict[str, Any]) -> CheckResult:
        disk_path = self._resolve(str(check.get("disk_path", ".")))
        cpu = psutil.cpu_percent(interval=0.2)
        memory = psutil.virtual_memory().percent
        disk = psutil.disk_usage(str(disk_path)).percent
        values = {"cpu_percent": cpu, "memory_percent": memory, "disk_percent": disk}
        exceeded = []
        for key, value in values.items():
            threshold = float(check.get(key, 90))
            if value >= threshold:
                exceeded.append(f"{key}={value}%（阈值 {threshold}%）")
        if exceeded:
            return self._result(
                check,
                check.get("severity", "warning"),
                "；".join(exceeded),
                values,
            )
        return self._result(
            check,
            "healthy",
            f"CPU {cpu}% / 内存 {memory}% / 磁盘 {disk}%",
            values,
        )
