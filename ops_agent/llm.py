from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from .security import redact


SYSTEM_PROMPT = """你是生产系统故障分析助手。只能依据输入证据分析，不得虚构。
请返回一个 JSON 对象，字段为：
summary: 一句话结论；
possible_causes: 最多三个可能原因的数组；
evidence: 支持判断的关键证据数组；
recommended_actions: 按优先级排列的处理步骤数组；
confidence: low、medium 或 high；
needs_human: 布尔值。
不要建议未经人工确认的重启、删除、回滚或数据修改。"""


class LlmAnalyzer:
    def analyze(self, incident: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
        if not config.get("enabled", False):
            return {"status": "disabled", "summary": "大模型分析未启用"}

        key_name = str(config.get("api_key_env", "LLM_API_KEY"))
        api_key = os.environ.get(key_name)
        if not api_key:
            return {"status": "unavailable", "error": f"环境变量 {key_name} 未设置"}

        safe_incident = redact(incident)
        content = json.dumps(safe_incident, ensure_ascii=False, indent=2)
        payload = {
            "model": config.get("model", "gpt-4.1-mini"),
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"请分析以下监控事件：\n{content}"},
            ],
            "temperature": 0.1,
        }
        base_url = str(config.get("base_url", "https://api.openai.com/v1")).rstrip("/")
        request = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "User-Agent": "ops-monitor-agent/0.1",
            },
        )
        timeout = float(config.get("timeout_seconds", 30))
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
            text = result["choices"][0]["message"]["content"].strip()
            if text.startswith("```"):
                text = text.strip("`").removeprefix("json").strip()
            parsed = json.loads(text)
            if not isinstance(parsed, dict):
                raise ValueError("模型返回值不是 JSON 对象")
            return {"status": "completed", **parsed}
        except urllib.error.HTTPError as exc:
            body = exc.read(1000).decode("utf-8", errors="replace")
            return {"status": "failed", "error": f"模型接口 HTTP {exc.code}: {body}"}
        except (urllib.error.URLError, TimeoutError, OSError, KeyError, json.JSONDecodeError, ValueError) as exc:
            return {"status": "failed", "error": f"模型分析失败：{type(exc).__name__}: {exc}"}
