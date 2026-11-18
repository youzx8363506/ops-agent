# NewsMES 接入 Agent

## 监控分层

NewsMES 不必把所有监控逻辑写进业务代码：

1. Agent 从外部检查进程、HTTP 健康接口、TCP 端口和错误日志。
2. NewsMES 只主动上报“进程仍存活时的内部异常”。
3. Agent 统一负责去重、留档、大模型分析和企业微信通知。

## 后端异常

在 ASP.NET Core 的全局异常处理中间件中，把异常放入后台队列。后台任务向 Agent 发送请求，超时建议设为 1 秒；Agent 不可用时只写 NewsMES 本地日志，不能改变原接口的响应。

```http
POST http://127.0.0.1:8765/api/events
Content-Type: application/json
Authorization: Bearer <OPS_AGENT_EVENT_TOKEN>
```

请求示例：

```json
{
  "source": "newsmes-backend",
  "environment": "production",
  "severity": "critical",
  "title": "未处理异常",
  "message": "SQL Server 连接超时",
  "exception_type": "Microsoft.Data.SqlClient.SqlException",
  "stack": "异常堆栈",
  "trace_id": "Activity.Current.TraceId",
  "request_path": "/api/orders",
  "occurred_at": "2026-11-18T16:00:00+08:00",
  "fingerprint": "SqlException|orders|timeout",
  "tags": {
    "module": "orders",
    "server": "newsmes-01"
  }
}
```

`fingerprint` 用于抑制重复告警。相同问题应使用稳定值，不应包含时间、请求 ID 或随机数；如不提供，Agent 会用来源、标题和异常类型生成去重键。

建议过滤以下内容后再上报：数据库密码、访问令牌、Cookie、身份证号、手机号、完整 SQL 参数以及用户提交的敏感正文。Agent 会做基础脱敏，但业务侧最了解字段含义。

## 前端异常

前端可监听 `error` 和 `unhandledrejection`，但应上报给 NewsMES 自己的后端接口，不要让浏览器直接访问 Agent：

```javascript
window.addEventListener('error', event => {
  navigator.sendBeacon('/api/client-errors', JSON.stringify({
    title: '前端运行异常',
    message: event.message,
    stack: event.error?.stack,
    url: location.pathname
  }));
});

window.addEventListener('unhandledrejection', event => {
  navigator.sendBeacon('/api/client-errors', JSON.stringify({
    title: '未处理 Promise 异常',
    message: String(event.reason?.message || event.reason),
    stack: event.reason?.stack,
    url: location.pathname
  }));
});
```

NewsMES 后端收到前端异常后，复用同一个后台队列转发给 Agent，并设置 `source=newsmes-frontend`。

## 安全配置

Agent 和 NewsMES 在同一台服务器时保持 `dashboard.host=127.0.0.1`。如果必须跨服务器访问：

1. 仅在受控内网开放端口，并用防火墙限制 NewsMES 服务器 IP。
2. 将 `event_ingestion.require_token` 设为 `true`。
3. 在 Agent 进程环境变量中设置 `OPS_AGENT_EVENT_TOKEN`，NewsMES 从密钥存储读取同一个值。
4. 不要把令牌写入 `config.json`、源代码或 Git。
