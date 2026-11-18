from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class DingTalkNotifier:
    def send(
        self,
        incident: dict[str, Any],
        config: dict[str, Any],
        *,
        analysis: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not config.get("enabled", False):
            return {"status": "disabled"}
        webhook_name = str(config.get("webhook_env", "DINGTALK_WEBHOOK_URL"))
        webhook = os.environ.get(webhook_name)
        if not webhook:
            return {"status": "unavailable", "error": f"环境变量 {webhook_name} 未设置"}

        secret_name = str(config.get("secret_env", "DINGTALK_WEBHOOK_SECRET"))
        secret = os.environ.get(secret_name, "")
        url = self._signed_url(webhook, secret) if secret else webhook
        keyword = str(config.get("keyword", "运维告警")).strip()
        title = self._title(incident, analysis, keyword)
        markdown = self._markdown(incident, analysis, keyword)
        payload = {
            "msgtype": "markdown",
            "markdown": {"title": title, "text": markdown},
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        try:
            with urllib.request.urlopen(request, timeout=float(config.get("timeout_seconds", 10))) as response:
                result = json.loads(response.read().decode("utf-8"))
            if result.get("errcode") not in (None, 0):
                return {"status": "failed", "error": result.get("errmsg", str(result))}
            return {"status": "sent"}
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return {"status": "failed", "error": f"钉钉通知失败：{type(exc).__name__}: {exc}"}

    @staticmethod
    def _signed_url(webhook: str, secret: str) -> str:
        timestamp = str(int(time.time() * 1000))
        message = f"{timestamp}\n{secret}".encode("utf-8")
        digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
        signature = urllib.parse.quote_plus(base64.b64encode(digest).decode("ascii"))
        separator = "&" if "?" in webhook else "?"
        return f"{webhook}{separator}timestamp={timestamp}&sign={signature}"

    @staticmethod
    def _title(incident: dict[str, Any], analysis: dict[str, Any] | None, keyword: str) -> str:
        suffix = "AI 分析" if analysis else ("恢复" if incident.get("state") == "recovered" else "异常")
        return f"{keyword}｜{incident.get('check_name', '服务')} {suffix}"

    @staticmethod
    def _markdown(
        incident: dict[str, Any],
        analysis: dict[str, Any] | None,
        keyword: str,
    ) -> str:
        state = "已恢复" if incident.get("state") == "recovered" else "异常"
        lines = [
            f"### {keyword}｜{incident.get('check_name', '服务')} {state}",
            f"- **事件编号**：{incident.get('incident_id', '-')}",
            f"- **级别**：{incident.get('severity', '-')}",
            f"- **时间**：{incident.get('created_at', '-')}",
            f"- **现象**：{incident.get('summary', '-')}",
        ]
        if analysis:
            lines.append("\n#### 大模型分析")
            if analysis.get("status") != "completed":
                lines.append(f"- 分析状态：{analysis.get('error') or analysis.get('summary') or analysis.get('status')}")
            else:
                lines.append(f"- 结论：{analysis.get('summary', '-')}")
                lines.append(f"- 置信度：{analysis.get('confidence', '-')}")
                causes = analysis.get("possible_causes") or []
                actions = analysis.get("recommended_actions") or []
                if causes:
                    lines.append("- 可能原因：" + "；".join(str(item) for item in causes))
                if actions:
                    lines.append("\n#### 建议处理")
                    lines.extend(f"{index}. {item}" for index, item in enumerate(actions, 1))
        return "\n".join(lines)


class WeComNotifier:
    """Send incidents to the local WeCom WebSocket bridge."""

    def send(
        self,
        incident: dict[str, Any],
        config: dict[str, Any],
        *,
        analysis: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not config.get("enabled", False):
            return {"status": "disabled"}

        bridge_url = str(config.get("bridge_url", "http://127.0.0.1:8786/notify"))
        keyword = str(config.get("keyword", "运维告警")).strip()
        payload = {
            "title": DingTalkNotifier._title(incident, analysis, keyword),
            "markdown": DingTalkNotifier._markdown(incident, analysis, keyword),
        }
        headers = {"Content-Type": "application/json; charset=utf-8"}
        token_env = str(config.get("token_env", "WECOM_BRIDGE_TOKEN"))
        token = os.environ.get(token_env, "")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            bridge_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(
                request, timeout=float(config.get("timeout_seconds", 10))
            ) as response:
                result = json.loads(response.read().decode("utf-8"))
            if response.status >= 300 or not result.get("ok", False):
                return {"status": "failed", "error": result.get("error", str(result))}
            return {"status": "sent"}
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read().decode("utf-8")).get("error", str(exc))
            except (json.JSONDecodeError, UnicodeDecodeError):
                detail = str(exc)
            return {"status": "failed", "error": f"企业微信通知失败：{detail}"}
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return {"status": "failed", "error": f"企业微信通知失败：{type(exc).__name__}: {exc}"}
