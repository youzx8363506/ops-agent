from __future__ import annotations

import json
import logging
import hmac
import os
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import urlparse

from .config import ConfigError, ConfigManager
from .engine import MonitorEngine


DASHBOARD_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>运维监控 Agent</title>
  <style>
    :root { color-scheme: dark; font-family: Inter, "Microsoft YaHei", sans-serif; }
    body { margin:0; background:#0b1020; color:#e8ecf5; }
    header { padding:22px 28px; border-bottom:1px solid #28324a; display:flex; gap:16px; align-items:center; justify-content:space-between; }
    h1,h2 { margin:0; } h1 { font-size:22px; } h2 { font-size:17px; margin-bottom:14px; }
    main { padding:22px; max-width:1400px; margin:auto; }
    .toolbar { display:flex; gap:10px; flex-wrap:wrap; }
    button { background:#3267e3; color:#fff; border:0; border-radius:7px; padding:9px 14px; cursor:pointer; }
    button.secondary { background:#26344f; }
    .grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:16px; margin-top:16px; }
    .card { background:#121a2d; border:1px solid #26334d; border-radius:10px; padding:16px; }
    .check { padding:11px 0; border-top:1px solid #26334d; }
    .check:first-child { border-top:0; }
    .row { display:flex; justify-content:space-between; gap:12px; align-items:center; }
    .pill { border-radius:999px; padding:3px 9px; font-size:12px; }
    .healthy { background:#153d2e; color:#7fe0ae; } .warning { background:#4c3a14; color:#ffd36c; }
    .critical { background:#4a1f29; color:#ff98aa; } .info { background:#203653; color:#91c4ff; }
    .muted { color:#98a5bc; font-size:13px; } .summary { margin-top:6px; overflow-wrap:anywhere; }
    textarea { box-sizing:border-box; width:100%; min-height:540px; resize:vertical; background:#09101f; color:#d8e2f3; border:1px solid #34425f; border-radius:8px; padding:13px; font:13px/1.5 Consolas,monospace; }
    pre { white-space:pre-wrap; overflow-wrap:anywhere; margin:8px 0 0; color:#bdc9de; font-size:12px; }
    #message { min-height:22px; margin-top:10px; color:#8ed3ff; }
  </style>
</head>
<body>
<header><div><h1>运维监控 Agent</h1><div class="muted" id="meta">正在加载...</div></div>
<div class="toolbar"><button onclick="runNow()">立即检查</button><button class="secondary" onclick="reloadConfig()">从磁盘重载</button></div></header>
<main>
  <div class="grid">
    <section class="card"><h2>监控状态</h2><div id="checks"></div></section>
    <section class="card"><h2>最近事件</h2><div id="incidents"></div></section>
  </div>
  <section class="card" style="margin-top:16px"><div class="row"><h2>本地配置</h2><button onclick="saveConfig()">保存并热加载</button></div>
    <div class="muted">除 dashboard.host 和 dashboard.port 外，保存后无需重启。配置文件只保存在本机。</div>
    <textarea id="config" spellcheck="false"></textarea><div id="message"></div>
  </section>
</main>
<script>
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function jsonFetch(url, options={}) { const r=await fetch(url, options); const b=await r.json(); if(!r.ok) throw new Error(b.error||r.statusText); return b; }
function statusClass(value) { return ['healthy','warning','critical','info'].includes(value) ? value : 'info'; }
async function refresh() {
  try {
    const s=await jsonFetch('/api/status');
    document.getElementById('meta').textContent=`${s.agent_name} · 配置加载 ${s.config.loaded_at} · ${s.config.path}`;
    document.getElementById('checks').innerHTML=s.checks.length ? s.checks.map(x=>`<div class="check"><div class="row"><strong>${esc(x.name)}</strong><span class="pill ${statusClass(x.status)}">${esc(x.status)}</span></div><div class="summary">${esc(x.summary)}</div><div class="muted">${esc(x.observed_at)} · ${esc(x.check_type)}</div></div>`).join('') : '<div class="muted">尚无检查结果</div>';
    document.getElementById('incidents').innerHTML=s.incidents.length ? s.incidents.slice(0,10).map(x=>`<div class="check"><div class="row"><strong>${esc(x.incident_id)}</strong><span class="pill ${statusClass(x.severity)}">${esc(x.state)}</span></div><div class="summary">${esc(x.summary)}</div><div class="muted">${esc(x.created_at)} · ${esc(x.check_name)}</div>${x.analysis?`<pre>${esc(JSON.stringify(x.analysis,null,2))}</pre>`:''}</div>`).join('') : '<div class="muted">暂无事件</div>';
  } catch(e) { document.getElementById('meta').textContent='状态读取失败：'+e.message; }
}
async function loadConfig() { const c=await jsonFetch('/api/config'); document.getElementById('config').value=JSON.stringify(c,null,2); }
async function saveConfig() { const m=document.getElementById('message'); try { const c=JSON.parse(document.getElementById('config').value); await jsonFetch('/api/config',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(c)}); m.textContent='配置已保存并热加载'; await refresh(); } catch(e) { m.textContent='保存失败：'+e.message; } }
async function reloadConfig() { try { await jsonFetch('/api/config/reload',{method:'POST'}); await loadConfig(); await refresh(); document.getElementById('message').textContent='已从磁盘重新加载'; } catch(e) { document.getElementById('message').textContent='重载失败：'+e.message; } }
async function runNow() { try { await jsonFetch('/api/checks/run',{method:'POST'}); document.getElementById('message').textContent='已触发立即检查'; setTimeout(refresh,700); } catch(e) { document.getElementById('message').textContent='触发失败：'+e.message; } }
loadConfig(); refresh(); setInterval(refresh,5000);
</script></body></html>"""


class DashboardServer:
    def __init__(
        self,
        config: ConfigManager,
        engine: MonitorEngine,
        status_getter: Callable[[], dict[str, Any]],
        logger: logging.Logger,
    ):
        self.config = config
        self.engine = engine
        self.status_getter = status_getter
        self.logger = logger
        dashboard = config.snapshot()["dashboard"]
        self.address = (str(dashboard.get("host", "127.0.0.1")), int(dashboard.get("port", 8765)))
        self._server = ThreadingHTTPServer(self.address, self._handler_type())
        self._thread: threading.Thread | None = None

    def _handler_type(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "OpsAgent/0.1"

            def log_message(self, fmt: str, *args: Any) -> None:
                owner.logger.debug("dashboard: " + fmt, *args)

            def _json(self, value: Any, status: int = 200) -> None:
                payload = json.dumps(value, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(payload)

            def _body(self) -> Any:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 1024 * 1024:
                    raise ValueError("请求内容超过 1 MB")
                return json.loads(self.rfile.read(length).decode("utf-8"))

            def _event_authorized(self) -> bool:
                event_config = owner.config.snapshot().get("event_ingestion", {})
                token_env = str(event_config.get("token_env", "OPS_AGENT_EVENT_TOKEN"))
                expected = os.environ.get(token_env, "")
                if not expected:
                    return not event_config.get("require_token", False)
                supplied = self.headers.get("Authorization", "")
                return hmac.compare_digest(supplied, f"Bearer {expected}")

            def do_GET(self) -> None:
                path = urlparse(self.path).path
                if path == "/":
                    payload = DASHBOARD_HTML.encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                elif path == "/api/status":
                    self._json(owner.status_getter())
                elif path == "/api/config":
                    self._json(owner.config.snapshot())
                else:
                    self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

            def do_PUT(self) -> None:
                if urlparse(self.path).path != "/api/config":
                    self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
                    return
                try:
                    owner.config.save_and_reload(self._body())
                    owner.engine.force_run()
                    self._json({"ok": True})
                except (ValueError, ConfigError, json.JSONDecodeError) as exc:
                    self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

            def do_POST(self) -> None:
                path = urlparse(self.path).path
                try:
                    if path == "/api/config/reload":
                        owner.config.load()
                        owner.engine.force_run()
                        self._json({"ok": True})
                    elif path == "/api/checks/run":
                        owner.engine.force_run()
                        self._json({"ok": True})
                    elif path == "/api/events":
                        event_config = owner.config.snapshot().get("event_ingestion", {})
                        if not event_config.get("enabled", True):
                            self._json({"error": "应用事件入口已关闭"}, HTTPStatus.SERVICE_UNAVAILABLE)
                        elif not self._event_authorized():
                            self._json({"error": "unauthorized"}, HTTPStatus.UNAUTHORIZED)
                        else:
                            payload = self._body()
                            if not isinstance(payload, dict):
                                raise ValueError("事件内容必须是 JSON 对象")
                            self._json(owner.engine.incidents.ingest_event(payload), HTTPStatus.ACCEPTED)
                    else:
                        self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
                except (ConfigError, ValueError, json.JSONDecodeError) as exc:
                    self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

        return Handler

    def start(self) -> None:
        self._thread = threading.Thread(target=self._server.serve_forever, name="dashboard", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread:
            self._thread.join(timeout=3)
